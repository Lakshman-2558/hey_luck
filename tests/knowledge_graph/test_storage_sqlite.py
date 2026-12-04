"""Unit tests for SQLiteGraphStorage persistence and foreign keys."""

import tempfile
import unittest
from pathlib import Path

from backend.knowledge_graph.models import Entity, Relationship
from backend.knowledge_graph.storage.sqlite_storage import SQLiteGraphStorage


class TestSQLiteGraphStorage(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_kg.db"
        self.storage = SQLiteGraphStorage(db_path=self.db_path)

    def tearDown(self):
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_sqlite_entity_crud(self):
        e = Entity(
            name="Lakshman",
            entity_type="person",
            aliases=["Lucky"],
            attributes={"role": "developer"},
            confidence=0.95,
            source="test:1",
        )
        self.storage.add_entity(e)

        # Retrieve by ID
        fetched = self.storage.get_entity(e.id)
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.name, "Lakshman")
        self.assertEqual(fetched.attributes.get("role"), "developer")
        self.assertIn("Lucky", fetched.aliases)

        # Retrieve by name
        by_name = self.storage.get_entity_by_name("lakshman")
        self.assertIsNotNone(by_name)
        self.assertEqual(by_name.id, e.id)

        # Retrieve by alias
        by_alias = self.storage.get_entity_by_name("Lucky")
        self.assertIsNotNone(by_alias)
        self.assertEqual(by_alias.id, e.id)

        # Update entity
        e.merge_attributes({"status": "active"})
        self.storage.update_entity(e)
        updated = self.storage.get_entity(e.id)
        self.assertEqual(updated.attributes["status"], "active")

        # Search
        search_res = self.storage.search_entities("laksh")
        self.assertEqual(len(search_res), 1)

        # Delete
        self.assertTrue(self.storage.delete_entity(e.id))
        self.assertIsNone(self.storage.get_entity(e.id))

    def test_sqlite_relationship_crud_and_cascade(self):
        e1 = Entity(name="Developer", entity_type="person")
        e2 = Entity(name="Hey Luck", entity_type="project")
        self.storage.add_entity(e1)
        self.storage.add_entity(e2)

        rel = Relationship(
            source_id=e1.id,
            target_id=e2.id,
            relation_type="works_on",
            weight=0.9,
            source="test:rel",
        )
        self.storage.add_relationship(rel)

        # Retrieve relationship
        fetched_rel = self.storage.get_relationship(rel.id)
        self.assertIsNotNone(fetched_rel)
        self.assertEqual(fetched_rel.relation_type, "works_on")

        # Neighbors query
        neighbors = self.storage.get_neighbors(e1.id, direction="out")
        self.assertEqual(len(neighbors), 1)
        r, target = neighbors[0]
        self.assertEqual(target.name, "Hey Luck")

        # Cascade delete on source entity deletion
        self.storage.delete_entity(e1.id)
        self.assertIsNone(self.storage.get_relationship(rel.id))
        self.assertEqual(len(self.storage.get_neighbors(e2.id)), 0)


if __name__ == "__main__":
    unittest.main()
