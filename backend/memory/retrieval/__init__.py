"""Unified Memory Retrieval package for Hey Luck.

Exports public interfaces, models, and service classes for multi-engine retrieval:
- MemoryRetrievalService
- RetrievalQuery
- RetrievalStrategy
- RetrievalSource
- MemorySearchResult
- BaseRetrievalEngine
- create_default_retriever
"""

from backend.memory.retrieval.conversation_engine import ConversationRetrievalEngine
from backend.memory.retrieval.fusion import (
    DEFAULT_ENGINE_WEIGHTS,
    deduplicate_results,
    filter_by_threshold,
)
from backend.memory.retrieval.keyword_engine import KeywordRetrievalEngine
from backend.memory.retrieval.metadata_engine import MetadataFilterEngine
from backend.memory.retrieval.profile_engine import ProfileRetrievalEngine
from backend.memory.retrieval.retriever import (
    MemoryRetrievalService,
    create_default_retriever,
)
from backend.memory.retrieval.semantic_engine import (
    BaseVectorIndex,
    InMemoryCosineVectorIndex,
    SemanticRetrievalEngine,
)
from backend.memory.retrieval.types import (
    BaseRetrievalEngine,
    MemorySearchResult,
    RetrievalQuery,
    RetrievalSource,
    RetrievalStrategy,
)

__all__ = [
    "BaseRetrievalEngine",
    "BaseVectorIndex",
    "ConversationRetrievalEngine",
    "DEFAULT_ENGINE_WEIGHTS",
    "InMemoryCosineVectorIndex",
    "KeywordRetrievalEngine",
    "MemoryRetrievalService",
    "MemorySearchResult",
    "MetadataFilterEngine",
    "ProfileRetrievalEngine",
    "RetrievalQuery",
    "RetrievalSource",
    "RetrievalStrategy",
    "SemanticRetrievalEngine",
    "create_default_retriever",
    "deduplicate_results",
    "filter_by_threshold",
]
