"""Unified Memory Retrieval types, schemas, and engine abstractions.

Provides common data structures and the base contract for all retrieval engines:
keyword, metadata, semantic, conversation, and profile.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from enum import Enum
from typing import Any, Sequence

from pydantic import BaseModel, Field

from backend.memory.models.schemas import MemoryCategory


class RetrievalSource(str, Enum):
    """Identifies the retrieval engine or subsystem that sourced a memory result."""

    KEYWORD = "keyword"
    METADATA = "metadata"
    SEMANTIC = "semantic"
    CONVERSATION = "conversation"
    PROFILE = "profile"
    RAG = "rag"
    GRAPH = "graph"


class RetrievalStrategy(str, Enum):
    """Strategy dictating which engines to query and how to blend results."""

    HYBRID = "hybrid"
    KEYWORD_ONLY = "keyword_only"
    METADATA_ONLY = "metadata_only"
    SEMANTIC_PREFERRED = "semantic_preferred"
    CONVERSATION_ONLY = "conversation_only"


class RetrievalQuery(BaseModel):
    """Structured search query for the unified retrieval system."""

    query: str = Field(default="", description="Natural language search query or keywords")
    categories: list[MemoryCategory] | None = Field(
        default=None, description="Optional category filters"
    )
    metadata_filters: dict[str, Any] | None = Field(
        default=None, description="Attribute/key filters (e.g. key, status, pinned)"
    )
    min_score: float = Field(
        default=0.05, ge=0.0, le=1.0, description="Minimum normalized relevance score threshold"
    )
    limit: int = Field(default=20, ge=1, le=200, description="Max results to return")
    session_id: str | None = Field(
        default=None, description="Optional conversation session ID for turn retrieval"
    )
    include_conversation: bool = Field(
        default=False, description="Whether to include relevant conversation history turns"
    )
    include_profile: bool = Field(
        default=False, description="Whether to include matching user profile facts"
    )
    include_rag: bool = Field(
        default=False, description="Whether to include matching RAG document chunks"
    )
    include_graph: bool = Field(
        default=False, description="Whether to include matching knowledge graph entities"
    )


class MemorySearchResult(BaseModel):
    """Standardized result envelope returned by all retrieval engines."""

    item: Any = Field(..., description="The retrieved payload (MemoryItem, ConversationTurn, etc.)")
    score: float = Field(default=0.0, ge=0.0, description="Composite or normalized relevance score")
    source: RetrievalSource = Field(..., description="Primary retrieval engine source")
    contributing_sources: list[RetrievalSource] = Field(
        default_factory=list, description="All engines that found or corroborated this item"
    )
    engine_score: float = Field(default=0.0, description="Raw score from the primary engine")
    text: str = Field(default="", description="Searchable textual representation of the item")
    metadata: dict[str, Any] = Field(
        default_factory=dict, description="Diagnostic and ranking metadata"
    )

    model_config = {"arbitrary_types_allowed": True}


class BaseRetrievalEngine(ABC):
    """Abstract interface for all retrieval engines in Hey Luck."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique identifier for this retrieval engine."""
        ...

    @property
    @abstractmethod
    def source_type(self) -> RetrievalSource:
        """The default RetrievalSource category for this engine."""
        ...

    @abstractmethod
    def is_available(self) -> bool:
        """Check if this engine is operational and ready to serve queries."""
        ...

    @abstractmethod
    def retrieve(self, query: RetrievalQuery) -> list[MemorySearchResult]:
        """Execute retrieval and return scored, structured search results."""
        ...
