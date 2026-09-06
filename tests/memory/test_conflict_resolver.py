"""Unit tests for MemoryConflictResolver (Phase 2 - Lesson 10)."""

import shutil
import tempfile
import unittest
from pathlib import Path

from backend.memory.models.schemas import ClassificationResult, MemoryCategory, MemoryItem, ProjectPayload, TaskPayload
from backend.memory.ranking.conflict_resolver import MemoryConflictResolver
from backend.memory.storage.storage import MemoryRepository


class TestMemoryConflictResolver(unittest.TestCase):
    """Test suite for MemoryConflictResolver rules 1 to 6."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.temp_dir.name) / "test_conflict.db"
        self.repo = MemoryRepository(db_path=self.db_path)
        self.resolver = MemoryConflictResolver()

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir.name, ignore_errors=True)

    def test_1_existing_task_a_plus_new_task_b_both_remain(self) -> None:
        """Creating a new task must NEVER overwrite an existing task (Task Identity Rule)."""
        t1 = self.repo.create(category="tasks", key="task_1", content=TaskPayload(title="Complete Memory Engine"))

        classification = ClassificationResult(
            should_save=True,
            category=MemoryCategory.TASKS,
            key="task_2",
            content=TaskPayload(title="Prepare placement script"),
        )
        existing = self.repo.list(category="tasks")

        res = self.resolver.resolve("Create a script for placement preparation.", classification, existing)

        self.assertEqual(res.action, "CREATE")
        self.assertIsNone(res.target_id)

    def test_2_existing_project_a_plus_new_project_b_both_remain(self) -> None:
        """Creating a new project must NEVER overwrite an existing project (Project Identity Rule)."""
        p1 = self.repo.create(category="projects", key="hey_luck", content=ProjectPayload(project_name="Hey Luck"))

        classification = ClassificationResult(
            should_save=True,
            category=MemoryCategory.PROJECTS,
            key="student_perf",
            content=ProjectPayload(project_name="Student Performance Prediction"),
        )
        existing = self.repo.list(category="projects")

        res = self.resolver.resolve("I'm also working on a Student Performance project.", classification, existing)

        self.assertEqual(res.action, "CREATE")

    def test_3_preference_explicit_switch_updates_existing(self) -> None:
        """Explicit switch cue ('switched from VS Code to Vim') must trigger UPDATE."""
        pref = self.repo.create(category="preferences", key="editor", content="VS Code")

        classification = ClassificationResult(
            should_save=True,
            category=MemoryCategory.PREFERENCES,
            key="editor",
            content="Vim",
        )
        existing = self.repo.list(category="preferences")

        res = self.resolver.resolve("I switched from VS Code to Vim.", classification, existing)

        self.assertEqual(res.action, "UPDATE")
        self.assertEqual(res.target_id, pref.id)

    def test_4_preference_additive_info_preserves_both(self) -> None:
        """Additive cue ('I also use Vim') must preserve existing preference without overwriting."""
        self.repo.create(category="preferences", key="editor", content="VS Code")

        classification = ClassificationResult(
            should_save=True,
            category=MemoryCategory.PREFERENCES,
            key="editor",
            content="Vim",
        )
        existing = self.repo.list(category="preferences")

        res = self.resolver.resolve("I also use Vim.", classification, existing)

        self.assertIn(res.action, {"CREATE", "PRESERVE_BOTH"})

    def test_5_unrelated_statement_leaves_existing_goal_unchanged(self) -> None:
        """Unrelated input must create new record without modifying existing goal."""
        g1 = self.repo.create(category="goals", key="main_goal", content="Become AI Engineer")

        classification = ClassificationResult(
            should_save=True,
            category=MemoryCategory.PROJECTS,
            key="side_project",
            content="FastAPI API",
        )
        existing = self.repo.list(category="goals")

        res = self.resolver.resolve("Help me design a FastAPI API", classification, existing)

        self.assertEqual(res.action, "CREATE")
        # Ensure goal remains unchanged
        fetched = self.repo.get(g1.id)
        self.assertEqual(fetched.content, "Become AI Engineer")

    def test_6_ambiguous_update_preserves_existing_data(self) -> None:
        """Ambiguous input without explicit switch cues must preserve existing data (Fail-Safe Principle)."""
        pref = self.repo.create(category="preferences", key="favorite_food", content="Biryani")

        classification = ClassificationResult(
            should_save=True,
            category=MemoryCategory.PREFERENCES,
            key="favorite_food",
            content="Pasta",
        )
        existing = self.repo.list(category="preferences")

        # Ambiguous: No 'switched' or 'changed' keyword
        res = self.resolver.resolve("Pasta is tasty", classification, existing)

        self.assertIn(res.action, {"CREATE", "PRESERVE_BOTH"})

    def test_7_duplicate_exact_memory_ignored(self) -> None:
        """Exact identical memory must be flagged as DUPLICATE to avoid duplicate rows."""
        self.repo.create(category="preferences", key="editor", content="VS Code")

        classification = ClassificationResult(
            should_save=True,
            category=MemoryCategory.PREFERENCES,
            key="editor",
            content="VS Code",
        )
        existing = self.repo.list(category="preferences")

        res = self.resolver.resolve("VS Code is my editor", classification, existing)

        self.assertEqual(res.action, "DUPLICATE")


if __name__ == "__main__":
    unittest.main()
