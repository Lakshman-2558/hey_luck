"""Unit tests for GraphTraverser (k-hop expansion, shortest paths, decay scoring)."""

import unittest

from backend.knowledge_graph.models import Entity, Relationship
from backend.knowledge_graph.storage.memory_storage import InMemoryGraphStorage
from backend.knowledge_graph.traversal import GraphTraverser


class TestGraphTraverser(unittest.TestCase):
    def setUp(self):
        self.storage = InMemoryGraphStorage()
        self.traverser = GraphTraverser(self.storage)

        # Graph structure:
        # A (Alice) -> B (Bob) -> C (Carol) -> D (David)
        # A -> E (Acme)
        self.a = Entity(name="Alice", entity_type="person")
        self.b = Entity(name="Bob", entity_type="person")
        self.c = Entity(name="Carol", entity_type="person")
        self.d = Entity(name="David", entity_type="person")
        self.e = Entity(name="Acme", entity_type="organization")

        for node in (self.a, self.b, self.c, self.d, self.e):
            self.storage.add_entity(node)

        self.r_ab = Relationship(source_id=self.a.id, target_id=self.b.id, relation_type="knows")
        self.r_bc = Relationship(source_id=self.b.id, target_id=self.c.id, relation_type="knows")
        self.r_cd = Relationship(source_id=self.c.id, target_id=self.d.id, relation_type="knows")
        self.r_ae = Relationship(source_id=self.a.id, target_id=self.e.id, relation_type="works_at")

        for rel in (self.r_ab, self.r_bc, self.r_cd, self.r_ae):
            self.storage.add_relationship(rel)

    def test_k_hop_expansion_and_decay(self):
        # 1-hop from Alice
        subgraph, scores = self.traverser.k_hop_subgraph([self.a.id], max_depth=1, decay_factor=0.5)
        self.assertEqual(scores[self.a.id], 1.0)
        self.assertEqual(scores[self.b.id], 0.5)
        self.assertEqual(scores[self.e.id], 0.5)
        self.assertNotIn(self.c.id, scores)
        self.assertEqual(len(subgraph.nodes), 3)

        # 2-hop from Alice
        subgraph_2, scores_2 = self.traverser.k_hop_subgraph([self.a.id], max_depth=2, decay_factor=0.5)
        self.assertIn(self.c.id, scores_2)
        self.assertEqual(scores_2[self.c.id], 0.25)
        self.assertNotIn(self.d.id, scores_2)

    def test_find_shortest_path(self):
        path = self.traverser.find_shortest_path(self.a.id, self.c.id)
        self.assertIsNotNone(path)
        self.assertEqual(len(path), 2)
        # Hop 1: Alice -> Bob
        self.assertEqual(path[0][0].id, self.a.id)
        self.assertEqual(path[0][2].id, self.b.id)
        # Hop 2: Bob -> Carol
        self.assertEqual(path[1][0].id, self.b.id)
        self.assertEqual(path[1][2].id, self.c.id)

    def test_find_shortest_path_unconnected(self):
        isolated = Entity(name="Isolated Node")
        self.storage.add_entity(isolated)

        path = self.traverser.find_shortest_path(self.a.id, isolated.id)
        self.assertIsNone(path)

    def test_get_relevant_subgraph_for_query(self):
        subgraph = self.traverser.get_relevant_subgraph_for_query("Alice", max_depth=1)
        self.assertFalse(subgraph.is_empty())
        node_names = [n.name for n in subgraph.nodes]
        self.assertIn("Alice", node_names)
        self.assertIn("Bob", node_names)
        self.assertIn("Acme", node_names)


if __name__ == "__main__":
    unittest.main()
