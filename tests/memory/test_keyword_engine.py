"""Unit tests for KeywordRetrievalEngine."""

import tempfile
import unittest
from pathlib import Path

from backend.memory.models.schemas import MemoryCategory
from backend.memory.retrieval.keyword_engine import KeywordRetrievalEngine
from backend.memory.retrieval.types import RetrievalQuery, RetrievalSource
from backend.memory.storage.database import init_db
from backend.memory.storage.storage import MemoryRepository


class TestKeywordRetrievalEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_keyword.db"
        init_db(self.db_path)
        self.repo = MemoryRepository(self.db_path)
        self.engine = KeywordRetrievalEngine(repository=self.repo)

        # Seed memories
        self.repo.create(
            category="projects",
            key="current_project",
            content="Building the Hey Luck voice assistant in Python",
            importance=0.9,
            priority=8,
            pinned=True,
        )
        self.repo.create(
            category="preferences",
            key="favourite_tea",
            content="Ginger green tea without sugar",
            importance=0.6,
            priority=3,
        )
        self.repo.create(
            category="skills",
            key="tech_skills",
            content="Python, SQLite, asyncio, Machine Learning",
            importance=0.8,
            priority=5,
        )

    def tearDown(self) -> None:
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_engine_metadata(self) -> None:
        self.assertEqual(self.engine.name, "keyword_engine")
        self.assertEqual(self.engine.source_type, RetrievalSource.KEYWORD)
        self.assertTrue(self.engine.is_available())

    def test_exact_and_partial_keyword_matching(self) -> None:
        q = RetrievalQuery(query="Hey Luck Python")
        results = self.engine.retrieve(q)
        self.assertGreaterEqual(len(results), 1)

        top_result = results[0]
        self.assertEqual(top_result.source, RetrievalSource.KEYWORD)
        self.assertEqual(top_result.item.key, "current_project")
        self.assertIn("hey", top_result.metadata["matched_terms"])

    def test_key_weighted_scoring(self) -> None:
        q = RetrievalQuery(query="tea")
        results = self.engine.retrieve(q)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].item.key, "favourite_tea")
        self.assertIn("tea", results[0].metadata["matched_terms"])

    def test_category_filtering(self) -> None:
        # Search Python only in skills
        q = RetrievalQuery(query="Python", categories=[MemoryCategory.SKILLS])
        results = self.engine.retrieve(q)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].item.category, MemoryCategory.SKILLS)

    def test_empty_query_returns_empty_or_category_candidates(self) -> None:
        q = RetrievalQuery(query="")
        results = self.engine.retrieve(q)
        # Without query or category, returns empty
        self.assertEqual(len(results), 0)

        # With category only, returns items in that category
        q2 = RetrievalQuery(query="", categories=[MemoryCategory.PROJECTS])
        results2 = self.engine.retrieve(q2)
        self.assertEqual(len(results2), 1)
        self.assertEqual(results2[0].item.key, "current_project")


if __name__ == "__main__":
    unittest.main()
