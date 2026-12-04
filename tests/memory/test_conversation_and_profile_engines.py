"""Unit tests for ConversationRetrievalEngine and ProfileRetrievalEngine."""

import tempfile
import unittest
from pathlib import Path

from backend.memory.long_term.profile_repository import ProfileRepository
from backend.memory.retrieval.conversation_engine import ConversationRetrievalEngine
from backend.memory.retrieval.profile_engine import ProfileRetrievalEngine
from backend.memory.retrieval.types import RetrievalQuery, RetrievalSource
from backend.memory.short_term.session_manager import SessionManager
from backend.memory.storage.database import init_db


class TestConversationAndProfileEngines(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_conv_prof.db"
        init_db(self.db_path)

        self.session_mgr = SessionManager()
        self.profile_repo = ProfileRepository(self.db_path)

        self.conv_engine = ConversationRetrievalEngine(session_manager=self.session_mgr)
        self.prof_engine = ProfileRetrievalEngine(profile_repository=self.profile_repo)

    def tearDown(self) -> None:
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_conversation_retrieval(self) -> None:
        sid = self.session_mgr.start_session("test_session")
        self.session_mgr.add_message("user", "Can you help me deploy my FastAPI app?", session_id=sid)
        self.session_mgr.add_message("assistant", "Sure! We can use Docker or systemd.", session_id=sid)
        self.session_mgr.add_message("user", "Let's go with Docker containers.", session_id=sid)

        q = RetrievalQuery(query="Docker containers", session_id=sid, include_conversation=True)
        results = self.conv_engine.retrieve(q)

        self.assertGreaterEqual(len(results), 1)
        self.assertEqual(results[0].source, RetrievalSource.CONVERSATION)
        self.assertIn("docker", results[0].text.lower())

    def test_profile_retrieval(self) -> None:
        self.profile_repo.update(
            display_name="Lakshman",
            profession="AI Architect",
            favourite_language="Python",
        )

        q = RetrievalQuery(query="architect", include_profile=True)
        results = self.prof_engine.retrieve(q)

        self.assertGreaterEqual(len(results), 1)
        self.assertEqual(results[0].source, RetrievalSource.PROFILE)
        self.assertEqual(results[0].metadata["field"], "profession")
        self.assertEqual(results[0].metadata["value"], "AI Architect")


if __name__ == "__main__":
    unittest.main()
