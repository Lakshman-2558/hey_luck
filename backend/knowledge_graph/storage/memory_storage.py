"""In-memory implementation of GraphStorage for fast unit testing and ephemeral operations."""

from __future__ import annotations

from typing import Sequence

from backend.knowledge_graph.models import (
    Entity,
    Relationship,
    Subgraph,
    normalize_entity_name,
)
from backend.knowledge_graph.storage.base import GraphStorage


class InMemoryGraphStorage(GraphStorage):
    """Zero-persistence, thread-safe in-memory graph repository."""

    def __init__(self) -> None:
        self._entities: dict[str, Entity] = {}
        self._relationships: dict[str, Relationship] = {}
        # Secondary index: canonical_name -> entity_id
        self._name_index: dict[str, str] = {}
        # Secondary index: alias -> set[entity_id]
        self._alias_index: dict[str, set[str]] = {}

    def _index_entity(self, entity: Entity) -> None:
        self._name_index[entity.canonical_name] = entity.id
        for alias in entity.aliases:
            norm_alias = normalize_entity_name(alias)
            if norm_alias not in self._alias_index:
                self._alias_index[norm_alias] = set()
            self._alias_index[norm_alias].add(entity.id)

    def _unindex_entity(self, entity: Entity) -> None:
        self._name_index.pop(entity.canonical_name, None)
        for alias in entity.aliases:
            norm_alias = normalize_entity_name(alias)
            if norm_alias in self._alias_index:
                self._alias_index[norm_alias].discard(entity.id)
                if not self._alias_index[norm_alias]:
                    del self._alias_index[norm_alias]

    def add_entity(self, entity: Entity) -> Entity:
        if entity.id in self._entities:
            self._unindex_entity(self._entities[entity.id])
        self._entities[entity.id] = entity
        self._index_entity(entity)
        return entity

    def get_entity(self, entity_id: str) -> Entity | None:
        return self._entities.get(entity_id)

    def get_entity_by_name(self, name: str, entity_type: str | None = None) -> Entity | None:
        norm = normalize_entity_name(name)
        # 1. Exact canonical name match
        ent_id = self._name_index.get(norm)
        if ent_id and ent_id in self._entities:
            candidate = self._entities[ent_id]
            if not entity_type or candidate.entity_type == entity_type:
                return candidate

        # 2. Alias match
        matching_ids = self._alias_index.get(norm, set())
        for eid in matching_ids:
            cand = self._entities.get(eid)
            if cand and (not entity_type or cand.entity_type == entity_type):
                return cand

        # 3. Fallback scan across display names and aliases
        for ent in self._entities.values():
            if entity_type and ent.entity_type != entity_type:
                continue
            if ent.name.lower() == name.lower():
                return ent
            if any(a.lower() == name.lower() for a in ent.aliases):
                return ent

        return None

    def update_entity(self, entity: Entity) -> Entity:
        return self.add_entity(entity)

    def delete_entity(self, entity_id: str) -> bool:
        entity = self._entities.pop(entity_id, None)
        if not entity:
            return False
        self._unindex_entity(entity)

        # Cascade delete connected relationships
        connected_rel_ids = [
            r_id
            for r_id, r in self._relationships.items()
            if r.source_id == entity_id or r.target_id == entity_id
        ]
        for r_id in connected_rel_ids:
            self._relationships.pop(r_id, None)

        return True

    def list_entities(
        self,
        entity_type: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Entity]:
        items = list(self._entities.values())
        if entity_type:
            items = [e for e in items if e.entity_type == entity_type]
        return items[offset : offset + limit]

    def search_entities(self, query: str, limit: int = 20) -> list[Entity]:
        norm = normalize_entity_name(query)
        if not norm:
            return []

        stopwords = {
            "what", "where", "who", "when", "why", "how", "is", "are", "was",
            "were", "the", "a", "an", "in", "on", "at", "to", "for", "of",
            "and", "or", "do", "does", "did", "my", "me", "i", "you", "tell"
        }
        words = {w for w in norm.split() if len(w) > 1 and w not in stopwords}

        exact_matches: list[Entity] = []
        partial_matches: list[Entity] = []

        for ent in self._entities.values():
            ent_norm = ent.canonical_name
            # Exact match on canonical or alias
            if ent_norm == norm or any(normalize_entity_name(a) == norm for a in ent.aliases):
                exact_matches.append(ent)
            # Entity name inside query
            elif ent_norm in norm or any(normalize_entity_name(a) in norm for a in ent.aliases):
                partial_matches.append(ent)
            # Query inside entity name
            elif norm in ent_norm or any(norm in normalize_entity_name(a) for a in ent.aliases):
                partial_matches.append(ent)
            # Word token match
            elif words and (ent_norm in words or any(normalize_entity_name(a) in words for a in ent.aliases)):
                partial_matches.append(ent)

        results = exact_matches + [p for p in partial_matches if p not in exact_matches]
        return results[:limit]

    def add_relationship(self, relationship: Relationship) -> Relationship:
        self._relationships[relationship.id] = relationship
        return relationship

    def get_relationship(self, rel_id: str) -> Relationship | None:
        return self._relationships.get(rel_id)

    def find_relationships(
        self,
        source_id: str | None = None,
        target_id: str | None = None,
        relation_type: str | None = None,
    ) -> list[Relationship]:
        res: list[Relationship] = []
        for r in self._relationships.values():
            if source_id and r.source_id != source_id:
                continue
            if target_id and r.target_id != target_id:
                continue
            if relation_type and r.relation_type != relation_type.strip().lower().replace(" ", "_"):
                continue
            res.append(r)
        return res

    def update_relationship(self, relationship: Relationship) -> Relationship:
        self._relationships[relationship.id] = relationship
        return relationship

    def delete_relationship(self, rel_id: str) -> bool:
        return self._relationships.pop(rel_id, None) is not None

    def get_neighbors(
        self,
        entity_id: str,
        direction: str = "both",
    ) -> list[tuple[Relationship, Entity]]:
        neighbors: list[tuple[Relationship, Entity]] = []

        for r in self._relationships.values():
            if direction in ("out", "both") and r.source_id == entity_id:
                target = self._entities.get(r.target_id)
                if target:
                    neighbors.append((r, target))
            if direction in ("in", "both") and r.target_id == entity_id:
                source = self._entities.get(r.source_id)
                if source:
                    neighbors.append((r, source))

        return neighbors

    def get_subgraph_by_ids(
        self,
        entity_ids: Sequence[str],
        include_internal_edges: bool = True,
    ) -> Subgraph:
        id_set = set(entity_ids)
        nodes = [self._entities[eid] for eid in id_set if eid in self._entities]
        edges: list[Relationship] = []

        if include_internal_edges and nodes:
            for r in self._relationships.values():
                if r.source_id in id_set and r.target_id in id_set:
                    edges.append(r)

        return Subgraph(nodes=nodes, edges=edges)

    def clear(self) -> None:
        self._entities.clear()
        self._relationships.clear()
        self._name_index.clear()
        self._alias_index.clear()
