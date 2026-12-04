"""Unit tests for MetadataFilterEngine."""

import tempfile
import unittest
from pathlib import Path

from backend.memory.models.schemas import MemoryCategory, PreferencePayload, TaskPayload
from backend.memory.retrieval.metadata_engine import MetadataFilterEngine
from backend.memory.retrieval.types import RetrievalQuery, RetrievalSource
from backend.memory.storage.database import init_db
from backend.memory.storage.storage import MemoryRepository


class TestMetadataFilterEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_metadata.db"
        init_db(self.db_path)
        self.repo = MemoryRepository(self.db_path)
        self.engine = MetadataFilterEngine(repository=self.repo)

        # Seed structured tasks and preferences
        task1 = TaskPayload(title="Implement unified memory retrieval", status="pending")
        task2 = TaskPayload(title="Setup baseline database", status="completed")
        pref1 = PreferencePayload(pref_key="editor", value="Neovim")

        self.repo.create(
            category="tasks",
            key="task_retrieval",
            content=task1,
            importance=0.9,
            priority=8,
            pinned=True,
        )
        self.repo.create(
            category="tasks",
            key="task_db",
            content=task2,
            importance=0.5,
            priority=2,
            pinned=False,
        )
        self.repo.create(
            category="preferences",
            key="fav_editor",
            content=pref1,
            importance=0.7,
            priority=5,
            pinned=False,
        )

    def tearDown(self) -> None:
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_engine_metadata(self) -> None:
        self.assertEqual(self.engine.name, "metadata_engine")
        self.assertEqual(self.engine.source_type, RetrievalSource.METADATA)
        self.assertTrue(self.engine.is_available())

    def test_filter_by_pinned(self) -> None:
        q = RetrievalQuery(metadata_filters={"pinned": True})
        results = self.engine.retrieve(q)
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0].item.pinned)
        self.assertEqual(results[0].item.key, "task_retrieval")

    def test_filter_by_priority_min(self) -> None:
        q = RetrievalQuery(metadata_filters={"priority_min": 7})
        results = self.engine.retrieve(q)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].item.key, "task_retrieval")

    def test_filter_by_key(self) -> None:
        q = RetrievalQuery(metadata_filters={"key": "fav_editor"})
        results = self.engine.retrieve(q)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].item.key, "fav_editor")

    def test_filter_by_payload_attributes(self) -> None:
        # Filter tasks with status = "pending"
        q = RetrievalQuery(
            categories=[MemoryCategory.TASKS],
            metadata_filters={"status": "pending"},
        )
        results = self.engine.retrieve(q)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].item.content.status, "pending")
        self.assertEqual(results[0].item.key, "task_retrieval")


if __name__ == "__main__":
    unittest.main()
