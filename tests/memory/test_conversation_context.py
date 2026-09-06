"""Integration tests for Conversation Context & Session Management (Phase 2 - Lesson 9)."""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from backend.memory.context.context_manager import ContextManager
from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.memory.models.schemas import ClassificationResult
from backend.memory.short_term.session_manager import SessionManager
from backend.memory.storage.storage import MemoryRepository
from backend.services.gemini_service import GeminiService


class TestConversationContext(unittest.TestCase):
    """Integration suite testing combined Session + Long-term context behavior."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.temp_dir.name) / "test_conv_context.db"
        self.repo = MemoryRepository(db_path=self.db_path)
        self.context_mgr = ContextManager(repository=self.repo)
        self.session_mgr = SessionManager(max_history_turns=10)
        self.mock_gemini = MagicMock(spec=GeminiService)
        self.mock_gemini.generate_reply.return_value = "Mocked Response"

        self.orchestrator = ChatOrchestrator(
            gemini_service=self.mock_gemini,
            memory_repository=self.repo,
            context_manager=self.context_mgr,
            session_manager=self.session_mgr,
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir.name, ignore_errors=True)

    def test_session_reset_clears_ram_history_but_retains_sqlite_memory(self) -> None:
        """Clearing session must wipe RAM turns while leaving durable SQLite memories untouched."""
        # 1. Store persistent memory in SQLite
        self.repo.create(category="personal", key="display_name", content="Lakshman", priority=10)

        # 2. Add turns to RAM session
        self.orchestrator._classifier.classify_utterance = MagicMock(
            return_value=ClassificationResult(should_save=False, source="rule")
        )
        self.orchestrator.handle("Turn 1 in RAM")
        self.orchestrator.handle("Turn 2 in RAM")

        self.assertEqual(len(self.session_mgr.get_history()), 4)  # 2 user + 2 assistant

        # 3. Clear session history
        self.orchestrator.clear_session()

        # RAM history is now zero
        self.assertEqual(len(self.session_mgr.get_history()), 0)

        # SQLite memory persists intact
        memories = self.repo.list(category="personal")
        self.assertEqual(len(memories), 1)
        self.assertEqual(memories[0].key, "display_name")

    def test_session_history_and_long_term_memory_combined(self) -> None:
        """ChatOrchestrator must pass both RAM session turns and retrieved long-term memory to Gemini."""
        self.repo.create(category="projects", key="name", content="Hey Luck", priority=8)

        self.orchestrator._classifier.classify_utterance = MagicMock(
            return_value=ClassificationResult(should_save=False, source="rule")
        )
        self.orchestrator.handle("My name is Lakshman")
        self.orchestrator.handle("What project am I building?")

        # Check call arguments to GeminiService
        self.assertEqual(self.mock_gemini.generate_reply.call_count, 2)
        _, kwargs = self.mock_gemini.generate_reply.call_args

        # History should contain prior RAM turns
        history = kwargs.get("history", [])
        self.assertGreater(len(history), 0)

        # Memory brief should contain SQLite long-term project fact
        memory_brief = kwargs.get("memory_brief", "")
        self.assertIn("Hey Luck", memory_brief)

    def test_session_failure_does_not_crash_chat(self) -> None:
        """If SessionManager fails, conversation turn must proceed safely."""
        failing_session_mgr = MagicMock(spec=SessionManager)
        failing_session_mgr.add_message.side_effect = Exception("RAM Memory Error")
        failing_session_mgr.get_recent_history.return_value = []

        orchestrator = ChatOrchestrator(
            gemini_service=self.mock_gemini,
            memory_repository=self.repo,
            context_manager=self.context_mgr,
            session_manager=failing_session_mgr,
        )

        response = orchestrator.handle("Hello")
        self.assertEqual(response, "Mocked Response")


if __name__ == "__main__":
    unittest.main()
