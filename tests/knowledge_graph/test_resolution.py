"""Unit tests for EntityResolver and duplicate entity merging."""

import unittest

from backend.knowledge_graph.models import Entity, Relationship
from backend.knowledge_graph.resolution import EntityResolver, token_jaccard_similarity
from backend.knowledge_graph.storage.memory_storage import InMemoryGraphStorage


class TestEntityResolution(unittest.TestCase):
    def setUp(self):
        self.storage = InMemoryGraphStorage()
        self.resolver = EntityResolver(self.storage, similarity_threshold=0.8)

    def test_jaccard_similarity(self):
        self.assertEqual(token_jaccard_similarity("FastAPI framework", "FastAPI Framework"), 1.0)
        self.assertGreater(token_jaccard_similarity("Google DeepMind", "DeepMind Google AI"), 0.5)
        self.assertEqual(token_jaccard_similarity("Apple", "Microsoft"), 0.0)

    def test_canonical_and_alias_resolution(self):
        primary = Entity(name="Python", entity_type="technology", aliases=["Python 3"])
        self.storage.add_entity(primary)

        # Candidate with lowercase name
        candidate = Entity(name="python", entity_type="technology")
        resolved = self.resolver.resolve_or_create(candidate)
        self.assertEqual(resolved.id, primary.id)

        # Candidate matching alias
        cand_alias = Entity(name="Python 3", entity_type="technology")
        resolved_alias = self.resolver.resolve_or_create(cand_alias)
        self.assertEqual(resolved_alias.id, primary.id)

    def test_merge_attributes_and_aliases(self):
        primary = Entity(
            name="Lakshman",
            entity_type="person",
            attributes={"role": "developer"},
            confidence=0.8,
        )
        self.storage.add_entity(primary)

        # Secondary entity with new attributes and alias
        secondary = Entity(
            name="Lakshman",
            entity_type="person",
            aliases=["Lucky"],
            attributes={"city": "Hyderabad"},
            confidence=0.95,
        )
        resolved = self.resolver.resolve_or_create(secondary)

        self.assertEqual(resolved.id, primary.id)
        self.assertEqual(resolved.attributes.get("role"), "developer")
        self.assertEqual(resolved.attributes.get("city"), "Hyderabad")
        self.assertIn("Lucky", resolved.aliases)
        self.assertEqual(resolved.confidence, 0.95)

    def test_remap_relationships_when_merging(self):
        # Entity 1 (Primary)
        e1 = Entity(name="FastAPI", entity_type="technology")
        self.storage.add_entity(e1)

        # Entity 2 (Duplicate to be merged)
        e2 = Entity(name="FastAPI Framework", entity_type="technology")
        self.storage.add_entity(e2)

        # Entity 3 (User)
        user = Entity(name="Developer", entity_type="person")
        self.storage.add_entity(user)

        # Relationship user -> e2 ("uses")
        rel = Relationship(source_id=user.id, target_id=e2.id, relation_type="uses")
        self.storage.add_relationship(rel)

        # Force merge e2 into e1
        self.resolver.merge_entities(primary=e1, secondary=e2)

        # e2 should now be deleted from storage
        self.assertIsNone(self.storage.get_entity(e2.id))

        # Relationship should now point from user to e1
        neighbors = self.storage.get_neighbors(user.id, direction="out")
        self.assertEqual(len(neighbors), 1)
        r, target = neighbors[0]
        self.assertEqual(target.id, e1.id)
        self.assertEqual(r.relation_type, "uses")


if __name__ == "__main__":
    unittest.main()
