import shutil
import tempfile
import unittest
from pathlib import Path

from backend.memory.storage.database import init_db
from backend.memory.storage.storage import MemoryRepository


class MemoryRepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_hey_luck.db"
        init_db(self.db_path)
        self.repo = MemoryRepository(self.db_path)

    def tearDown(self) -> None:
        del self.repo
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_create_read_update_and_delete_memory(self) -> None:
        created = self.repo.create(
            category="preferences",
            key="favorite_food",
            content="Biryani",
            importance=0.9,
            priority=2,
            pinned=True,
        )

        self.assertIsNotNone(created.id)
        self.assertEqual(created.content, "Biryani")

        fetched = self.repo.get(created.id)
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.content, "Biryani")

        updated = self.repo.update(
            created.id,
            content="Pasta",
            importance=0.8,
            pinned=False,
        )
        self.assertEqual(updated.content, "Pasta")
        self.assertFalse(updated.pinned)
        self.assertAlmostEqual(updated.importance, 0.8)

        listed = self.repo.list(category="preferences")
        self.assertTrue(any(item.id == created.id for item in listed))

        deleted = self.repo.delete(created.id)
        self.assertTrue(deleted)
        self.assertIsNone(self.repo.get(created.id))


if __name__ == "__main__":
    unittest.main()
