"""Unified Memory Retrieval Service for Hey Luck.

Coordinates multiple retrieval engines (keyword, metadata, semantic, conversation, profile)
under a single unified API with configurable strategies, deduplication, and graceful fallback.
"""

from __future__ import annotations

from typing import Any

from backend.core.logging import get_logger
from backend.memory.long_term.profile_repository import ProfileRepository
from backend.memory.retrieval.conversation_engine import ConversationRetrievalEngine
from backend.memory.retrieval.fusion import (
    DEFAULT_ENGINE_WEIGHTS,
    deduplicate_results,
    filter_by_threshold,
)
from backend.memory.retrieval.keyword_engine import KeywordRetrievalEngine
from backend.memory.retrieval.metadata_engine import MetadataFilterEngine
from backend.memory.retrieval.profile_engine import ProfileRetrievalEngine
from backend.memory.retrieval.semantic_engine import SemanticRetrievalEngine
from backend.memory.retrieval.types import (
    BaseRetrievalEngine,
    MemorySearchResult,
    RetrievalQuery,
    RetrievalSource,
    RetrievalStrategy,
)
from backend.memory.short_term.session_manager import SessionManager
from backend.memory.storage.storage import MemoryRepository

logger = get_logger(__name__)


class MemoryRetrievalService:
    """Unified multi-engine memory retrieval orchestrator."""

    def __init__(
        self,
        *,
        default_strategy: RetrievalStrategy = RetrievalStrategy.HYBRID,
        engine_weights: dict[RetrievalSource, float] | None = None,
    ) -> None:
        self._engines: dict[str, BaseRetrievalEngine] = {}
        self._default_strategy = default_strategy
        self._engine_weights = engine_weights or dict(DEFAULT_ENGINE_WEIGHTS)

    def register_engine(self, engine: BaseRetrievalEngine) -> None:
        """Register a retrieval engine implementation."""
        self._engines[engine.name] = engine
        logger.info("Registered memory retrieval engine: %s (source=%s)", engine.name, engine.source_type)

    def unregister_engine(self, engine_name: str) -> None:
        """Remove a registered engine by name."""
        self._engines.pop(engine_name, None)

    def get_engine(self, engine_name: str) -> BaseRetrievalEngine | None:
        """Get an engine instance by name."""
        return self._engines.get(engine_name)

    def list_engines(self) -> list[str]:
        """Return names of all registered retrieval engines."""
        return list(self._engines.keys())

    def _select_engines_for_strategy(
        self,
        strategy: RetrievalStrategy,
        query: RetrievalQuery,
    ) -> list[BaseRetrievalEngine]:
        """Determine which engines should participate in query execution."""
        selected: list[BaseRetrievalEngine] = []

        if strategy == RetrievalStrategy.KEYWORD_ONLY:
            eng = self.get_engine("keyword_engine")
            if eng and eng.is_available():
                selected.append(eng)
            return selected

        if strategy == RetrievalStrategy.METADATA_ONLY:
            eng = self.get_engine("metadata_engine")
            if eng and eng.is_available():
                selected.append(eng)
            return selected

        if strategy == RetrievalStrategy.CONVERSATION_ONLY:
            eng = self.get_engine("conversation_engine")
            if eng and eng.is_available():
                selected.append(eng)
            return selected

        if strategy == RetrievalStrategy.SEMANTIC_PREFERRED:
            sem_eng = self.get_engine("semantic_engine")
            if sem_eng and sem_eng.is_available():
                selected.append(sem_eng)
            else:
                logger.info("Semantic engine unavailable in SEMANTIC_PREFERRED; falling back to keyword and metadata.")
                for name in ("keyword_engine", "metadata_engine"):
                    eng = self.get_engine(name)
                    if eng and eng.is_available():
                        selected.append(eng)
            return selected

        # Default: HYBRID strategy
        # Include keyword and semantic (if available)
        for name in ("keyword_engine", "semantic_engine"):
            eng = self.get_engine(name)
            if eng and eng.is_available():
                selected.append(eng)

        # Include metadata engine if filters or categories are supplied
        if query.metadata_filters or query.categories:
            eng = self.get_engine("metadata_engine")
            if eng and eng.is_available() and eng not in selected:
                selected.append(eng)

        # Include conversation engine if explicitly requested
        if query.include_conversation:
            eng = self.get_engine("conversation_engine")
            if eng and eng.is_available() and eng not in selected:
                selected.append(eng)

        # Include profile engine if explicitly requested
        if query.include_profile:
            eng = self.get_engine("profile_engine")
            if eng and eng.is_available() and eng not in selected:
                selected.append(eng)

        # Include RAG engine if explicitly requested
        if getattr(query, "include_rag", False):
            eng = self.get_engine("rag_engine")
            if eng and eng.is_available() and eng not in selected:
                selected.append(eng)

        # Include Knowledge Graph engine if explicitly requested
        if getattr(query, "include_graph", False):
            eng = self.get_engine("knowledge_graph_engine")
            if eng and eng.is_available() and eng not in selected:
                selected.append(eng)

        return selected

    def retrieve(
        self,
        query: RetrievalQuery | str,
        *,
        strategy: RetrievalStrategy | None = None,
        categories: list[Any] | None = None,
        metadata_filters: dict[str, Any] | None = None,
        limit: int | None = None,
        min_score: float | None = None,
        include_conversation: bool = False,
        include_profile: bool = False,
        include_rag: bool = False,
        include_graph: bool = False,
    ) -> list[MemorySearchResult]:
        """Unified entry point for memory search across all engines."""
        if isinstance(query, str):
            structured_query = RetrievalQuery(
                query=query,
                categories=categories,
                metadata_filters=metadata_filters,
                limit=limit or 20,
                min_score=min_score if min_score is not None else 0.05,
                include_conversation=include_conversation,
                include_profile=include_profile,
                include_rag=include_rag,
                include_graph=include_graph,
            )
        else:
            structured_query = query
            if categories is not None:
                structured_query.categories = categories
            if metadata_filters is not None:
                structured_query.metadata_filters = metadata_filters
            if limit is not None:
                structured_query.limit = limit
            if min_score is not None:
                structured_query.min_score = min_score
            if include_rag:
                structured_query.include_rag = include_rag
            if include_graph:
                structured_query.include_graph = include_graph

        active_strategy = strategy or self._default_strategy
        engines_to_run = self._select_engines_for_strategy(active_strategy, structured_query)

        # If semantic preferred was chosen but returned nothing, fallback dynamically
        results_by_source: dict[RetrievalSource, list[MemorySearchResult]] = {}

        for engine in engines_to_run:
            try:
                engine_results = engine.retrieve(structured_query)
                if engine_results:
                    results_by_source[engine.source_type] = engine_results
            except Exception as exc:
                logger.warning(
                    "Engine %s failed during retrieve (gracefully proceeding): %s",
                    engine.name,
                    exc,
                )

        # Graceful fallback check: if SEMANTIC_PREFERRED was empty, run keyword fallback
        if active_strategy == RetrievalStrategy.SEMANTIC_PREFERRED and not results_by_source:
            logger.info("SEMANTIC_PREFERRED produced 0 results. Triggering keyword fallback.")
            kw_engine = self.get_engine("keyword_engine")
            if kw_engine and kw_engine.is_available():
                try:
                    fallback_res = kw_engine.retrieve(structured_query)
                    if fallback_res:
                        results_by_source[kw_engine.source_type] = fallback_res
                except Exception as exc:
                    logger.warning("Keyword fallback failed: %s", exc)

        if not results_by_source:
            return []

        # Fuse and deduplicate multi-engine results
        fused = deduplicate_results(results_by_source, engine_weights=self._engine_weights)

        # Enforce threshold and max limit
        return filter_by_threshold(
            fused,
            min_score=structured_query.min_score,
            limit=structured_query.limit,
        )


