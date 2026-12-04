"""Unit tests for KnowledgeGraphRetrievalEngine adapter."""

import unittest

from backend.knowledge_graph.models import Entity
from backend.knowledge_graph.retrieval_engine import KnowledgeGraphRetrievalEngine
from backend.knowledge_graph.service import KnowledgeGraphService
from backend.knowledge_graph.storage.memory_storage import InMemoryGraphStorage
from backend.memory.retrieval.types import (
    RetrievalQuery,
    RetrievalSource,
)


class TestKnowledgeGraphRetrievalEngine(unittest.TestCase):
    def setUp(self):
        self.storage = InMemoryGraphStorage()
        self.kg_service = KnowledgeGraphService(storage=self.storage)
        self.engine = KnowledgeGraphRetrievalEngine(self.kg_service)

        # Ingest sample knowledge
        self.kg_service.ingest_text("Lakshman works at Google and uses Python.")

    def test_engine_properties(self):
        self.assertEqual(self.engine.name, "knowledge_graph_engine")
        self.assertEqual(self.engine.source_type, RetrievalSource.GRAPH)
        self.assertTrue(self.engine.is_available())

    def test_retrieve_matching_entities(self):
        query = RetrievalQuery(query="Lakshman", include_graph=True, limit=5)
        results = self.engine.retrieve(query)

        self.assertGreaterEqual(len(results), 1)
        top = results[0]
        self.assertIsInstance(top.item, Entity)
        self.assertEqual(top.item.name, "Lakshman")
        self.assertEqual(top.source, RetrievalSource.GRAPH)
        self.assertIn(RetrievalSource.GRAPH, top.contributing_sources)
        self.assertIn("works_at", top.text)

    def test_retrieve_empty_or_nonmatching(self):
        query = RetrievalQuery(query="NonExistentAlien12345", include_graph=True)
        results = self.engine.retrieve(query)
        self.assertEqual(len(results), 0)

        empty_query = RetrievalQuery(query="")
        self.assertEqual(len(self.engine.retrieve(empty_query)), 0)


if __name__ == "__main__":
    unittest.main()
