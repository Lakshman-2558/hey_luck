"""Unit tests for Memory Retrieval schemas and types."""

import unittest

from backend.memory.models.schemas import MemoryCategory, MemoryItem
from backend.memory.retrieval.types import (
    MemorySearchResult,
    RetrievalQuery,
    RetrievalSource,
    RetrievalStrategy,
)


class TestMemoryRetrievalTypes(unittest.TestCase):
    def test_retrieval_source_and_strategy_enums(self) -> None:
        self.assertEqual(RetrievalSource.KEYWORD.value, "keyword")
        self.assertEqual(RetrievalSource.SEMANTIC.value, "semantic")
        self.assertEqual(RetrievalSource.METADATA.value, "metadata")
        self.assertEqual(RetrievalSource.CONVERSATION.value, "conversation")
        self.assertEqual(RetrievalSource.PROFILE.value, "profile")

        self.assertEqual(RetrievalStrategy.HYBRID.value, "hybrid")
        self.assertEqual(RetrievalStrategy.KEYWORD_ONLY.value, "keyword_only")
        self.assertEqual(RetrievalStrategy.METADATA_ONLY.value, "metadata_only")
        self.assertEqual(RetrievalStrategy.SEMANTIC_PREFERRED.value, "semantic_preferred")

    def test_retrieval_query_defaults_and_validation(self) -> None:
        q = RetrievalQuery(query="python project")
        self.assertEqual(q.query, "python project")
        self.assertEqual(q.limit, 20)
        self.assertAlmostEqual(q.min_score, 0.05)
        self.assertFalse(q.include_conversation)
        self.assertFalse(q.include_profile)
        self.assertIsNone(q.categories)
        self.assertIsNone(q.metadata_filters)

        q2 = RetrievalQuery(
            query="Hey Luck",
            categories=[MemoryCategory.PROJECTS],
            metadata_filters={"pinned": True},
            limit=5,
            min_score=0.2,
            include_conversation=True,
            include_profile=True,
        )
        self.assertEqual(q2.limit, 5)
        self.assertAlmostEqual(q2.min_score, 0.2)
        self.assertTrue(q2.include_conversation)
        self.assertTrue(q2.include_profile)

    def test_memory_search_result_envelope(self) -> None:
        item = MemoryItem(
            category=MemoryCategory.PREFERENCES,
            key="ide",
            content="VS Code",
            importance=0.8,
            priority=5,
        )
        result = MemorySearchResult(
            item=item,
            score=0.85,
            source=RetrievalSource.KEYWORD,
            contributing_sources=[RetrievalSource.KEYWORD, RetrievalSource.SEMANTIC],
            engine_score=4.5,
            text="preferences ide VS Code",
            metadata={"pinned": False},
        )
        self.assertEqual(result.score, 0.85)
        self.assertEqual(result.source, RetrievalSource.KEYWORD)
        self.assertEqual(len(result.contributing_sources), 2)
        self.assertEqual(result.item.key, "ide")


if __name__ == "__main__":
    unittest.main()
