"""Unit tests for multi-engine result fusion, ranking, and deduplication."""

import unittest

from backend.memory.models.schemas import MemoryCategory, MemoryItem
from backend.memory.retrieval.fusion import (
    _get_item_dedup_key,
    deduplicate_results,
    filter_by_threshold,
)
from backend.memory.retrieval.types import MemorySearchResult, RetrievalSource


class TestFusionAndDeduplication(unittest.TestCase):
    def test_dedup_key_generation(self) -> None:
        item = MemoryItem(
            id=42,
            category=MemoryCategory.PROJECTS,
            key="hey_luck",
            content="Agent system",
        )
        res = MemorySearchResult(
            item=item,
            score=0.9,
            source=RetrievalSource.KEYWORD,
            text="projects hey_luck Agent system",
        )
        key = _get_item_dedup_key(res)
        self.assertEqual(key, "mem_id:42")

    def test_cross_engine_deduplication_and_corroboration_bonus(self) -> None:
        shared_item = MemoryItem(
            id=10,
            category=MemoryCategory.PREFERENCES,
            key="dark_mode",
            content="Prefers OLED dark theme",
            pinned=True,
        )

        res_keyword = MemorySearchResult(
            item=shared_item,
            score=0.7,
            source=RetrievalSource.KEYWORD,
            engine_score=3.5,
            text="dark mode oled theme",
            metadata={"matched_terms": ["dark", "mode"]},
        )

        res_semantic = MemorySearchResult(
            item=shared_item,
            score=0.75,
            source=RetrievalSource.SEMANTIC,
            engine_score=0.75,
            text="dark mode oled theme",
            metadata={"similarity": 0.75},
        )

        unrelated_item = MemoryItem(
            id=11,
            category=MemoryCategory.NOTES,
            key="meeting",
            content="Call with team on Friday",
        )
        res_other = MemorySearchResult(
            item=unrelated_item,
            score=0.4,
            source=RetrievalSource.KEYWORD,
            engine_score=1.5,
            text="meeting call",
        )

        results_by_engine = {
            RetrievalSource.KEYWORD: [res_keyword, res_other],
            RetrievalSource.SEMANTIC: [res_semantic],
        }

        fused = deduplicate_results(results_by_engine)

        # 3 initial entries merged into 2 distinct items
        self.assertEqual(len(fused), 2)

        # Shared item should be first and have both sources
        top = fused[0]
        self.assertEqual(top.item.id, 10)
        self.assertIn(RetrievalSource.KEYWORD, top.contributing_sources)
        self.assertIn(RetrievalSource.SEMANTIC, top.contributing_sources)
        self.assertEqual(top.metadata["contributing_engines_count"], 2)

        # Corroborated item gets high composite score
        self.assertGreater(top.score, 0.75)

    def test_filter_by_threshold_and_limit(self) -> None:
        items = [
            MemorySearchResult(
                item={"id": i},
                score=i * 0.1,
                source=RetrievalSource.KEYWORD,
                text=f"item {i}",
            )
            for i in range(10)
        ]
        # items scores: 0.0, 0.1, 0.2, ... 0.9

        filtered = filter_by_threshold(items, min_score=0.5, limit=3)
        self.assertEqual(len(filtered), 3)
        self.assertTrue(all(r.score >= 0.5 for r in filtered))


if __name__ == "__main__":
    unittest.main()
