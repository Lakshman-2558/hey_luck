"""Unit and integration tests for TrainTrackingService with SQLite persistence."""

import datetime
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from backend.integrations.railway.models import (
    FreshnessLevel,
    TrainSchedule,
    TrainStatus,
    TrainStatusType,
)
from backend.integrations.railway.provider import TrainProviderError, TrainStatusProvider
from backend.integrations.railway.service import TrainTrackingService, normalize_departure_date
from backend.memory.storage.database import init_db


def create_sample_status(
    train_number: str = "17239",
    station: str = "Vijayawada Jn",
    freshness: str = FreshnessLevel.FRESH.value,
    status_type: str = TrainStatusType.RUNNING.value,
) -> TrainStatus:
    return TrainStatus(
        train_number=train_number,
        train_name="Simhadri Express",
        journey_date="20260913",
        source="Guntur Jn",
        destination="Visakhapatnam",
        current_station=station,
        current_location=f"Near {station}",
        next_station="Eluru",
        delay_minutes=10,
        estimated_arrival="16:50",
        status=status_type,
        freshness=freshness,
        data_age=30.0,
        provider="MockPrimary",
    )


class TestTrainTrackingService(unittest.TestCase):
    def setUp(self):
        from backend.security.manager import get_security_manager
        from backend.security.types import PrivacyMode
        get_security_manager().set_privacy_mode(PrivacyMode.NORMAL)

        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_train_tracking.db"
        init_db(self.db_path)

        self.mock_primary = MagicMock(spec=TrainStatusProvider)
        self.mock_primary.name = "MockPrimary"
        self.mock_primary.is_configured.return_value = True

        self.mock_fallback = MagicMock(spec=TrainStatusProvider)
        self.mock_fallback.name = "MockFallback"
        self.mock_fallback.is_configured.return_value = True

        from backend.core.config import get_settings
        self._orig_rappid_enabled = get_settings().train_rappid_enabled
        get_settings().train_rappid_enabled = False

        self.service = TrainTrackingService(
            primary_provider=self.mock_primary,
            fallback_provider=self.mock_fallback,
            db_path=self.db_path,
        )
        TrainTrackingService._instance = self.service

    def tearDown(self):
        from backend.core.config import get_settings
        get_settings().train_rappid_enabled = self._orig_rappid_enabled
        from backend.security.manager import get_security_manager
        from backend.security.types import PrivacyMode
        get_security_manager().set_privacy_mode(PrivacyMode.NORMAL)
        TrainTrackingService._instance = None
        import gc
        gc.collect()
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_normalize_departure_date(self):
        now = datetime.datetime.now()
        self.assertEqual(normalize_departure_date("today"), now.strftime("%Y%m%d"))
        self.assertEqual(normalize_departure_date(""), now.strftime("%Y%m%d"))
        self.assertEqual(
            normalize_departure_date("tomorrow"),
            (now + datetime.timedelta(days=1)).strftime("%Y%m%d"),
        )
        self.assertEqual(normalize_departure_date("2026-09-13"), "20260913")
        self.assertEqual(normalize_departure_date("13/09/2026"), "20260913")
        self.assertEqual(normalize_departure_date("20260913"), "20260913")

        with self.assertRaises(ValueError):
            normalize_departure_date("next full moon")

    def test_fast_path_returns_immediately(self):
        sample = create_sample_status()
        self.mock_primary.get_live_status.return_value = sample

        res = self.service.get_live_status("17239", "today")
        self.assertEqual(res.train_number, "17239")
        self.assertEqual(res.current_station, "Vijayawada Jn")
        # Ensure fallback was NOT called (Fast Path latency optimization)
        self.mock_fallback.get_live_status.assert_not_called()

    def test_fallback_disabled_by_default_when_primary_fails(self):
        self.mock_primary.get_live_status.side_effect = TrainProviderError("Primary timeout", provider="MockPrimary")
        with self.assertRaises(TrainProviderError) as ctx:
            self.service.get_live_status("17239", "today")
        self.assertIn("temporarily unavailable", str(ctx.exception))
        self.mock_fallback.get_live_status.assert_not_called()

    def test_fallback_called_when_opted_in_and_primary_fails(self):
        self.mock_primary.get_live_status.side_effect = TrainProviderError("Primary timeout", provider="MockPrimary")
        fb_status = create_sample_status(station="Vijayawada")
        fb_status.provider = "MockFallback"
        self.mock_fallback.get_live_status.return_value = fb_status

        with patch("backend.integrations.railway.service.get_settings") as mock_settings:
            mock_s = MagicMock()
            mock_s.train_rappid_enabled = True
            mock_s.train_poll_interval_seconds = 600.0
            mock_settings.return_value = mock_s
            res = self.service.get_live_status("17239", "today")
            self.assertEqual(res.current_station, "Vijayawada")
            self.mock_fallback.get_live_status.assert_called_once()

    def test_tracking_lifecycle_persistence(self):
        sample = create_sample_status()
        self.mock_primary.get_live_status.return_value = sample

        # 1. Start tracking
        rec = self.service.start_tracking("17239", "today", stations_to_notify=["Eluru"])
        self.assertIsNotNone(rec.tracking_id)
        self.assertTrue(rec.active)
        self.assertEqual(rec.train_number, "17239")

        # 2. Get tracking
        fetched = self.service.get_tracking(tracking_id=rec.tracking_id)
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.train_number, "17239")
        self.assertTrue(fetched.active)

        # 3. List trackings
        active_list = self.service.list_trackings(active_only=True)
        self.assertEqual(len(active_list), 1)

        # 4. Stop tracking
        stopped = self.service.stop_tracking(tracking_id=rec.tracking_id)
        self.assertTrue(stopped)

        active_after = self.service.list_trackings(active_only=True)
        self.assertEqual(len(active_after), 0)

        all_records = self.service.list_trackings(active_only=False)
        self.assertEqual(len(all_records), 1)
        self.assertFalse(all_records[0].active)

    def test_background_polling_and_auto_stop(self):
        # Start tracking at Vijayawada
        sample1 = create_sample_status(station="Vijayawada Jn")
        self.mock_primary.get_live_status.return_value = sample1
        rec = self.service.start_tracking("17239", "today")

        notified_messages = []
        self.service.set_notification_callback(lambda msg, event: notified_messages.append(msg))

        # Train moves to destination: Visakhapatnam
        sample_dest = create_sample_status(station="Visakhapatnam", status_type=TrainStatusType.COMPLETED.value)
        sample_dest.destination = "Visakhapatnam"
        sample_dest.stations_remaining = []
        self.mock_primary.get_live_status.return_value = sample_dest

        events = self.service.poll_active_trackings()
        self.assertTrue(any("destination" in m.lower() for m in notified_messages))

        # Auto-stop check: record should now be inactive in SQLite
        updated_rec = self.service.get_tracking(tracking_id=rec.tracking_id)
        self.assertFalse(updated_rec.active)

    def test_startup_recovery(self):
        sample = create_sample_status()
        self.mock_primary.get_live_status.return_value = sample
        self.service.start_tracking("17239", "today")

        # Create fresh service instance pointing to same SQLite database
        fresh_service = TrainTrackingService(
            primary_provider=self.mock_primary,
            fallback_provider=self.mock_fallback,
            db_path=self.db_path,
        )
        recovered_count = fresh_service.startup_recovery()
        self.assertEqual(recovered_count, 1)
