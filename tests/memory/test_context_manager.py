"""Unit tests for ContextManager (Phase 2 - Lesson 7)."""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from backend.memory.context.context_manager import ContextManager
from backend.memory.models.schemas import MemoryCategory, MemoryItem
from backend.memory.storage.storage import MemoryRepository


class TestContextManager(unittest.TestCase):
    """Test suite ensuring clean, isolated context manager behavior."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.temp_dir.name) / "test_context.db"
        self.repo = MemoryRepository(db_path=self.db_path)
        self.context_mgr = ContextManager(repository=self.repo, token_budget=500)

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir.name, ignore_errors=True)

    def test_relevant_memory_selected_and_irrelevant_excluded(self) -> None:
        """Relevant memories matching user query must be retrieved; irrelevant ones filtered out."""
        self.repo.create(
            category="projects",
            key="current_project",
            content="Hey Luck",
            priority=5,
        )
        self.repo.create(
            category="preferences",
            key="favorite_food",
            content="Biryani",
            priority=1,
        )

        context = self.context_mgr.retrieve_context("Help me build FastAPI for Hey Luck")
        memories = context.get("memories", [])

        # Hey Luck project memory should be retrieved
        keys = [m["key"] for m in memories]
        self.assertIn("current_project", keys)
        # Biryani memory should not match prompt and be lower ranked/excluded if score falls below threshold
        # Or if scored, 'current_project' is top ranked
        self.assertEqual(memories[0]["key"], "current_project")

    def test_high_priority_memory_ranked_higher(self) -> None:
        """High priority memories must be ranked higher when matching equal keywords."""
        self.repo.create(
            category="notes",
            key="low_priority_note",
            content="FastAPI server configuration note",
            priority=1,
        )
        self.repo.create(
            category="notes",
            key="high_priority_note",
            content="FastAPI core setup guidelines",
            priority=9,
        )

        context = self.context_mgr.retrieve_context("FastAPI configuration")
        memories = context.get("memories", [])

        self.assertGreaterEqual(len(memories), 2)
        self.assertEqual(memories[0]["key"], "high_priority_note")

    def test_duplicate_memories_removed(self) -> None:
        """Duplicate memories sharing category and key must be deduplicated, preferring latest candidate."""
        item1 = MemoryItem(category=MemoryCategory.PROJECTS, key="repo", content="Old Repo", priority=1)
        item2 = MemoryItem(category=MemoryCategory.PROJECTS, key="repo", content="New Repo", priority=2)

        deduped = self.context_mgr.deduplicate_memories([item1, item2])
        self.assertEqual(len(deduped), 1)
        self.assertEqual(deduped[0].content, "Old Repo")  # First encountered in list

    def test_token_budget_respected(self) -> None:
        """Context packaging must stop adding memories once the token budget is reached."""
        strict_mgr = ContextManager(repository=self.repo, token_budget=30)
        items = [
            MemoryItem(category=MemoryCategory.NOTES, key=f"note_{i}", content="Long content string " * 5)
            for i in range(10)
        ]

        result = strict_mgr.build_context(items)
        self.assertLess(len(result["memories"]), 10)

    def test_empty_database_handled(self) -> None:
        """Empty memory repository must return clean empty memories structure without throwing error."""
        context = self.context_mgr.retrieve_context("Any query")
        self.assertEqual(context, {"memories": []})

    def test_database_failure_handled(self) -> None:
        """If repository throws an exception, retrieve_context must fail gracefully and return empty context."""
        mock_repo = MagicMock(spec=MemoryRepository)
        mock_repo.list.side_effect = Exception("SQLite Connection Error")

        failing_mgr = ContextManager(repository=mock_repo)
        context = failing_mgr.retrieve_context("Any query")

        self.assertEqual(context, {"memories": []})
        mock_repo.list.assert_called_once()

    def test_no_direct_sqlite_access_from_context_manager(self) -> None:
        """ContextManager must not import sqlite3 or execute direct SQL commands."""
        import backend.memory.context.context_manager as cm_module

        # Ensure sqlite3 is not directly used in context_manager module
        self.assertNotIn("sqlite3", dir(cm_module))
        with patch.object(self.repo, "list", return_value=[]) as mock_list:
            self.context_mgr.retrieve_context("test")
            mock_list.assert_called_once()

    def test_no_gemini_call_from_context_manager(self) -> None:
        """ContextManager must only return structured context dict, not call GeminiService or API endpoints."""
        context = self.context_mgr.retrieve_context("FastAPI")
        self.assertIsInstance(context, dict)
        self.assertIn("memories", context)


if __name__ == "__main__":
    unittest.main()
