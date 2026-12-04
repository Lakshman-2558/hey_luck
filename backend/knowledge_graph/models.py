"""Data models for Hey Luck Knowledge Graph.

Defines schemas for entities, relationships, subgraphs, and search results
with support for aliases, dynamic attributes, confidence scoring, timestamps,
and source provenance.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_entity_name(name: str) -> str:
    """Normalize entity name for canonical indexing (lowercase, stripped, collapsed spaces)."""
    cleaned = re.sub(r"[^\w\s-]", "", name.strip().lower())
    return re.sub(r"\s+", " ", cleaned).strip()


class Entity(BaseModel):
    """Represents a node in the knowledge graph."""

    id: str = Field(default_factory=lambda: f"ent_{uuid.uuid4().hex[:12]}")
    name: str = Field(..., description="Display name of the entity")
    canonical_name: str = Field(default="", description="Normalized name for lookup and deduplication")
    entity_type: str = Field(default="concept", description="Category: person, organization, concept, tech, etc.")
    aliases: list[str] = Field(default_factory=list, description="Alternative names, acronyms, or nicknames")
    attributes: dict[str, Any] = Field(default_factory=dict, description="Arbitrary key-value properties")
    confidence: float = Field(default=1.0, ge=0.0, le=1.0, description="Extraction or verification confidence")
    source: str = Field(default="", description="Provenance identifier (e.g. memory:id, rag:doc_id, conversation)")
    created_at: str = Field(default_factory=_utcnow_iso)
    updated_at: str = Field(default_factory=_utcnow_iso)

    def model_post_init(self, __context: Any) -> None:
        if not self.canonical_name:
            self.canonical_name = normalize_entity_name(self.name)
        # Ensure name itself is present in aliases if not already
        if self.name and self.name not in self.aliases:
            self.aliases.append(self.name)

    def add_alias(self, alias: str) -> None:
        """Add an alias if not already tracked."""
        cleaned = alias.strip()
        if cleaned and cleaned not in self.aliases:
            self.aliases.append(cleaned)
            self.updated_at = _utcnow_iso()

    def merge_attributes(self, new_attrs: dict[str, Any]) -> None:
        """Merge additional attributes without deleting existing ones."""
        for k, v in new_attrs.items():
            if k not in self.attributes or self.attributes[k] is None:
                self.attributes[k] = v
        self.updated_at = _utcnow_iso()


class Relationship(BaseModel):
    """Represents a directed edge between two entities."""

    id: str = Field(default_factory=lambda: f"rel_{uuid.uuid4().hex[:12]}")
    source_id: str = Field(..., description="ID of the source Entity")
    target_id: str = Field(..., description="ID of the target Entity")
    relation_type: str = Field(..., description="Predicate: works_at, created_by, prefers, located_in, etc.")
    attributes: dict[str, Any] = Field(default_factory=dict, description="Dynamic edge properties")
    weight: float = Field(default=1.0, ge=0.0, le=1.0, description="Connection strength or confidence")
    source: str = Field(default="", description="Provenance reference")
    created_at: str = Field(default_factory=_utcnow_iso)
    updated_at: str = Field(default_factory=_utcnow_iso)

    def model_post_init(self, __context: Any) -> None:
        self.relation_type = self.relation_type.strip().lower().replace(" ", "_")


class Subgraph(BaseModel):
    """A subgraph containing a collection of entities (nodes) and relationships (edges)."""

    nodes: list[Entity] = Field(default_factory=list)
    edges: list[Relationship] = Field(default_factory=list)

    def get_node(self, entity_id: str) -> Entity | None:
        """Find a node by ID."""
        for node in self.nodes:
            if node.id == entity_id:
                return node
        return None

    def get_edges_for_node(self, entity_id: str) -> list[Relationship]:
        """Find all edges connected to a node."""
        return [e for e in self.edges if e.source_id == entity_id or e.target_id == entity_id]

    def add_node(self, entity: Entity) -> None:
        """Add node if not already present."""
        if not any(n.id == entity.id for n in self.nodes):
            self.nodes.append(entity)

    def add_edge(self, rel: Relationship) -> None:
        """Add edge if not already present."""
        if not any(e.id == rel.id for e in self.edges):
            self.edges.append(rel)

    def is_empty(self) -> bool:
        return len(self.nodes) == 0 and len(self.edges) == 0


class GraphSearchResult(BaseModel):
    """Result of querying the knowledge graph."""

    entity: Entity
    score: float = Field(default=1.0, ge=0.0)
    subgraph: Subgraph = Field(default_factory=Subgraph)
    match_type: str = Field(default="exact", description="exact, alias, fuzzy, semantic")
