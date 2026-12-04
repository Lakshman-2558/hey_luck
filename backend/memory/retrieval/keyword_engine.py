"""Keyword and exact token retrieval engine for Hey Luck Memory."""

from __future__ import annotations

import re
from typing import Any

from backend.core.logging import get_logger
from backend.memory.models.schemas import MemoryItem
from backend.memory.retrieval.types import (
    BaseRetrievalEngine,
    MemorySearchResult,
    RetrievalQuery,
    RetrievalSource,
)
from backend.memory.storage.storage import MemoryRepository

logger = get_logger(__name__)


def _extract_text(item: MemoryItem) -> str:
    """Flatten a MemoryItem into searchable plain text."""
    content_str = (
        item.content.model_dump_json()
        if hasattr(item.content, "model_dump_json")
        else str(item.content)
    )
    parts = [item.category.value]
    if item.key:
        parts.append(item.key)
    parts.append(content_str)
    return " ".join(parts)


class KeywordRetrievalEngine(BaseRetrievalEngine):
    """Retrieves memories using exact token, keyword, and field-weighted matching."""

    def __init__(
        self,
        repository: MemoryRepository | None = None,
        *,
        candidate_limit: int = 100,
    ) -> None:
        self._repository = repository or MemoryRepository()
        self._candidate_limit = candidate_limit

    @property
    def name(self) -> str:
        return "keyword_engine"

    @property
    def source_type(self) -> RetrievalSource:
        return RetrievalSource.KEYWORD

    def is_available(self) -> bool:
        return True

    def retrieve(self, query: RetrievalQuery) -> list[MemorySearchResult]:
        """Score candidate memories against query keywords with field weighting."""
        query_text = (query.query or "").strip().lower()
        query_tokens = set(re.findall(r"\w+", query_text))

        categories = [c.value if hasattr(c, "value") else str(c) for c in query.categories] if query.categories else [None]

        # Gather candidates from repository
        candidates: list[MemoryItem] = []
        seen_ids: set[int] = set()
        for cat in categories:
            try:
                items = self._repository.list(category=cat, limit=self._candidate_limit)
                for it in items:
                    if it.id is not None and it.id in seen_ids:
                        continue
                    if it.id is not None:
                        seen_ids.add(it.id)
                    candidates.append(it)
            except Exception as e:
                logger.error("KeywordRetrievalEngine candidate fetch error for cat=%s: %s", cat, e)

        results: list[MemorySearchResult] = []

        for item in candidates:
            item_text = _extract_text(item)
            key_text = (item.key or "").lower()
            content_text = (
                item.content.model_dump_json().lower()
                if hasattr(item.content, "model_dump_json")
                else str(item.content).lower()
            )
            cat_text = item.category.value.lower()

            matched_terms: list[str] = []
            score = 0.0

            if query_tokens:
                # Key matching (high weight: 3.0 per matched token)
                key_tokens = set(re.findall(r"\w+", key_text))
                key_matches = query_tokens.intersection(key_tokens)
                if key_matches:
                    score += len(key_matches) * 3.0
                    matched_terms.extend(key_matches)

                # Category matching (moderate weight: 2.0)
                if cat_text in query_tokens:
                    score += 2.0
                    matched_terms.append(cat_text)

                # Content token matching (1.5 per matched token)
                content_tokens = set(re.findall(r"\w+", content_text))
                content_matches = query_tokens.intersection(content_tokens)
                if content_matches:
                    score += len(content_matches) * 1.5
                    matched_terms.extend(content_matches)

                # Exact phrase bonus
                if len(query_text) > 3 and query_text in item_text.lower():
                    score += 4.0
                    matched_terms.append("exact_phrase")

                # If query tokens were provided but none matched, skip this item
                if not matched_terms:
                    continue

                # Intrinsic value weighting for matching items
                if item.pinned:
                    score += 2.0
                score += item.priority * 0.2
                score += item.importance * 1.0

            elif query.categories:
                # If no query text was provided but category was filtered, return candidates based on intrinsic weight
                score = 1.0 + (3.0 if item.pinned else 0.0) + (item.priority * 0.2)
            else:
                # Neither query terms nor category filter provided
                continue

            if score > 0:
                # Normalize raw score roughly between 0.0 and 1.0 for fusion
                normalized_score = min(1.0, score / 15.0)
                results.append(
                    MemorySearchResult(
                        item=item,
                        score=normalized_score,
                        source=self.source_type,
                        contributing_sources=[self.source_type],
                        engine_score=score,
                        text=item_text,
                        metadata={
                            "matched_terms": list(set(matched_terms)),
                            "pinned": item.pinned,
                            "priority": item.priority,
                            "importance": item.importance,
                        },
                    )
                )

        results.sort(key=lambda r: r.score, reverse=True)
        return results[: query.limit]
