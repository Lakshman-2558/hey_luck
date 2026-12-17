"""Entity and relationship extraction pipeline.

Supports:
1. Deterministic / rule-based extraction (regex patterns, capitalization heuristics, typed keywords)
2. Optional AIProvider structured extraction
3. Resilient fallback: if AI fails, times out, or is offline, falls back to deterministic extraction.
No vendor-specific AI dependencies.
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, Field

from backend.ai import ModelProfileName, build_routing_kwargs
from backend.ai.base import AIProvider
from backend.core.logging import get_logger
from backend.knowledge_graph.models import Entity, Relationship, Subgraph

logger = get_logger(__name__)


class ExtractedEntity(BaseModel):
    """Schema for structured entity output."""

    name: str = Field(..., description="Name of the entity")
    entity_type: str = Field(default="concept", description="Type: person, organization, technology, location, project, preference, concept")
    attributes: dict[str, Any] = Field(default_factory=dict, description="Key-value attributes")
    aliases: list[str] = Field(default_factory=list, description="Known aliases or acronyms")


class ExtractedRelationship(BaseModel):
    """Schema for structured relationship output."""

    source_name: str = Field(..., description="Name of the source entity")
    target_name: str = Field(..., description="Name of the target entity")
    relation_type: str = Field(..., description="Relation predicate: works_at, lives_in, creates, uses, prefers, relates_to")
    attributes: dict[str, Any] = Field(default_factory=dict)
    weight: float = Field(default=1.0, ge=0.0, le=1.0)


class ExtractedGraphPayload(BaseModel):
    """Envelope for structured LLM graph extraction."""

    entities: list[ExtractedEntity] = Field(default_factory=list)
    relationships: list[ExtractedRelationship] = Field(default_factory=list)


# Deterministic pattern definitions for relationship extraction
RELATION_PATTERNS = [
    # works at / employee of
    (r"\b([A-Z][a-zA-Z0-9_\s]+?)\s+(?:works at|works for|is working at|joined|is employed by)\s+([A-Z][a-zA-Z0-9_\s]+?)(?:\.|\,|$|\sand\b)", "works_at", "person", "organization"),
    # lives in / located in
    (r"\b([A-Z][a-zA-Z0-9_\s]+?)\s+(?:lives in|is living in|moved to|resides in)\s+([A-Z][a-zA-Z0-9_\s]+?)(?:\.|\,|$|\sand\b)", "located_in", "person", "location"),
    (r"\b([A-Z][a-zA-Z0-9_\s]+?)\s+(?:is located in|based in|headquartered in)\s+([A-Z][a-zA-Z0-9_\s]+?)(?:\.|\,|$|\sand\b)", "located_in", "organization", "location"),
    # creates / developed / built
    (r"\b([A-Z][a-zA-Z0-9_\s]+?)\s+(?:created|built|developed|invented|founded|designed)\s+([A-Z][a-zA-Z0-9_\s]+?)(?:\.|\,|$|\sand\b)", "created", "person", "project"),
    # prefers / likes / favorites
    (r"\b([A-Z][a-zA-Z0-9_\s]+?)\s+(?:prefers|likes|loves|enjoys)\s+([a-zA-Z0-9_\s]+?)(?:\.|\,|$|\sand\b)", "prefers", "person", "preference"),
    # uses / works with
    (r"\b([A-Z][a-zA-Z0-9_\s]+?)\s+(?:uses|codes in|develops with|works on)\s+([A-Z][a-zA-Z0-9_\s]+?)(?:\.|\,|$|\sand\b)", "uses", "person", "technology"),
    # friend of / knows
    (r"\b([A-Z][a-zA-Z0-9_\s]+?)\s+(?:is friends with|knows|met)\s+([A-Z][a-zA-Z0-9_\s]+?)(?:\.|\,|$|\sand\b)", "knows", "person", "person"),
    # relates to / is part of
    (r"\b([A-Z][a-zA-Z0-9_\s]+?)\s+(?:is part of|belongs to|relates to)\s+([A-Z][a-zA-Z0-9_\s]+?)(?:\.|\,|$|\sand\b)", "part_of", "concept", "concept"),
]


class EntityRelationshipExtractor:
    """Extracts entities and relationships from text, memory items, or documents."""

    def __init__(self, provider: AIProvider | None = None) -> None:
        self._provider = provider

    def extract(self, text: str, *, source_ref: str = "") -> Subgraph:
        """Extract graph entities and relationships. Attempts AI first if configured, else rule fallback."""
        cleaned = text.strip()
        if not cleaned:
            return Subgraph()

        if self._provider is not None and self._provider.is_available():
            try:
                subgraph = self._extract_with_ai(cleaned, source_ref=source_ref)
                if not subgraph.is_empty():
                    return subgraph
            except Exception as exc:
                logger.warning("AI extraction failed, falling back gracefully to deterministic: %s", exc)

        # Deterministic / rule-based fallback
        return self._extract_deterministic(cleaned, source_ref=source_ref)

    def _extract_with_ai(self, text: str, *, source_ref: str = "") -> Subgraph:
        """Use provider.generate_structured for structured extraction."""
        prompt = (
            "Extract all entities (with entity types and attributes) and directed relationships "
            "between them from the following text.\n\n"
            f"Text:\n\"\"\"{text}\"\"\"\n"
        )

        raw_result = self._provider.generate_structured(
            prompt,
            response_schema=ExtractedGraphPayload,
            **build_routing_kwargs(
                self._provider,
                profile=ModelProfileName.FAST_CHAT,
                task_category="kg_extraction",
            ),
        )
        
        # Handle string or parsed response
        if isinstance(raw_result, ExtractedGraphPayload):
            payload = raw_result
        elif isinstance(raw_result, str):
            payload = ExtractedGraphPayload.model_validate_json(raw_result)
        else:
            payload = ExtractedGraphPayload.model_validate(raw_result)

        entity_map: dict[str, Entity] = {}
        for ent_data in payload.entities:
            name_clean = ent_data.name.strip()
            if not name_clean:
                continue
            entity = Entity(
                name=name_clean,
                entity_type=ent_data.entity_type.lower(),
                attributes=ent_data.attributes,
                aliases=ent_data.aliases,
                confidence=0.9,
                source=source_ref,
            )
            entity_map[name_clean.lower()] = entity

        relationships: list[Relationship] = []
        for rel_data in payload.relationships:
            src_name = rel_data.source_name.strip()
            tgt_name = rel_data.target_name.strip()
            if not src_name or not tgt_name:
                continue

            # Ensure entities exist in entity_map
            if src_name.lower() not in entity_map:
                src_ent = Entity(name=src_name, entity_type="concept", confidence=0.8, source=source_ref)
                entity_map[src_name.lower()] = src_ent
            if tgt_name.lower() not in entity_map:
                tgt_ent = Entity(name=tgt_name, entity_type="concept", confidence=0.8, source=source_ref)
                entity_map[tgt_name.lower()] = tgt_ent

            rel = Relationship(
                source_id=entity_map[src_name.lower()].id,
                target_id=entity_map[tgt_name.lower()].id,
                relation_type=rel_data.relation_type,
                attributes=rel_data.attributes,
                weight=rel_data.weight,
                source=source_ref,
            )
            relationships.append(rel)

        return Subgraph(nodes=list(entity_map.values()), edges=relationships)

    def _extract_deterministic(self, text: str, *, source_ref: str = "") -> Subgraph:
        """Deterministic regex and pattern matching extractor."""
        entity_map: dict[str, Entity] = {}
        relationships: list[Relationship] = []

        # 1. Evaluate known relation patterns
        for pattern, rel_type, src_type, tgt_type in RELATION_PATTERNS:
            matches = re.finditer(pattern, text, re.IGNORECASE)
            for m in matches:
                src_val = m.group(1).strip()
                tgt_val = m.group(2).strip()
                if not src_val or not tgt_val or src_val.lower() == tgt_val.lower():
                    continue

                if src_val.lower() not in entity_map:
                    entity_map[src_val.lower()] = Entity(
                        name=src_val,
                        entity_type=src_type,
                        confidence=0.85,
                        source=source_ref,
                    )
                if tgt_val.lower() not in entity_map:
                    entity_map[tgt_val.lower()] = Entity(
                        name=tgt_val,
                        entity_type=tgt_type,
                        confidence=0.85,
                        source=source_ref,
                    )

                src_id = entity_map[src_val.lower()].id
                tgt_id = entity_map[tgt_val.lower()].id

                rel = Relationship(
                    source_id=src_id,
                    target_id=tgt_id,
                    relation_type=rel_type,
                    confidence=0.85,
                    source=source_ref,
                )
                relationships.append(rel)

        # 2. Extract capitalized noun phrases as standalone entities if none found
        if not entity_map:
            proper_nouns = set(re.findall(r"\b[A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,})*\b", text))
            for name in proper_nouns:
                if len(name) > 2 and name.lower() not in ("the", "this", "that", "there", "they", "what"):
                    entity_map[name.lower()] = Entity(
                        name=name,
                        entity_type="concept",
                        confidence=0.7,
                        source=source_ref,
                    )

        return Subgraph(nodes=list(entity_map.values()), edges=relationships)
