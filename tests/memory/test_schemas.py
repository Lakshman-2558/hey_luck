import unittest
from datetime import datetime
from pathlib import Path
from pydantic import ValidationError

from backend.memory.models.schemas import (
    MemoryCategory,
    MemoryItem,
    TaskPayload,
    ReminderPayload,
    GoalPayload,
    PreferencePayload,
    ProjectPayload,
)
from backend.memory.storage.storage import MemoryRepository


class TestMemorySchemas(unittest.TestCase):
    """Unit tests for Pydantic memory payload schemas and parsing rules."""

    def test_task_payload_validation(self) -> None:
        """Test happy path parsing of TaskPayload inside MemoryItem."""
        raw = {
            "category": MemoryCategory.TASKS,
            "content": {
                "title": "Write database tests",
                "status": "in_progress",
            },
            "importance": 0.9,
            "priority": 5,
        }
        item = MemoryItem(**raw)
        self.assertEqual(item.category, MemoryCategory.TASKS)
        self.assertTrue(isinstance(item.content, TaskPayload))
        self.assertEqual(item.content.title, "Write database tests")
        self.assertEqual(item.content.status, "in_progress")
        self.assertIsNone(item.content.completed_at)

    def test_task_completed_timestamp(self) -> None:
        """Test that setting a task to 'completed' automatically assigns completed_at."""
        # 1. Start completed task without a completion time.
        raw_completed = {
            "category": "tasks",
            "content": {
                "title": "Complete lesson 5",
                "status": "completed",
            },
        }
        item = MemoryItem(**raw_completed)
        self.assertTrue(isinstance(item.content, TaskPayload))
        self.assertEqual(item.content.status, "completed")
        self.assertIsNotNone(item.content.completed_at)
        self.assertTrue(isinstance(item.content.completed_at, datetime))

        # 2. Reset task back to pending. completed_at must be cleared.
        raw_pending = {
            "category": "tasks",
            "content": {
                "title": "Complete lesson 5",
                "status": "pending",
                "completed_at": datetime.now(),  # passed from elsewhere
            },
        }
        item_pending = MemoryItem(**raw_pending)
        self.assertEqual(item_pending.content.status, "pending")
        self.assertIsNone(item_pending.content.completed_at)

    def test_invalid_task_payload_raises(self) -> None:
        """Test that invalid payload structure raises validation error."""
        # Missing required 'title' field
        raw = {
            "category": "tasks",
            "content": {
                "status": "completed",
            },
        }
        with self.assertRaises(ValidationError):
            MemoryItem(**raw)

        # Invalid status value
        raw_invalid_status = {
            "category": "tasks",
            "content": {
                "title": "Task with typo",
                "status": "done-zo",
            },
        }
        with self.assertRaises(ValidationError):
            MemoryItem(**raw_invalid_status)

    def test_reminder_payload_validation(self) -> None:
        """Test ReminderPayload constraints."""
        raw = {
            "category": "reminders",
            "content": {
                "message": "Take a coffee break",
                "trigger_time": datetime.now().isoformat(),
            },
        }
        item = MemoryItem(**raw)
        self.assertTrue(isinstance(item.content, ReminderPayload))
        self.assertEqual(item.content.message, "Take a coffee break")
        self.assertFalse(item.content.is_sent)
        self.assertEqual(item.content.snooze_count, 0)

        # Negative snooze count should fail
        raw_bad = {
            "category": "reminders",
            "content": {
                "message": "Fail please",
                "trigger_time": datetime.now().isoformat(),
                "snooze_count": -1,
            },
        }
        with self.assertRaises(ValidationError):
            MemoryItem(**raw_bad)

    def test_preference_payload_validation(self) -> None:
        """Test PreferencePayload values."""
        raw = {
            "category": "preferences",
            "content": {
                "pref_key": "theme",
                "value": "dark",
            },
        }
        item = MemoryItem(**raw)
        self.assertTrue(isinstance(item.content, PreferencePayload))
        self.assertEqual(item.content.pref_key, "theme")
        self.assertEqual(item.content.value, "dark")

    def test_project_payload_validation(self) -> None:
        """Test ProjectPayload validations."""
        raw = {
            "category": "projects",
            "content": {
                "project_name": "Hey Luck UI",
                "tech_stack": ["Python", "CustomTkinter"],
            },
        }
        item = MemoryItem(**raw)
        self.assertTrue(isinstance(item.content, ProjectPayload))
        self.assertEqual(item.content.project_name, "Hey Luck UI")
        self.assertEqual(item.content.tech_stack, ["Python", "CustomTkinter"])
        self.assertEqual(item.content.status, "active")

    def test_plain_text_fallback_categories(self) -> None:
        """Test standard string categories (e.g. personal, notes) still pass through unmutilated."""
        raw_personal = {
            "category": "personal",
            "content": "User lives in Hyderabad.",
        }
        item = MemoryItem(**raw_personal)
        self.assertEqual(item.content, "User lives in Hyderabad.")

    def test_sqlite_repository_auto_serialization(self) -> None:
        """Test that repository automatically handles Pydantic model serialization/deserialization."""
        import tempfile
        import shutil

        temp_dir = tempfile.TemporaryDirectory()
        test_db = Path(temp_dir.name) / "test_memory_run.db"

        try:
            repo = MemoryRepository(db_path=test_db)

            # 1. Create task using Pydantic Payload
            task = TaskPayload(title="Finish generic memory storage layer")
            record = repo.create(
                category="tasks",
                content=task,
                importance=0.95,
                priority=8,
                pinned=True,
            )

            # 2. Retrieve record and assert properties
            self.assertIsNotNone(record.id)
            self.assertEqual(record.category, MemoryCategory.TASKS)
            self.assertTrue(isinstance(record.content, TaskPayload))
            self.assertEqual(record.content.title, "Finish generic memory storage layer")
            self.assertEqual(record.content.status, "pending")
            self.assertEqual(record.priority, 8)
            self.assertTrue(record.pinned)

            # 3. Update task content to a completed status model
            completed_task = TaskPayload(
                title="Finish generic memory storage layer",
                status="completed",
            )
            updated = repo.update(record.id, content=completed_task)
            self.assertIsNotNone(updated)
            self.assertEqual(updated.content.status, "completed")
            self.assertIsNotNone(updated.content.completed_at)

        finally:
            shutil.rmtree(temp_dir.name, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
