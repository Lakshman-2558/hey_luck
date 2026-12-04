"""Knowledge Graph retrieval engine adapter for Unified Memory Retrieval.

Wraps KnowledgeGraphService so graph entities and relationships can participate
in multi-engine search, ranking, and deduplication alongside keyword, metadata,
semantic, conversation, and RAG engines.
"""

from __future__ import annotations

from typing import Any

from backend.core.logging import get_logger
from backend.knowledge_graph.models import GraphSearchResult
from backend.knowledge_graph.service import KnowledgeGraphService
from backend.memory.retrieval.types import (
    BaseRetrievalEngine,
    MemorySearchResult,
    RetrievalQuery,
    RetrievalSource,
)

logger = get_logger(__name__)


class KnowledgeGraphRetrievalEngine(BaseRetrievalEngine):
    """Retrieval engine adapter for KnowledgeGraphService."""

    def __init__(self, kg_service: KnowledgeGraphService) -> None:
        self._kg_service = kg_service

    @property
    def name(self) -> str:
        return "knowledge_graph_engine"

    @property
    def source_type(self) -> RetrievalSource:
        return RetrievalSource.GRAPH

    def is_available(self) -> bool:
        return self._kg_service is not None

    def retrieve(self, query: RetrievalQuery) -> list[MemorySearchResult]:
        """Search the knowledge graph for matching entities and expand their 1-hop neighborhood."""
        query_text = (query.query or "").strip()
        if not query_text:
            return []

        try:
            # 1. Search seed entities matching query
            matched_entities = self._kg_service.search_entities(query_text, limit=query.limit)
            if not matched_entities:
                return []

            results: list[MemorySearchResult] = []
            for idx, ent in enumerate(matched_entities):
                # Calculate ranking score: exact canonical matches get 0.95, others 0.8 - decay
                is_exact = ent.canonical_name == query_text.lower() or any(
                    a.lower() == query_text.lower() for a in ent.aliases
                )
                base_score = 0.95 if is_exact else max(0.4, 0.85 - (idx * 0.05))

                # Fetch 1-hop subgraph for context
                subgraph, _ = self._kg_service.traverser.k_hop_subgraph(
                    [ent.id], max_depth=1, max_nodes=10
                )

                # Format text summary
                attr_summary = ", ".join(f"{k}={v}" for k, v in ent.attributes.items())
                text_repr = f"Entity: {ent.name} ({ent.entity_type})"
                if attr_summary:
                    text_repr += f" | Attributes: {attr_summary}"
                if ent.aliases:
                    text_repr += f" | Aliases: {', '.join(ent.aliases)}"

                connected_edges = subgraph.get_edges_for_node(ent.id)
                if connected_edges:
                    rel_summary = ", ".join(e.relation_type for e in connected_edges[:3])
                    text_repr += f" | Relations: {rel_summary}"

                payload = GraphSearchResult(
                    entity=ent,
                    score=base_score,
                    subgraph=subgraph,
                    match_type="exact" if is_exact else "search",
                )

                res = MemorySearchResult(
                    item=ent,  # Primary item is the Entity
                    score=base_score,
                    source=RetrievalSource.GRAPH,
                    contributing_sources=[RetrievalSource.GRAPH],
                    engine_score=base_score,
                    text=text_repr,
                    metadata={
                        "canonical_name": ent.canonical_name,
                        "entity_type": ent.entity_type,
                        "source": ent.source,
                        "graph_result": payload.model_dump(),
                    },
                )
                results.append(res)

            return results
        except Exception as exc:
            logger.warning("KnowledgeGraphRetrievalEngine retrieve error: %s", exc)
            return []
