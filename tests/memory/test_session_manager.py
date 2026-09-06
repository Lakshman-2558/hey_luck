"""Unit tests for SessionManager (Phase 2 - Lesson 9)."""

import unittest
from backend.memory.short_term.session_manager import SessionManager


class TestSessionManager(unittest.TestCase):
    """Test suite for in-memory SessionManager."""

    def setUp(self) -> None:
        self.session_mgr = SessionManager(max_history_turns=5)

    def test_messages_stored_in_order_with_preserved_roles(self) -> None:
        """Messages must be stored chronologically preserving roles."""
        self.session_mgr.add_message("user", "Hello")
        self.session_mgr.add_message("assistant", "Hi Lakshman!")

        history = self.session_mgr.get_history()
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0].role, "user")
        self.assertEqual(history[0].content, "Hello")
        self.assertEqual(history[1].role, "assistant")
        self.assertEqual(history[1].content, "Hi Lakshman!")

    def test_recent_history_formatted_for_gemini(self) -> None:
        """get_recent_history must return formatted dict list."""
        self.session_mgr.add_message("user", "What is Python?")
        self.session_mgr.add_message("assistant", "Python is a programming language.")

        recent = self.session_mgr.get_recent_history(limit=2)
        self.assertEqual(len(recent), 2)
        self.assertEqual(recent[0], {"role": "user", "content": "What is Python?"})
        self.assertEqual(recent[1], {"role": "assistant", "content": "Python is a programming language."})

    def test_history_limit_enforced(self) -> None:
        """Adding turns beyond max_history_turns must prune oldest turns."""
        for i in range(10):
            self.session_mgr.add_message("user", f"Message {i}")

        history = self.session_mgr.get_history()
        self.assertEqual(len(history), 5)
        self.assertEqual(history[0].content, "Message 5")
        self.assertEqual(history[-1].content, "Message 9")

    def test_session_reset_clears_ram_history(self) -> None:
        """clear_session must empty RAM history for specified session."""
        self.session_mgr.add_message("user", "Remember this turn")
        self.session_mgr.clear_session()

        history = self.session_mgr.get_history()
        self.assertEqual(len(history), 0)

    def test_multi_session_isolation(self) -> None:
        """Different session IDs must maintain independent in-RAM history pools."""
        s1 = self.session_mgr.start_session("session_1")
        s2 = self.session_mgr.start_session("session_2")

        self.session_mgr.add_message("user", "Session 1 Msg", session_id=s1)
        self.session_mgr.add_message("user", "Session 2 Msg", session_id=s2)

        h1 = self.session_mgr.get_history(s1)
        h2 = self.session_mgr.get_history(s2)

        self.assertEqual(len(h1), 1)
        self.assertEqual(h1[0].content, "Session 1 Msg")
        self.assertEqual(len(h2), 1)
        self.assertEqual(h2[0].content, "Session 2 Msg")

    def test_empty_session_handling(self) -> None:
        """Retrieving history for empty or non-existent session must return empty list."""
        history = self.session_mgr.get_history("non_existent_session")
        self.assertEqual(history, [])


if __name__ == "__main__":
    unittest.main()
