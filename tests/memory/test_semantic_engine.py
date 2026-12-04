"""Unit tests for SemanticRetrievalEngine and InMemoryCosineVectorIndex."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from backend.memory.models.schemas import MemoryCategory
from backend.memory.retrieval.semantic_engine import (
    InMemoryCosineVectorIndex,
    SemanticRetrievalEngine,
    _cosine_similarity,
    _text_to_vector,
)
from backend.memory.retrieval.types import RetrievalQuery, RetrievalSource
from backend.memory.storage.database import init_db
from backend.memory.storage.storage import MemoryRepository


class TestSemanticRetrievalEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_semantic.db"
        init_db(self.db_path)
        self.repo = MemoryRepository(self.db_path)
        self.vector_index = InMemoryCosineVectorIndex()
        self.engine = SemanticRetrievalEngine(repository=self.repo, vector_index=self.vector_index)

        # Seed memories
        self.repo.create(
            category="personal",
            key="pet_dog",
            content="I have a golden retriever named Bruno who loves tennis balls",
            importance=0.8,
            priority=5,
        )
        self.repo.create(
            category="projects",
            key="hey_luck",
            content="Personal AI assistant running offline models and desktop automation",
            importance=0.9,
            priority=9,
            pinned=True,
        )

    def tearDown(self) -> None:
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_text_to_vector_and_cosine_similarity(self) -> None:
        vec1 = _text_to_vector("golden retriever dog")
        vec2 = _text_to_vector("dog golden retriever")
        vec3 = _text_to_vector("completely unrelated spaceship astrophysics")

        sim_high = _cosine_similarity(vec1, vec2)
        sim_low = _cosine_similarity(vec1, vec3)

        self.assertAlmostEqual(sim_high, 1.0, places=4)
        self.assertAlmostEqual(sim_low, 0.0, places=4)

    def test_semantic_retrieval_success(self) -> None:
        q = RetrievalQuery(query="Bruno the retriever dog")
        results = self.engine.retrieve(q)

        self.assertGreaterEqual(len(results), 1)
        self.assertEqual(results[0].source, RetrievalSource.SEMANTIC)
        self.assertEqual(results[0].item.key, "pet_dog")
        self.assertGreater(results[0].score, 0.1)

    def test_semantic_category_filter(self) -> None:
        # Search AI but filter by projects category
        q = RetrievalQuery(query="AI assistant", categories=[MemoryCategory.PROJECTS])
        results = self.engine.retrieve(q)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].item.key, "hey_luck")

    def test_graceful_fallback_when_disabled(self) -> None:
        disabled_engine = SemanticRetrievalEngine(repository=self.repo, enabled=False)
        self.assertFalse(disabled_engine.is_available())

        q = RetrievalQuery(query="Bruno dog")
        results = disabled_engine.retrieve(q)
        self.assertEqual(results, [])

    def test_graceful_fallback_on_vector_exception(self) -> None:
        broken_index = MagicMock()
        broken_index.is_ready.return_value = True
        broken_index.search.side_effect = RuntimeError("Vector embedding service crashed")

        resilient_engine = SemanticRetrievalEngine(repository=self.repo, vector_index=broken_index)
        q = RetrievalQuery(query="Bruno dog")

        # Must not raise exception, but return empty list safely
        results = resilient_engine.retrieve(q)
        self.assertEqual(results, [])


if __name__ == "__main__":
    unittest.main()
