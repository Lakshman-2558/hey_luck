"""Knowledge Graph Service.

High-level coordinator for entity/relationship extraction, resolution, storage,
traversal, and context formatting for Agent and Chat.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Sequence

from backend.ai.base import AIProvider
from backend.core.logging import get_logger
from backend.knowledge_graph.context import GraphContextBuilder
from backend.knowledge_graph.extractor import EntityRelationshipExtractor
from backend.knowledge_graph.models import Entity, Relationship, Subgraph
from backend.knowledge_graph.resolution import EntityResolver
from backend.knowledge_graph.storage.base import GraphStorage
from backend.knowledge_graph.storage.sqlite_storage import SQLiteGraphStorage
from backend.knowledge_graph.traversal import GraphTraverser

logger = get_logger(__name__)


class KnowledgeGraphService:
    """Unified service interface for Knowledge Graph management in Hey Luck."""

    def __init__(
        self,
        storage: GraphStorage | None = None,
        *,
        provider: AIProvider | None = None,
        db_path: Path | None = None,
        extractor: EntityRelationshipExtractor | None = None,
        resolver: EntityResolver | None = None,
        traverser: GraphTraverser | None = None,
        context_builder: GraphContextBuilder | None = None,
    ) -> None:
        self._storage = storage or SQLiteGraphStorage(db_path=db_path)
        self._extractor = extractor or EntityRelationshipExtractor(provider=provider)
        self._resolver = resolver or EntityResolver(storage=self._storage)
        self._traverser = traverser or GraphTraverser(storage=self._storage)
        self._context_builder = context_builder or GraphContextBuilder()

    @property
    def storage(self) -> GraphStorage:
        return self._storage

    @property
    def extractor(self) -> EntityRelationshipExtractor:
        return self._extractor

    @property
    def resolver(self) -> EntityResolver:
        return self._resolver

    @property
    def traverser(self) -> GraphTraverser:
        return self._traverser

    def ingest_text(self, text: str, *, source: str = "text") -> Subgraph:
        """Extract entities and relationships from raw text, resolve duplicates, and persist."""
        extracted = self._extractor.extract(text, source_ref=source)
        if extracted.is_empty():
            return Subgraph()

        # Map extracted temporary entity IDs to resolved permanent entities
        id_remap: dict[str, Entity] = {}
        resolved_nodes: list[Entity] = []

        for node in extracted.nodes:
            resolved = self._resolver.resolve_or_create(node)
            id_remap[node.id] = resolved
            if resolved not in resolved_nodes:
                resolved_nodes.append(resolved)

        persisted_edges: list[Relationship] = []
        for edge in extracted.edges:
            src_ent = id_remap.get(edge.source_id)
            tgt_ent = id_remap.get(edge.target_id)
            if not src_ent or not tgt_ent or src_ent.id == tgt_ent.id:
                continue

            # Update relationship endpoints to resolved entity IDs
            edge.source_id = src_ent.id
            edge.target_id = tgt_ent.id
            saved_edge = self._storage.add_relationship(edge)
            persisted_edges.append(saved_edge)

        return Subgraph(nodes=resolved_nodes, edges=persisted_edges)

    def ingest_memory_item(self, memory: Any) -> Subgraph:
        """Ingest a long-term MemoryItem into the graph."""
        content_val = memory.content
        if hasattr(content_val, "model_dump_json"):
            text = content_val.model_dump_json()
        elif hasattr(content_val, "model_dump"):
            text = json.dumps(content_val.model_dump(), default=str)
        else:
            text = str(content_val)

        source_ref = f"memory:{getattr(memory, 'id', None) or getattr(memory, 'key', 'item')}"
        subgraph = self.ingest_text(text, source=source_ref)

        # Attach key/category as attributes if an entity matches key
        key_val = getattr(memory, "key", None)
        if key_val and not subgraph.is_empty():
            matching_ent = self._storage.get_entity_by_name(key_val)
            if matching_ent:
                cat_val = getattr(getattr(memory, "category", None), "value", str(getattr(memory, "category", "")))
                matching_ent.merge_attributes({"memory_category": cat_val, "memory_key": key_val})
                self._storage.update_entity(matching_ent)

        return subgraph

    def ingest_conversation_turn(self, turn: Any) -> Subgraph:
        """Ingest a ConversationTurn or dict into the graph."""
        role = getattr(turn, "role", "user") if not isinstance(turn, dict) else turn.get("role", "user")
        content = getattr(turn, "content", "") if not isinstance(turn, dict) else turn.get("content", "")
        sid = getattr(turn, "session_id", "turn") if not isinstance(turn, dict) else turn.get("session_id", "turn")

        source_ref = f"conversation:{sid}:{role}"
        return self.ingest_text(content, source=source_ref)

    def ingest_document_chunk(self, chunk: Any) -> Subgraph:
        """Ingest a RAG DocumentChunk into the graph."""
        text = getattr(chunk, "text", "") if not isinstance(chunk, dict) else chunk.get("text", "")
        doc_id = getattr(chunk, "document_id", "doc") if not isinstance(chunk, dict) else chunk.get("document_id", "doc")
        c_idx = getattr(chunk, "chunk_index", 0) if not isinstance(chunk, dict) else chunk.get("chunk_index", 0)

        source_ref = f"rag:{doc_id}:{c_idx}"
        return self.ingest_text(text, source=source_ref)

    def add_entity(
        self,
        name: str,
        entity_type: str = "concept",
        *,
        attributes: dict[str, Any] | None = None,
        aliases: list[str] | None = None,
        confidence: float = 1.0,
        source: str = "",
    ) -> Entity:
        """Explicitly add or merge an entity."""
        ent = Entity(
            name=name,
            entity_type=entity_type,
            attributes=attributes or {},
            aliases=aliases or [],
            confidence=confidence,
            source=source,
        )
        return self._resolver.resolve_or_create(ent)

    def get_entity(self, entity_id: str) -> Entity | None:
        return self._storage.get_entity(entity_id)

    def update_entity(self, entity: Entity) -> Entity:
        return self._storage.update_entity(entity)

    def delete_entity(self, entity_id: str) -> bool:
        return self._storage.delete_entity(entity_id)

    def search_entities(self, query: str, limit: int = 20) -> list[Entity]:
        return self._storage.search_entities(query, limit=limit)

    def list_entities(self, entity_type: str | None = None, limit: int = 100) -> list[Entity]:
        return self._storage.list_entities(entity_type=entity_type, limit=limit)

    def add_relationship(
        self,
        source_id: str,
        target_id: str,
        relation_type: str,
        *,
        attributes: dict[str, Any] | None = None,
        weight: float = 1.0,
        source: str = "",
    ) -> Relationship:
        """Explicitly add a relationship between two entities."""
        rel = Relationship(
            source_id=source_id,
            target_id=target_id,
            relation_type=relation_type,
            attributes=attributes or {},
            weight=weight,
            source=source,
        )
        return self._storage.add_relationship(rel)

    def get_relationship(self, rel_id: str) -> Relationship | None:
        return self._storage.get_relationship(rel_id)

    def find_relationships(
        self,
        source_id: str | None = None,
        target_id: str | None = None,
        relation_type: str | None = None,
    ) -> list[Relationship]:
        return self._storage.find_relationships(source_id=source_id, target_id=target_id, relation_type=relation_type)

    def delete_relationship(self, rel_id: str) -> bool:
        return self._storage.delete_relationship(rel_id)

    def query_subgraph(
        self,
        query: str,
        *,
        max_depth: int = 2,
        max_nodes: int = 25,
    ) -> Subgraph:
        """Extract a relevant subgraph for a given query text or entity keywords."""
        return self._traverser.get_relevant_subgraph_for_query(
            query,
            top_seeds=3,
            max_depth=max_depth,
            max_nodes=max_nodes,
        )

    def build_context(
        self,
        query: str,
        *,
        max_depth: int = 2,
        custom_budget: int | None = None,
    ) -> str:
        """Extract relevant subgraph and format into structured prompt context."""
        subgraph = self.query_subgraph(query, max_depth=max_depth)
        return self._context_builder.build_context(subgraph, custom_budget=custom_budget)
