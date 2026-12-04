"""RAG Retrieval Engine integrating RAGService with Phase 1 MemoryRetrievalService."""

from __future__ import annotations

from typing import Any

from backend.core.logging import get_logger
from backend.memory.retrieval.types import (
    BaseRetrievalEngine,
    MemorySearchResult,
    RetrievalQuery,
    RetrievalSource,
)
from backend.rag.service import RAGService

logger = get_logger(__name__)


class RAGRetrievalEngine(BaseRetrievalEngine):
    """Retrieval engine adapter allowing RAG document chunks to participate in multi-engine search."""

    def __init__(self, rag_service: RAGService | None = None) -> None:
        self._rag_service = rag_service or RAGService()

    @property
    def name(self) -> str:
        return "rag_engine"

    @property
    def source_type(self) -> RetrievalSource:
        return RetrievalSource.RAG

    def is_available(self) -> bool:
        return True

    def retrieve(self, query: RetrievalQuery) -> list[MemorySearchResult]:
        """Search document chunks and wrap as standardized MemorySearchResult envelopes."""
        query_text = (query.query or "").strip()
        if not query_text:
            return []

        try:
            rag_results = self._rag_service.search(
                query_text,
                top_k=query.limit,
                relevance_threshold=query.min_score,
            )

            converted: list[MemorySearchResult] = []
            for r in rag_results:
                doc_name = r.document.filename if r.document else "document"
                converted.append(
                    MemorySearchResult(
                        item=r.chunk,
                        score=r.score,
                        source=self.source_type,
                        contributing_sources=[self.source_type],
                        engine_score=r.engine_score,
                        text=r.chunk.text,
                        metadata={
                            "document_id": r.chunk.document_id,
                            "chunk_index": r.chunk.chunk_index,
                            "filename": doc_name,
                            "citation": r.citation,
                        },
                    )
                )

            return converted
        except Exception as e:
            logger.error("RAGRetrievalEngine failed gracefully: %s", e)
            return []
