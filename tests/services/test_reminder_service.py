"""Unit and integration tests for ReminderService and Reminder Tools."""

import datetime
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from backend.memory.storage.database import init_db
from backend.services.reminder_service import (
    ReminderService,
    compute_next_recurrence,
    parse_datetime_expression,
)
from backend.tools.tools.reminder_tools import (
    CANCEL_REMINDER_SCHEMA,
    CREATE_REMINDER_SCHEMA,
    LIST_REMINDERS_SCHEMA,
    cancel_reminder_handler,
    create_reminder_handler,
    list_reminders_handler,
)


class TestReminderService(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_reminders.db"
        init_db(self.db_path)
        # Initialize isolated instance
        self.service = ReminderService(db_path=self.db_path)
        # Point singleton instance to isolated instance for tool testing
        ReminderService._instance = self.service

    def tearDown(self):
        self.service.stop_scheduler()
        if self.service._scheduler_thread:
            self.service._scheduler_thread.join(timeout=1.0)
        import gc
        gc.collect()
        ReminderService._instance = None
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_parse_datetime_expression(self):
        # Relative minutes
        now = datetime.datetime.now()
        dt, rec = parse_datetime_expression("in 15 minutes")
        self.assertIsNone(rec)
        diff = (dt - now).total_seconds()
        self.assertTrue(800 < diff < 1000)

        # Recurring expression
        dt2, rec2 = parse_datetime_expression("every day at 9:00 AM")
        self.assertEqual(rec2, "daily")
        self.assertEqual(dt2.hour, 9)
        self.assertEqual(dt2.minute, 0)

    def test_create_and_list_reminder(self):
        rem = self.service.create_reminder("Submit tax forms", "tomorrow at 10am")
        self.assertIsNotNone(rem.id)
        self.assertEqual(rem.message, "Submit tax forms")
        self.assertEqual(rem.status, "PENDING")
        self.assertIsNone(rem.recurrence)

        pending = self.service.list_reminders(status="PENDING")
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0].id, rem.id)

    def test_create_recurring_reminder(self):
        rem = self.service.create_reminder("Team standup", "today at 9:30 AM", recurrence="daily")
        self.assertEqual(rem.recurrence, "daily")

    def test_cancel_reminder_by_id_and_query(self):
        rem1 = self.service.create_reminder("Buy milk", "in 1 hour")
        rem2 = self.service.create_reminder("Call doctor", "in 2 hours")

        # Cancel by ID
        cancelled = self.service.cancel_reminder(reminder_id=rem1.id)
        self.assertTrue(cancelled)
        r1 = self.service.get_reminder(rem1.id)
        self.assertIsNotNone(r1)
        self.assertEqual(r1.status, "CANCELLED")

        # Cancel by query
        cancelled_query = self.service.cancel_reminder(query="doctor")
        self.assertTrue(cancelled_query)
        r2 = self.service.get_reminder(rem2.id)
        self.assertIsNotNone(r2)
        self.assertEqual(r2.status, "CANCELLED")

        # Verify no pending remain
        self.assertEqual(len(self.service.list_reminders(status="PENDING")), 0)

    def test_startup_recovery_detects_overdue_and_notifies_once(self):
        from backend.memory.storage.storage import get_connection
        # Insert a one-time reminder in the past
        past_iso = (datetime.datetime.now() - datetime.timedelta(hours=2)).isoformat()
        with self.service._lock, get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO reminders (message, trigger_time, original_time, recurrence, status, missed_notified, snooze_count)
                VALUES ('Dentist appointment', ?, ?, NULL, 'PENDING', 0, 0)
                """,
                (past_iso, past_iso),
            )
            # Insert a recurring daily reminder in the past
            conn.execute(
                """
                INSERT INTO reminders (message, trigger_time, original_time, recurrence, status, missed_notified, snooze_count)
                VALUES ('Daily exercise', ?, ?, 'daily', 'PENDING', 0, 0)
                """,
                (past_iso, past_iso),
            )
            conn.commit()

        # Run startup recovery
        missed = self.service.startup_recovery()
        self.assertEqual(len(missed), 2)
        self.assertTrue(any("Dentist appointment" in m for m in missed))
        self.assertTrue(any("Daily exercise" in m for m in missed))

        # Check DB state
        all_missed = self.service.list_reminders(status="MISSED")
        self.assertEqual(len(all_missed), 2)
        for r in all_missed:
            self.assertEqual(r.status, "MISSED")
            self.assertEqual(r.missed_notified, 1)

        # Recurring reminder should have spawned a new PENDING occurrence in the future
        pending = self.service.list_reminders(status="PENDING")
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0].message, "Daily exercise")
        self.assertGreater(
            datetime.datetime.fromisoformat(pending[0].trigger_time),
            datetime.datetime.now(),
        )

        # CRITICAL INVARIANT: Second restart does NOT duplicate missed alerts
        second_recovery = self.service.startup_recovery()
        self.assertEqual(len(second_recovery), 0)

    def _get_conn(self):
        from backend.memory.storage.storage import get_connection
        return get_connection(self.db_path)

    def test_reminder_tools_execution(self):
        # 1. Create reminder tool
        res_create = create_reminder_handler("Water plants", "in 30 minutes")
        self.assertTrue(res_create.success)
        self.assertIn("Water plants", res_create.result)
        self.assertTrue(res_create.verified)

        # 2. List reminders tool
        res_list = list_reminders_handler(status="PENDING")
        self.assertTrue(res_list.success)
        self.assertIn("Water plants", res_list.result)

        # 3. Cancel reminder tool
        res_cancel = cancel_reminder_handler(query="Water plants")
        self.assertTrue(res_cancel.success)
        self.assertIn("cancelled", res_cancel.result.lower())


if __name__ == "__main__":
    unittest.main()
