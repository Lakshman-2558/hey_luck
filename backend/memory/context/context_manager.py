"""Context Manager for Hey Luck.

Retrieves, scores, ranks, deduplicates, and limits long-term memory context
before presenting structured facts to GeminiService.
"""

from __future__ import annotations

import json
import re
from typing import Any

from backend.core.logging import get_logger
from backend.memory.models.schemas import MemoryItem
from backend.memory.storage.storage import MemoryRepository

logger = get_logger(__name__)


class ContextManager:
    """Orchestrates memory context preparation for Gemini without direct SQL or LLM calls."""

    def __init__(
        self,
        repository: MemoryRepository | None = None,
        *,
        token_budget: int = 800,
    ) -> None:
        self._repository = repository or MemoryRepository()
        self._token_budget = token_budget

    def _estimate_tokens(self, text: str) -> int:
        """Simple character-based token estimator (~4 chars per token)."""
        return max(1, len(text) // 4)

    def rank_memories(
        self, memories: list[MemoryItem], query: str
    ) -> list[tuple[MemoryItem, float]]:
        """Scores memories based on keyword matching, priority, and pinned status."""
        query_words = set(re.findall(r"\w+", query.lower())) if query else set()

        scored: list[tuple[MemoryItem, float]] = []

        for item in memories:
            score = 0.0

            # Pinned bonus
            if item.pinned:
                score += 3.0

            # Priority weight (0 to 10)
            score += item.priority * 0.5

            # Keyword matching against key, category, and string content
            content_str = (
                item.content.model_dump_json()
                if hasattr(item.content, "model_dump_json")
                else str(item.content)
            )
            searchable_text = f"{item.category.value} {item.key or ''} {content_str}".lower()
            memory_words = set(re.findall(r"\w+", searchable_text))

            matches = query_words.intersection(memory_words)
            score += len(matches) * 2.0

            scored.append((item, score))

        # Sort descending by score
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored

    def deduplicate_memories(self, memories: list[MemoryItem]) -> list[MemoryItem]:
        """Deduplicates memories sharing the same key, keeping the latest valid entry."""
        seen_keys: set[str] = set()
        deduped: list[MemoryItem] = []

        for item in memories:
            if item.key:
                dedup_identifier = f"{item.category.value}:{item.key.lower()}"
                if dedup_identifier in seen_keys:
                    continue
                seen_keys.add(dedup_identifier)
            deduped.append(item)

        return deduped

    def filter_memories(
        self,
        scored_memories: list[tuple[MemoryItem, float]],
        *,
        min_score: float = 0.1,
    ) -> list[MemoryItem]:
        """Filters out memories with scores below the minimum relevance threshold."""
        return [item for item, score in scored_memories if score >= min_score]

    def build_context(
        self,
        memories: list[MemoryItem],
        *,
        custom_budget: int | None = None,
    ) -> dict[str, Any]:
        """Packages memories into a structured dictionary while respecting token budget."""
        budget = custom_budget if custom_budget is not None else self._token_budget

        selected_memories: list[dict[str, Any]] = []
        current_tokens = 0

        for item in memories:
            content_val = (
                item.content.model_dump()
                if hasattr(item.content, "model_dump")
                else item.content
            )

            entry = {
                "category": item.category.value,
                "key": item.key,
                "content": content_val,
            }

            entry_tokens = self._estimate_tokens(json.dumps(entry, default=str))
            if current_tokens + entry_tokens > budget:
                logger.warning(
                    f"Token budget ({budget}) reached. Skipping remaining {len(memories) - len(selected_memories)} memories."
                )
                break

            selected_memories.append(entry)
            current_tokens += entry_tokens

        return {"memories": selected_memories}

    def retrieve_context(
        self,
        query: str,
        *,
        max_candidates: int = 50,
    ) -> dict[str, Any]:
        """Main entry point: fetches candidates, ranks, deduplicates, filters, and formats context."""
        try:
            raw_memories = self._repository.list(limit=max_candidates)
        except Exception as e:
            logger.error(f"Failed to fetch memories from repository: {e}")
            return {"memories": []}

        if not raw_memories:
            return {"memories": []}

        # 1. Deduplicate candidates
        deduped = self.deduplicate_memories(raw_memories)

        # 2. Rank candidates by relevance to query
        scored = self.rank_memories(deduped, query)

        # 3. Filter candidates below threshold
        filtered = self.filter_memories(scored, min_score=0.1)

        # 4. Fit into token budget and build structured context
        return self.build_context(filtered)
