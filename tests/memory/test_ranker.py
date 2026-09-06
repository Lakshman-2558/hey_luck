"""Unit tests for MemoryRanker (Phase 2 - Lesson 10)."""

import shutil
import tempfile
import unittest
from pathlib import Path

from backend.memory.ranking.ranker import MemoryRanker
from backend.memory.storage.storage import MemoryRepository


class TestMemoryRanker(unittest.TestCase):
    """Test suite for MemoryRanker scoring & non-mutating guarantee."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.temp_dir.name) / "test_ranker.db"
        self.repo = MemoryRepository(db_path=self.db_path)
        self.ranker = MemoryRanker()

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir.name, ignore_errors=True)

    def test_8_relevant_memory_ranked_higher(self) -> None:
        """Memories matching user query keywords must score higher than unrelated memories."""
        m1 = self.repo.create(category="projects", key="hey_luck", content="Hey Luck AI Assistant", priority=9)
        m2 = self.repo.create(category="preferences", key="food", content="Biryani", priority=1)

        memories = self.repo.list()
        ranked = self.ranker.rank(memories, query="Continue my Hey Luck project")

        self.assertEqual(len(ranked), 2)
        # Top ranked memory must be Hey Luck project
        self.assertEqual(ranked[0][0].key, "hey_luck")
        self.assertGreater(ranked[0][1], ranked[1][1])

    def test_9_irrelevant_memory_scored_lower(self) -> None:
        """Unrelated memories must receive minimal relevance score relative to query."""
        m_rel = self.repo.create(category="skills", key="lang", content="Python programming", priority=5)
        m_irrel = self.repo.create(category="personal", key="college", content="XYZ University", priority=1)

        memories = self.repo.list()
        ranked = self.ranker.rank(memories, query="Python code")

        self.assertEqual(ranked[0][0].key, "lang")

    def test_10_ranking_does_not_modify_sqlite(self) -> None:
        """Ranking is a pure read-only operation and must NEVER alter database records or row counts."""
        self.repo.create(category="tasks", key="task_1", content="Task One")
        self.repo.create(category="tasks", key="task_2", content="Task Two")

        before_count = len(self.repo.list())
        memories = self.repo.list()

        # Perform ranking operation
        _ = self.ranker.rank(memories, query="Task One")

        after_count = len(self.repo.list())
        self.assertEqual(before_count, after_count)


if __name__ == "__main__":
    unittest.main()
