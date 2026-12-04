"""Abstract interface for Knowledge Graph Storage.

Enables replaceable backends (SQLite, In-Memory, Neo4j, etc.) without altering
higher-level extraction, resolution, or context-building layers.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Sequence

from backend.knowledge_graph.models import Entity, Relationship, Subgraph


class GraphStorage(ABC):
    """Abstract contract for knowledge graph persistence."""

    @abstractmethod
    def add_entity(self, entity: Entity) -> Entity:
        """Store a new entity or update if already present."""
        ...

    @abstractmethod
    def get_entity(self, entity_id: str) -> Entity | None:
        """Retrieve entity by its unique ID."""
        ...

    @abstractmethod
    def get_entity_by_name(self, name: str, entity_type: str | None = None) -> Entity | None:
        """Find entity by exact or canonical name (optionally filtered by type)."""
        ...

    @abstractmethod
    def update_entity(self, entity: Entity) -> Entity:
        """Update an existing entity."""
        ...

    @abstractmethod
    def delete_entity(self, entity_id: str) -> bool:
        """Delete an entity and cascade-delete its connected relationships."""
        ...

    @abstractmethod
    def list_entities(
        self,
        entity_type: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Entity]:
        """List entities with optional type filter and pagination."""
        ...

    @abstractmethod
    def search_entities(self, query: str, limit: int = 20) -> list[Entity]:
        """Search entities by name, canonical name, or aliases."""
        ...

    @abstractmethod
    def add_relationship(self, relationship: Relationship) -> Relationship:
        """Store a directed relationship between two existing entities."""
        ...

    @abstractmethod
    def get_relationship(self, rel_id: str) -> Relationship | None:
        """Retrieve relationship by ID."""
        ...

    @abstractmethod
    def find_relationships(
        self,
        source_id: str | None = None,
        target_id: str | None = None,
        relation_type: str | None = None,
    ) -> list[Relationship]:
        """Query relationships matching specific endpoints or predicate."""
        ...

    @abstractmethod
    def update_relationship(self, relationship: Relationship) -> Relationship:
        """Update an existing relationship."""
        ...

    @abstractmethod
    def delete_relationship(self, rel_id: str) -> bool:
        """Delete a relationship by ID."""
        ...

    @abstractmethod
    def get_neighbors(
        self,
        entity_id: str,
        direction: str = "both",
    ) -> list[tuple[Relationship, Entity]]:
        """Fetch adjacent edges and target entities.

        direction can be: 'out' (outgoing), 'in' (incoming), or 'both'.
        """
        ...

    @abstractmethod
    def get_subgraph_by_ids(
        self,
        entity_ids: Sequence[str],
        include_internal_edges: bool = True,
    ) -> Subgraph:
        """Construct a Subgraph from a collection of entity IDs."""
        ...

    @abstractmethod
    def clear(self) -> None:
        """Purge all entities and relationships."""
        ...
