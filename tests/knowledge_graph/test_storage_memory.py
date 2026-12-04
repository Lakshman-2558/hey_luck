"""Unit tests for InMemoryGraphStorage."""

import unittest

from backend.knowledge_graph.models import Entity, Relationship
from backend.knowledge_graph.storage.memory_storage import InMemoryGraphStorage


class TestInMemoryGraphStorage(unittest.TestCase):
    def setUp(self):
        self.storage = InMemoryGraphStorage()

    def test_entity_crud(self):
        e = Entity(name="Python", entity_type="technology", aliases=["py"])
        self.storage.add_entity(e)

        # Get by ID
        fetched = self.storage.get_entity(e.id)
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.name, "Python")

        # Get by exact name
        by_name = self.storage.get_entity_by_name("Python")
        self.assertIsNotNone(by_name)
        self.assertEqual(by_name.id, e.id)

        # Get by alias
        by_alias = self.storage.get_entity_by_name("py")
        self.assertIsNotNone(by_alias)
        self.assertEqual(by_alias.id, e.id)

        # Search entities
        search_res = self.storage.search_entities("pyt")
        self.assertEqual(len(search_res), 1)

        # Delete entity
        self.assertTrue(self.storage.delete_entity(e.id))
        self.assertIsNone(self.storage.get_entity(e.id))
        self.assertIsNone(self.storage.get_entity_by_name("Python"))

    def test_relationship_crud_and_cascade(self):
        e1 = Entity(name="Alice", entity_type="person")
        e2 = Entity(name="Bob", entity_type="person")
        self.storage.add_entity(e1)
        self.storage.add_entity(e2)

        rel = Relationship(source_id=e1.id, target_id=e2.id, relation_type="knows")
        self.storage.add_relationship(rel)

        # Get rel
        fetched_rel = self.storage.get_relationship(rel.id)
        self.assertIsNotNone(fetched_rel)
        self.assertEqual(fetched_rel.relation_type, "knows")

        # Find relationships
        found = self.storage.find_relationships(source_id=e1.id, relation_type="knows")
        self.assertEqual(len(found), 1)

        # Neighbors
        neighbors = self.storage.get_neighbors(e1.id, direction="out")
        self.assertEqual(len(neighbors), 1)
        self.assertEqual(neighbors[0][1].id, e2.id)

        # Cascade deletion when entity is deleted
        self.storage.delete_entity(e2.id)
        self.assertIsNone(self.storage.get_relationship(rel.id))
        self.assertEqual(len(self.storage.get_neighbors(e1.id)), 0)

    def test_subgraph_by_ids(self):
        e1 = Entity(name="E1")
        e2 = Entity(name="E2")
        e3 = Entity(name="E3")
        for ent in (e1, e2, e3):
            self.storage.add_entity(ent)

        r1 = Relationship(source_id=e1.id, target_id=e2.id, relation_type="rel1")
        r2 = Relationship(source_id=e2.id, target_id=e3.id, relation_type="rel2")
        self.storage.add_relationship(r1)
        self.storage.add_relationship(r2)

        subgraph = self.storage.get_subgraph_by_ids([e1.id, e2.id])
        self.assertEqual(len(subgraph.nodes), 2)
        self.assertEqual(len(subgraph.edges), 1)
        self.assertEqual(subgraph.edges[0].id, r1.id)


if __name__ == "__main__":
    unittest.main()
