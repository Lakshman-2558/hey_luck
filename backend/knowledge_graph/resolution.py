"""Entity resolution and deduplication for Hey Luck Knowledge Graph.

Handles:
- Canonical name normalization
- Alias dictionary lookup
- Similarity matching (token overlap / Jaccard)
- Merging duplicate entities (combining attributes, alias union, updating confidence)
- Remapping relationships when merging duplicate nodes
"""

from __future__ import annotations

import re
from typing import Sequence

from backend.core.logging import get_logger
from backend.knowledge_graph.models import (
    Entity,
    Relationship,
    normalize_entity_name,
)
from backend.knowledge_graph.storage.base import GraphStorage

logger = get_logger(__name__)


def token_jaccard_similarity(str1: str, str2: str) -> float:
    """Compute token-level Jaccard similarity between two strings."""
    tokens1 = set(re.findall(r"\w+", str1.lower()))
    tokens2 = set(re.findall(r"\w+", str2.lower()))
    if not tokens1 or not tokens2:
        return 0.0
    intersection = len(tokens1.intersection(tokens2))
    union = len(tokens1.union(tokens2))
    return float(intersection) / float(union) if union > 0 else 0.0


class EntityResolver:
    """Resolves and merges entity mentions against an existing GraphStorage repository."""

    def __init__(
        self,
        storage: GraphStorage,
        *,
        similarity_threshold: float = 0.85,
    ) -> None:
        self._storage = storage
        self._similarity_threshold = similarity_threshold

    def resolve_or_create(self, candidate: Entity) -> Entity:
        """Resolve candidate entity to an existing entity in storage or insert it."""
        norm_name = candidate.canonical_name or normalize_entity_name(candidate.name)

        # 1. Exact canonical name match
        existing = self._storage.get_entity_by_name(candidate.name, entity_type=candidate.entity_type)
        if not existing:
            existing = self._storage.get_entity_by_name(candidate.canonical_name)

        # 2. Check candidate aliases against existing entities
        if not existing:
            for alias in candidate.aliases:
                match = self._storage.get_entity_by_name(alias)
                if match:
                    existing = match
                    break

        # 3. Check similarity against entities of the same type
        if not existing:
            candidates_in_type = self._storage.list_entities(entity_type=candidate.entity_type, limit=100)
            best_match: Entity | None = None
            best_sim = 0.0
            for ent in candidates_in_type:
                sim = token_jaccard_similarity(candidate.canonical_name, ent.canonical_name)
                if sim > best_sim and sim >= self._similarity_threshold:
                    best_sim = sim
                    best_match = ent

            if best_match:
                existing = best_match

        # If found existing entity, merge candidate into existing
        if existing:
            merged = self.merge_entities(primary=existing, secondary=candidate)
            return merged

        # Otherwise, insert as new entity
        return self._storage.add_entity(candidate)

    def merge_entities(self, primary: Entity, secondary: Entity) -> Entity:
        """Merge secondary entity into primary entity, updating storage and remapping relationships."""
        # 1. Merge aliases
        for alias in secondary.aliases:
            primary.add_alias(alias)
        primary.add_alias(secondary.name)

        # 2. Merge attributes
        primary.merge_attributes(secondary.attributes)

        # 3. Update confidence to the higher confidence
        primary.confidence = max(primary.confidence, secondary.confidence)

        # 4. Save primary entity update
        self._storage.update_entity(primary)

        # 5. If secondary already existed in storage under a different ID, remap relationships
        if secondary.id and secondary.id != primary.id:
            existing_secondary = self._storage.get_entity(secondary.id)
            if existing_secondary:
                self.remap_entity_relationships(from_id=secondary.id, to_id=primary.id)
                self._storage.delete_entity(secondary.id)

        return primary

    def remap_entity_relationships(self, from_id: str, to_id: str) -> None:
        """Remap all relationships connected to from_id so they point to to_id instead."""
        # Remap outgoing relationships
        outgoing = self._storage.find_relationships(source_id=from_id)
        for rel in outgoing:
            # Prevent self-loops if target is to_id
            if rel.target_id == to_id:
                self._storage.delete_relationship(rel.id)
                continue
            rel.source_id = to_id
            self._storage.update_relationship(rel)

        # Remap incoming relationships
        incoming = self._storage.find_relationships(target_id=from_id)
        for rel in incoming:
            # Prevent self-loops if source is to_id
            if rel.source_id == to_id:
                self._storage.delete_relationship(rel.id)
                continue
            rel.target_id = to_id
            self._storage.update_relationship(rel)
