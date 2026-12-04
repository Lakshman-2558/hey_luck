"""Semantic and vector retrieval engine for Hey Luck Memory.

Provides a pluggable VectorIndex abstraction with a zero-dependency local cosine similarity
index as default, and full graceful degradation if vector services are unavailable.
"""

from __future__ import annotations

import math
import re
from abc import ABC, abstractmethod
from typing import Any, Callable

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


def _text_to_vector(text: str) -> dict[str, float]:
    """Convert text to a normalized term-frequency vector for zero-dependency cosine similarity."""
    words = re.findall(r"\w+", text.lower())
    if not words:
        return {}
    counts: dict[str, float] = {}
    for w in words:
        counts[w] = counts.get(w, 0.0) + 1.0

    # L2 normalize
    norm = math.sqrt(sum(v * v for v in counts.values()))
    if norm > 0:
        return {w: v / norm for w, v in counts.items()}
    return counts


def _cosine_similarity(vec1: dict[str, float], vec2: dict[str, float]) -> float:
    """Compute dot product between two L2-normalized sparse vectors."""
    if not vec1 or not vec2:
        return 0.0
    common_keys = set(vec1.keys()).intersection(vec2.keys())
    return sum(vec1[k] * vec2[k] for k in common_keys)


class BaseVectorIndex(ABC):
    """Interface for vector indices storing and querying memory embeddings."""

    @abstractmethod
    def index_item(self, item_id: str | int, text: str, metadata: dict[str, Any] | None = None) -> None:
        ...

    @abstractmethod
    def search(self, query_text: str, limit: int = 20) -> list[tuple[str | int, float]]:
        """Returns list of (item_id, similarity_score)."""
        ...

    @abstractmethod
    def is_ready(self) -> bool:
        ...


class InMemoryCosineVectorIndex(BaseVectorIndex):
    """Default zero-dependency in-memory vector index utilizing cosine similarity."""

    def __init__(self, embed_fn: Callable[[str], list[float]] | None = None) -> None:
        self._embed_fn = embed_fn
        # Map item_id -> (sparse_vector, dense_vector, metadata)
        self._entries: dict[str | int, dict[str, Any]] = {}

    def index_item(self, item_id: str | int, text: str, metadata: dict[str, Any] | None = None) -> None:
        sparse_vec = _text_to_vector(text)
        dense_vec = None
        if self._embed_fn:
            try:
                dense_vec = self._embed_fn(text)
            except Exception as e:
                logger.warning("Embedding function failed for item %s: %s", item_id, e)
        self._entries[item_id] = {
            "text": text,
            "sparse_vec": sparse_vec,
            "dense_vec": dense_vec,
            "metadata": metadata or {},
        }

    def search(self, query_text: str, limit: int = 20) -> list[tuple[str | int, float]]:
        if not query_text or not self._entries:
            return []

        query_sparse = _text_to_vector(query_text)
        results: list[tuple[str | int, float]] = []

        for item_id, entry in self._entries.items():
            sparse_score = _cosine_similarity(query_sparse, entry["sparse_vec"])
            results.append((item_id, sparse_score))

        results.sort(key=lambda x: x[1], reverse=True)
        return results[:limit]

    def is_ready(self) -> bool:
        return True


class SemanticRetrievalEngine(BaseRetrievalEngine):
    """Semantic/vector retrieval engine with graceful fallback support."""

    def __init__(
        self,
        repository: MemoryRepository | None = None,
        vector_index: BaseVectorIndex | None = None,
        *,
        enabled: bool = True,
    ) -> None:
        self._repository = repository or MemoryRepository()
        self._vector_index = vector_index or InMemoryCosineVectorIndex()
        self._enabled = enabled

    @property
    def name(self) -> str:
        return "semantic_engine"

    @property
    def source_type(self) -> RetrievalSource:
        return RetrievalSource.SEMANTIC

    def is_available(self) -> bool:
        if not self._enabled:
            return False
        try:
            return self._vector_index.is_ready()
        except Exception:
            return False

    def sync_from_repository(self, limit: int = 200) -> None:
        """Sync active repository memories into the vector index."""
        try:
            items = self._repository.list(limit=limit)
            for item in items:
                if item.id is not None:
                    content_str = (
                        item.content.model_dump_json()
                        if hasattr(item.content, "model_dump_json")
                        else str(item.content)
                    )
                    full_text = f"{item.category.value} {item.key or ''} {content_str}"
                    self._vector_index.index_item(
                        item.id,
                        full_text,
                        metadata={"category": item.category.value, "key": item.key},
                    )
        except Exception as e:
            logger.error("Failed to sync memories into semantic vector index: %s", e)

    def retrieve(self, query: RetrievalQuery) -> list[MemorySearchResult]:
        """Executes vector/semantic search with graceful error recovery."""
        if not self.is_available():
            logger.debug("SemanticRetrievalEngine is unavailable; skipping.")
            return []

        query_text = (query.query or "").strip()
        if not query_text:
            return []

        try:
            # Sync any memory candidates to ensure the index is populated
            self.sync_from_repository()

            matches = self._vector_index.search(query_text, limit=query.limit * 2)
            results: list[MemorySearchResult] = []

            for item_id, sim_score in matches:
                if sim_score <= 0.0:
                    continue

                # Load memory item from repository
                try:
                    int_id = int(item_id)
                    item = self._repository.get(int_id)
                except (ValueError, TypeError):
                    item = None

                if not item:
                    continue

                # Filter categories if specified
                if query.categories:
                    allowed_cats = {
                        c.value if hasattr(c, "value") else str(c)
                        for c in query.categories
                    }
                    if item.category.value not in allowed_cats:
                        continue

                content_str = (
                    item.content.model_dump_json()
                    if hasattr(item.content, "model_dump_json")
                    else str(item.content)
                )
                text_rep = f"[{item.category.value}] {item.key or ''}: {content_str}"

                # Boost slightly if pinned or high priority
                composite_score = sim_score
                if item.pinned:
                    composite_score = min(1.0, composite_score + 0.1)

                results.append(
                    MemorySearchResult(
                        item=item,
                        score=composite_score,
                        source=self.source_type,
                        contributing_sources=[self.source_type],
                        engine_score=sim_score,
                        text=text_rep,
                        metadata={
                            "similarity": round(sim_score, 4),
                            "pinned": item.pinned,
                            "category": item.category.value,
                        },
                    )
                )

            results.sort(key=lambda r: r.score, reverse=True)
            return results[: query.limit]

        except Exception as exc:
            logger.exception("SemanticRetrievalEngine search error (falling back gracefully): %s", exc)
            return []
