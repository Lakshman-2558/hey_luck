"""Unit tests for Knowledge Graph data models."""

import unittest

from backend.knowledge_graph.models import (
    Entity,
    GraphSearchResult,
    Relationship,
    Subgraph,
    normalize_entity_name,
)


class TestKGModels(unittest.TestCase):
    def test_normalize_entity_name(self):
        self.assertEqual(normalize_entity_name("  Lakshman   K.  "), "lakshman k")
        self.assertEqual(normalize_entity_name("FastAPI!"), "fastapi")
        self.assertEqual(normalize_entity_name("Machine-Learning"), "machine-learning")

    def test_entity_creation_defaults(self):
        ent = Entity(name="Lakshman", entity_type="person")
        self.assertTrue(ent.id.startswith("ent_"))
        self.assertEqual(ent.canonical_name, "lakshman")
        self.assertIn("Lakshman", ent.aliases)
        self.assertEqual(ent.confidence, 1.0)
        self.assertIsNotNone(ent.created_at)
        self.assertIsNotNone(ent.updated_at)

    def test_entity_aliases_and_attributes(self):
        ent = Entity(name="Google DeepMind", entity_type="organization", aliases=["DeepMind"])
        ent.add_alias("GDM")
        ent.add_alias("DeepMind")  # Duplicate check
        self.assertEqual(len(ent.aliases), 3)
        self.assertIn("GDM", ent.aliases)

        ent.merge_attributes({"founded": 2010, "city": "London"})
        ent.merge_attributes({"city": "New York", "country": "UK"})  # Should not overwrite existing city
        self.assertEqual(ent.attributes["founded"], 2010)
        self.assertEqual(ent.attributes["city"], "London")
        self.assertEqual(ent.attributes["country"], "UK")

    def test_relationship_creation(self):
        rel = Relationship(
            source_id="ent_1",
            target_id="ent_2",
            relation_type="WORKS AT",
            weight=0.9,
            source="memory:1",
        )
        self.assertTrue(rel.id.startswith("rel_"))
        self.assertEqual(rel.relation_type, "works_at")
        self.assertEqual(rel.weight, 0.9)
        self.assertEqual(rel.source, "memory:1")

    def test_subgraph_helpers(self):
        e1 = Entity(name="Alice", entity_type="person")
        e2 = Entity(name="Acme Corp", entity_type="organization")
        r = Relationship(source_id=e1.id, target_id=e2.id, relation_type="works_at")

        subgraph = Subgraph()
        self.assertTrue(subgraph.is_empty())

        subgraph.add_node(e1)
        subgraph.add_node(e2)
        subgraph.add_edge(r)

        self.assertFalse(subgraph.is_empty())
        self.assertEqual(subgraph.get_node(e1.id), e1)
        self.assertIsNone(subgraph.get_node("nonexistent"))

        edges = subgraph.get_edges_for_node(e1.id)
        self.assertEqual(len(edges), 1)
        self.assertEqual(edges[0].id, r.id)


if __name__ == "__main__":
    unittest.main()
