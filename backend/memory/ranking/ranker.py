"""Memory Ranker for Hey Luck (Phase 2 - Lesson 10).

Scores candidate memories based on semantic/query relevance, priority,
recency, and importance. Pure read-only ranking: NEVER mutates SQLite data.
"""

from __future__ import annotations

import re
from typing import Any

from backend.memory.models.schemas import MemoryItem


class MemoryRanker:
    """Calculates relevance scores for memories to optimize Gemini context injection."""

    def score_memory(self, item: MemoryItem, query: str) -> float:
        """Calculate ranking score for a single memory item relative to a query."""
        score = 0.0

        # Pinned bonus (3.0 points)
        if item.pinned:
            score += 3.0

        # Priority weight (0 to 10 scale -> max 2.5 points)
        score += item.priority * 0.25

        # Importance score (0.0 to 1.0 scale -> max 2.0 points)
        score += item.importance * 2.0

        # Keyword match scoring (2.0 points per matching query word)
        if query and query.strip():
            query_words = set(re.findall(r"\w+", query.lower()))
            content_str = (
                item.content.model_dump_json()
                if hasattr(item.content, "model_dump_json")
                else str(item.content)
            )
            searchable_text = f"{item.category.value} {item.key or ''} {content_str}".lower()
            memory_words = set(re.findall(r"\w+", searchable_text))

            matches = query_words.intersection(memory_words)
            score += len(matches) * 2.0

        return score

    def rank(
        self, memories: list[MemoryItem], query: str
    ) -> list[tuple[MemoryItem, float]]:
        """Return memories sorted descending by calculated relevance score."""
        scored = [(item, self.score_memory(item, query)) for item in memories]
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored
