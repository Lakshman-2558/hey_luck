"""Knowledge Graph subsystem for Hey Luck.

Provides entity-relationship extraction, replaceable storage, duplicate entity
resolution, k-hop graph traversal, context formatting, and unified memory retrieval
integration.
"""

from backend.knowledge_graph.context import GraphContextBuilder
from backend.knowledge_graph.extractor import EntityRelationshipExtractor
from backend.knowledge_graph.models import (
    Entity,
    GraphSearchResult,
    Relationship,
    Subgraph,
    normalize_entity_name,
)
from backend.knowledge_graph.resolution import EntityResolver
from backend.knowledge_graph.retrieval_engine import KnowledgeGraphRetrievalEngine
from backend.knowledge_graph.service import KnowledgeGraphService
from backend.knowledge_graph.storage import (
    GraphStorage,
    InMemoryGraphStorage,
    SQLiteGraphStorage,
)
from backend.knowledge_graph.traversal import GraphTraverser

__all__ = [
    "Entity",
    "Relationship",
    "Subgraph",
    "GraphSearchResult",
    "normalize_entity_name",
    "GraphStorage",
    "InMemoryGraphStorage",
    "SQLiteGraphStorage",
    "EntityResolver",
    "EntityRelationshipExtractor",
    "GraphTraverser",
    "GraphContextBuilder",
    "KnowledgeGraphService",
    "KnowledgeGraphRetrievalEngine",
]