def create_default_retriever(
    repository: MemoryRepository | None = None,
    session_manager: SessionManager | None = None,
    profile_repository: ProfileRepository | None = None,
    rag_service: Any | None = None,
    kg_service: Any | None = None,
    *,
    semantic_enabled: bool = True,
) -> MemoryRetrievalService:
    """Factory creating a fully wired MemoryRetrievalService with all standard engines."""
    repo = repository or MemoryRepository()
    sess_mgr = session_manager or SessionManager()
    prof_repo = profile_repository or ProfileRepository(db_path=getattr(repo, "_db_path", None))

    service = MemoryRetrievalService()

    # Register all standard engines
    service.register_engine(KeywordRetrievalEngine(repository=repo))
    service.register_engine(MetadataFilterEngine(repository=repo))
    service.register_engine(
        SemanticRetrievalEngine(repository=repo, enabled=semantic_enabled)
    )
    service.register_engine(ConversationRetrievalEngine(session_manager=sess_mgr))
    service.register_engine(ProfileRetrievalEngine(profile_repository=prof_repo))

    if rag_service is not None:
        from backend.rag.retrieval_engine import RAGRetrievalEngine
        service.register_engine(RAGRetrievalEngine(rag_service=rag_service))

    if kg_service is not None:
        from backend.knowledge_graph.retrieval_engine import KnowledgeGraphRetrievalEngine
        service.register_engine(KnowledgeGraphRetrievalEngine(kg_service=kg_service))

    return service
