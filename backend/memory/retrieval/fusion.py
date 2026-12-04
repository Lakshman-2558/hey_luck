"""Result fusion, score normalization, multi-engine ranking, and deduplication."""

from __future__ import annotations

from typing import Any

from backend.core.logging import get_logger
from backend.memory.models.schemas import ConversationTurn, MemoryItem, UserProfile
from backend.memory.retrieval.types import MemorySearchResult, RetrievalSource

logger = get_logger(__name__)

DEFAULT_ENGINE_WEIGHTS: dict[RetrievalSource, float] = {
    RetrievalSource.KEYWORD: 1.0,
    RetrievalSource.METADATA: 1.1,
    RetrievalSource.SEMANTIC: 1.2,
    RetrievalSource.CONVERSATION: 0.9,
    RetrievalSource.PROFILE: 1.0,
    RetrievalSource.RAG: 1.15,
    RetrievalSource.GRAPH: 1.1,
}


def _get_item_dedup_key(result: MemorySearchResult) -> str:
    """Derive a stable deduplication key for various retrieved entities."""
    item = result.item
    if isinstance(item, MemoryItem):
        if item.id is not None:
            return f"mem_id:{item.id}"
        if item.key:
            return f"mem_key:{item.category.value}:{item.key.lower()}"
        return f"mem_content:{item.category.value}:{result.text[:60].lower()}"

    if isinstance(item, ConversationTurn):
        sid = item.session_id or "default"
        return f"turn:{sid}:{item.role}:{item.content[:50].lower()}"

    if isinstance(item, UserProfile):
        field_name = result.metadata.get("field", "identity")
        return f"profile:{field_name}"

    if hasattr(item, "document_id") and hasattr(item, "chunk_index"):
        return f"rag_chunk:{item.document_id}:{item.chunk_index}"

    if hasattr(item, "canonical_name") and hasattr(item, "id"):
        return f"kg_entity:{item.id}"

    if hasattr(item, "relation_type") and hasattr(item, "id"):
        return f"kg_rel:{item.id}"

    if isinstance(item, dict):
        if "id" in item:
            return f"dict_id:{item['id']}"
        if "key" in item:
            return f"dict_key:{item.get('category')}:{str(item['key']).lower()}"
        if "document_id" in item:
            return f"rag_chunk:{item['document_id']}:{item.get('chunk_index', 0)}"

    return f"raw:{result.source.value}:{result.text[:60].lower()}"


def deduplicate_results(
    results_by_engine: dict[RetrievalSource, list[MemorySearchResult]],
    *,
    engine_weights: dict[RetrievalSource, float] | None = None,
    rrf_k: int = 60,
) -> list[MemorySearchResult]:
    """Combines multi-engine results using Reciprocal Rank Fusion (RRF) and deduplication.

    Items returned by multiple engines receive a multi-engine corroboration bonus.
    """
    weights = engine_weights or DEFAULT_ENGINE_WEIGHTS
    merged_map: dict[str, MemorySearchResult] = {}
    rrf_scores: dict[str, float] = {}

    for source, results in results_by_engine.items():
        w = weights.get(source, 1.0)
        for rank, res in enumerate(results):
            dedup_key = _get_item_dedup_key(res)

            # RRF formula: weight / (k + rank)
            rrf_add = w / (rrf_k + rank + 1)
            rrf_scores[dedup_key] = rrf_scores.get(dedup_key, 0.0) + rrf_add

            if dedup_key not in merged_map:
                # Store a clone/copy so we can mutate metadata safely
                merged_res = MemorySearchResult(
                    item=res.item,
                    score=res.score,
                    source=res.source,
                    contributing_sources=[res.source],
                    engine_score=res.engine_score,
                    text=res.text,
                    metadata=dict(res.metadata),
                )
                merged_map[dedup_key] = merged_res
            else:
                existing = merged_map[dedup_key]
                if res.source not in existing.contributing_sources:
                    existing.contributing_sources.append(res.source)
                # Keep highest individual engine score as primary
                if res.engine_score > existing.engine_score:
                    existing.engine_score = res.engine_score
                    existing.source = res.source
                # Merge metadata fields
                for mk, mv in res.metadata.items():
                    if mk not in existing.metadata:
                        existing.metadata[mk] = mv

    # Calculate final composite score
    fused_results: list[MemorySearchResult] = []
    max_rrf = max(rrf_scores.values()) if rrf_scores else 1.0

    for dedup_key, res in merged_map.items():
        rrf_norm = rrf_scores[dedup_key] / max_rrf if max_rrf > 0 else 0.0

        # Corroboration bonus: items surfaced by 2+ engines get boosted
        corroboration_bonus = (len(res.contributing_sources) - 1) * 0.15

        # Weighted blend between raw normalized engine score and RRF score
        composite = min(1.0, (0.5 * res.score) + (0.4 * rrf_norm) + corroboration_bonus)

        # Respect intrinsic priority/pinned status if it's a MemoryItem
        if isinstance(res.item, MemoryItem):
            if res.item.pinned:
                composite = min(1.0, composite + 0.1)

        res.score = round(composite, 4)
        res.metadata["rrf_rank_score"] = round(rrf_norm, 4)
        res.metadata["contributing_engines_count"] = len(res.contributing_sources)
        fused_results.append(res)

    # Sort descending by composite score
    fused_results.sort(key=lambda r: r.score, reverse=True)
    return fused_results


def filter_by_threshold(
    results: list[MemorySearchResult],
    *,
    min_score: float = 0.05,
    limit: int = 20,
) -> list[MemorySearchResult]:
    """Filter out results below minimum relevance score and trim to limit."""
    filtered = [r for r in results if r.score >= min_score]
    return filtered[:limit]
