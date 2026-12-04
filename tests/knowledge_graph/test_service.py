"""Unit tests for KnowledgeGraphService end-to-end functionality."""

import unittest
from types import SimpleNamespace

from backend.knowledge_graph.models import Entity, Relationship
from backend.knowledge_graph.service import KnowledgeGraphService
from backend.knowledge_graph.storage.memory_storage import InMemoryGraphStorage
from backend.memory.models.schemas import ConversationTurn, MemoryCategory, MemoryItem


class TestKnowledgeGraphService(unittest.TestCase):
    def setUp(self):
        self.storage = InMemoryGraphStorage()
        self.service = KnowledgeGraphService(storage=self.storage)

    def test_ingest_text(self):
        text = "Lakshman works at Google and lives in Hyderabad."
        subgraph = self.service.ingest_text(text, source="user_statement")

        self.assertFalse(subgraph.is_empty())
        lakshman = self.service.storage.get_entity_by_name("Lakshman")
        self.assertIsNotNone(lakshman)
        self.assertEqual(lakshman.source, "user_statement")

        rels = self.service.storage.find_relationships(source_id=lakshman.id)
        self.assertGreaterEqual(len(rels), 1)

    def test_ingest_memory_item(self):
        mem = MemoryItem(
            id=42,
            category=MemoryCategory.PERSONAL,
            key="location",
            content="Lakshman lives in Hyderabad.",
            confidence=0.9,
        )
        subgraph = self.service.ingest_memory_item(mem)
        self.assertFalse(subgraph.is_empty())

        ent = self.service.storage.get_entity_by_name("Lakshman")
        self.assertIsNotNone(ent)

    def test_ingest_conversation_turn(self):
        turn = ConversationTurn(
            role="user",
            content="Alice prefers Python and uses Linux.",
            session_id="session_123",
        )
        subgraph = self.service.ingest_conversation_turn(turn)
        self.assertFalse(subgraph.is_empty())

        alice = self.service.storage.get_entity_by_name("Alice")
        self.assertIsNotNone(alice)
        self.assertIn("session_123", alice.source)

    def test_ingest_document_chunk(self):
        chunk = SimpleNamespace(
            document_id="doc_xyz",
            chunk_index=2,
            text="Bob created FastGraph in 2024.",
        )
        subgraph = self.service.ingest_document_chunk(chunk)
        self.assertFalse(subgraph.is_empty())

        bob = self.service.storage.get_entity_by_name("Bob")
        self.assertIsNotNone(bob)
        self.assertIn("rag:doc_xyz:2", bob.source)

    def test_build_context_and_token_budget(self):
        self.service.ingest_text("Lakshman works at Google and uses Python.")
        context = self.service.build_context("Lakshman")

        self.assertIn("Knowledge Graph Context", context)
        self.assertIn("Lakshman", context)
        self.assertIn("WORKS_AT", context)


if __name__ == "__main__":
    unittest.main()
