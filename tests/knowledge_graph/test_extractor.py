"""Unit tests for EntityRelationshipExtractor (rule-based, AI, and offline fallback)."""

import json
import unittest
from unittest.mock import MagicMock

from backend.ai.base import AIProvider
from backend.ai.types import ProviderType
from backend.knowledge_graph.extractor import (
    EntityRelationshipExtractor,
    ExtractedEntity,
    ExtractedGraphPayload,
    ExtractedRelationship,
)


class TestEntityRelationshipExtractor(unittest.TestCase):
    def test_deterministic_extraction(self):
        extractor = EntityRelationshipExtractor()
        text = "Lakshman works at Google DeepMind and lives in Hyderabad."
        subgraph = extractor.extract(text, source_ref="text:1")

        self.assertFalse(subgraph.is_empty())
        node_names = [n.name.lower() for n in subgraph.nodes]
        self.assertIn("lakshman", node_names)
        self.assertIn("google deepmind", node_names)
        self.assertIn("hyderabad", node_names)

        rel_types = [r.relation_type for r in subgraph.edges]
        self.assertIn("works_at", rel_types)
        self.assertIn("located_in", rel_types)

    def test_deterministic_preference_extraction(self):
        extractor = EntityRelationshipExtractor()
        text = "Alice prefers Dark Mode and uses Python."
        subgraph = extractor.extract(text)

        rel_types = [r.relation_type for r in subgraph.edges]
        self.assertIn("prefers", rel_types)
        self.assertIn("uses", rel_types)

    def test_ai_extraction_success(self):
        mock_provider = MagicMock(spec=AIProvider)
        mock_provider.is_available.return_value = True

        fake_payload = ExtractedGraphPayload(
            entities=[
                ExtractedEntity(name="Hey Luck", entity_type="project"),
                ExtractedEntity(name="Lakshman", entity_type="person"),
            ],
            relationships=[
                ExtractedRelationship(
                    source_name="Lakshman",
                    target_name="Hey Luck",
                    relation_type="created",
                )
            ],
        )
        mock_provider.generate_structured.return_value = fake_payload.model_dump_json()

        extractor = EntityRelationshipExtractor(provider=mock_provider)
        subgraph = extractor.extract("Lakshman created Hey Luck.")

        self.assertEqual(len(subgraph.nodes), 2)
        self.assertEqual(len(subgraph.edges), 1)
        self.assertEqual(subgraph.edges[0].relation_type, "created")

    def test_ai_failure_graceful_fallback(self):
        mock_provider = MagicMock(spec=AIProvider)
        mock_provider.is_available.return_value = True
        mock_provider.generate_structured.side_effect = RuntimeError("LLM rate limit reached")

        extractor = EntityRelationshipExtractor(provider=mock_provider)
        # Should NOT raise RuntimeError; should fall back to deterministic extraction
        text = "Lakshman works at Acme Corp."
        subgraph = extractor.extract(text)

        self.assertFalse(subgraph.is_empty())
        rel_types = [r.relation_type for r in subgraph.edges]
        self.assertIn("works_at", rel_types)


if __name__ == "__main__":
    unittest.main()
