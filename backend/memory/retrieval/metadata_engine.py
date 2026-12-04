"""Metadata and attribute filter retrieval engine for Hey Luck Memory."""

from __future__ import annotations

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


def _extract_payload_dict(item: MemoryItem) -> dict[str, Any]:
    """Extract dictionary from memory item content if structured."""
    if hasattr(item.content, "model_dump"):
        return item.content.model_dump()
    if isinstance(item.content, dict):
        return item.content
    return {}


class MetadataFilterEngine(BaseRetrievalEngine):
    """Retrieves memories strictly or primarily through metadata/attribute filters."""

    def __init__(
        self,
        repository: MemoryRepository | None = None,
        *,
        candidate_limit: int = 150,
    ) -> None:
        self._repository = repository or MemoryRepository()
        self._candidate_limit = candidate_limit

    @property
    def name(self) -> str:
        return "metadata_engine"

    @property
    def source_type(self) -> RetrievalSource:
        return RetrievalSource.METADATA

    def is_available(self) -> bool:
        return True

    def retrieve(self, query: RetrievalQuery) -> list[MemorySearchResult]:
        """Filters memories based on category, key, status, priority, and pinned state."""
        categories = [
            c.value if hasattr(c, "value") else str(c) for c in query.categories
        ] if query.categories else [None]

        # Gather candidates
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
                logger.error("MetadataFilterEngine candidate fetch error for cat=%s: %s", cat, e)

        filters = query.metadata_filters or {}
        results: list[MemorySearchResult] = []

        for item in candidates:
            payload = _extract_payload_dict(item)
            matches_all_filters = True
            matched_filter_keys: list[str] = []

            # 1. Pinned filter
            if "pinned" in filters:
                if item.pinned != bool(filters["pinned"]):
                    matches_all_filters = False
                else:
                    matched_filter_keys.append("pinned")

            # 2. Priority min filter
            if "priority_min" in filters:
                if item.priority < int(filters["priority_min"]):
                    matches_all_filters = False
                else:
                    matched_filter_keys.append("priority_min")

            # 3. Importance min filter
            if "importance_min" in filters:
                if item.importance < float(filters["importance_min"]):
                    matches_all_filters = False
                else:
                    matched_filter_keys.append("importance_min")

            # 4. Key exact or case-insensitive match
            if "key" in filters:
                expected_key = str(filters["key"]).strip().lower()
                actual_key = (item.key or "").strip().lower()
                if actual_key != expected_key:
                    matches_all_filters = False
                else:
                    matched_filter_keys.append("key")

            # 5. Payload attributes (e.g., status, pref_key, repo_path)
            for fk, fv in filters.items():
                if fk in ("pinned", "priority_min", "importance_min", "key"):
                    continue
                if fk in payload:
                    actual_val = payload[fk]
                    if str(actual_val).lower() != str(fv).lower():
                        matches_all_filters = False
                    else:
                        matched_filter_keys.append(fk)
                else:
                    # Filter specified a field not present in this payload
                    matches_all_filters = False

            if not matches_all_filters:
                continue

            # Base score for matching all specified filters
            filter_ratio = (
                len(matched_filter_keys) / len(filters) if filters else 0.5
            )
            score = 0.5 + (filter_ratio * 0.3)
            if item.pinned:
                score += 0.15
            score += min(0.1, item.priority * 0.01)

            final_score = min(1.0, score)

            content_str = (
                item.content.model_dump_json()
                if hasattr(item.content, "model_dump_json")
                else str(item.content)
            )
            text_rep = f"[{item.category.value}] {item.key or ''}: {content_str}"

            results.append(
                MemorySearchResult(
                    item=item,
                    score=final_score,
                    source=self.source_type,
                    contributing_sources=[self.source_type],
                    engine_score=score,
                    text=text_rep,
                    metadata={
                        "matched_filters": matched_filter_keys,
                        "pinned": item.pinned,
                        "priority": item.priority,
                        "category": item.category.value,
                    },
                )
            )

        results.sort(key=lambda r: r.score, reverse=True)
        return results[: query.limit]
