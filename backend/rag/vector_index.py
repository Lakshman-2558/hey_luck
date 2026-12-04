"""Vector indexing abstraction for RAG chunks with pluggable embeddings and local fallback."""

from __future__ import annotations

import math
import re
from typing import Any, Callable

from backend.core.logging import get_logger
from backend.rag.models import DocumentChunk

logger = get_logger(__name__)


def _text_to_vector(text: str) -> dict[str, float]:
    """Convert text to an L2-normalized term-frequency sparse vector."""
    words = re.findall(r"\w+", text.lower())
    if not words:
        return {}
    counts: dict[str, float] = {}
    for w in words:
        counts[w] = counts.get(w, 0.0) + 1.0

    norm = math.sqrt(sum(v * v for v in counts.values()))
    if norm > 0:
        return {w: v / norm for w, v in counts.items()}
    return counts


def _cosine_similarity(vec1: dict[str, float], vec2: dict[str, float]) -> float:
    """Compute dot product of two L2-normalized sparse vectors."""
    if not vec1 or not vec2:
        return 0.0
    common = set(vec1.keys()).intersection(vec2.keys())
    return sum(vec1[k] * vec2[k] for k in common)


class RAGVectorIndex:
    """In-memory vector index for document chunks with pluggable dense embedding support."""

    def __init__(
        self,
        embed_fn: Callable[[str], list[float]] | None = None,
        *,
        enabled: bool = True,
    ) -> None:
        self._embed_fn = embed_fn
        self._enabled = enabled
        # Maps chunk_id -> {"chunk": DocumentChunk, "sparse_vec": dict, "dense_vec": list | None}
        self._entries: dict[str, dict[str, Any]] = {}

    def is_available(self) -> bool:
        return self._enabled

    def add_chunk(self, chunk: DocumentChunk) -> None:
        """Add or update a single chunk in the index."""
        if not self._enabled:
            return

        sparse_vec = _text_to_vector(chunk.text)
        dense_vec = None
        if self._embed_fn:
            try:
                dense_vec = self._embed_fn(chunk.text)
            except Exception as e:
                logger.warning("Dense embedding failed for chunk %s: %s", chunk.id, e)

        self._entries[chunk.id] = {
            "chunk": chunk,
            "sparse_vec": sparse_vec,
            "dense_vec": dense_vec,
            "document_id": chunk.document_id,
        }

    def add_chunks(self, chunks: list[DocumentChunk]) -> None:
        """Bulk add chunks to the vector index."""
        for chunk in chunks:
            self.add_chunk(chunk)

    def remove_chunks_for_document(self, document_id: str) -> int:
        """Remove all indexed chunks belonging to a document."""
        to_delete = [
            cid for cid, entry in self._entries.items()
            if entry["document_id"] == document_id
        ]
        for cid in to_delete:
            self._entries.pop(cid, None)
        return len(to_delete)

    def search(self, query: str, top_k: int = 10) -> list[tuple[str, float]]:
        """Search vector index and return sorted list of (chunk_id, similarity_score)."""
        if not self._enabled or not query or not self._entries:
            return []

        query_sparse = _text_to_vector(query)
        if not query_sparse:
            return []

        results: list[tuple[str, float]] = []

        for chunk_id, entry in self._entries.items():
            sim = _cosine_similarity(query_sparse, entry["sparse_vec"])
            if sim > 0.0:
                results.append((chunk_id, sim))

        results.sort(key=lambda x: x[1], reverse=True)
        return results[:top_k]

    def clear(self) -> None:
        """Clear all indexed vectors."""
        self._entries.clear()

    @property
    def total_indexed(self) -> int:
        return len(self._entries)
