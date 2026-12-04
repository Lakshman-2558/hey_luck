"""Integration and unit tests for MemoryRetrievalService and ContextManager integration."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from backend.memory.context.context_manager import ContextManager
from backend.memory.long_term.profile_repository import ProfileRepository
from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.memory.models.schemas import MemoryCategory
from backend.memory.retrieval.retriever import (
    MemoryRetrievalService,
    create_default_retriever,
)
from backend.memory.retrieval.types import (
    RetrievalQuery,
    RetrievalSource,
    RetrievalStrategy,
)
from backend.memory.short_term.session_manager import SessionManager
from backend.memory.storage.database import init_db
from backend.memory.storage.storage import MemoryRepository


class TestUnifiedRetrieverIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_unified.db"
        init_db(self.db_path)

        self.repo = MemoryRepository(self.db_path)
        self.session_mgr = SessionManager()
        self.profile_repo = ProfileRepository(self.db_path)

        # Seed facts
        self.repo.create(
            category="projects",
            key="hey_luck",
            content="Building autonomous AI computer agent for local voice automation",
            importance=0.95,
            priority=9,
            pinned=True,
        )
        self.repo.create(
            category="preferences",
            key="theme",
            content="Deep dark night mode with high contrast text",
            importance=0.6,
            priority=4,
        )

        self.retriever = create_default_retriever(
            repository=self.repo,
            session_manager=self.session_mgr,
            profile_repository=self.profile_repo,
        )

    def tearDown(self) -> None:
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_engine_listing(self) -> None:
        engines = self.retriever.list_engines()
        self.assertIn("keyword_engine", engines)
        self.assertIn("metadata_engine", engines)
        self.assertIn("semantic_engine", engines)
        self.assertIn("conversation_engine", engines)
        self.assertIn("profile_engine", engines)

    def test_hybrid_search_blends_and_ranks(self) -> None:
        results = self.retriever.retrieve(
            "autonomous voice agent",
            strategy=RetrievalStrategy.HYBRID,
        )
        self.assertGreaterEqual(len(results), 1)
        top = results[0]
        self.assertEqual(top.item.key, "hey_luck")
        self.assertGreaterEqual(top.score, 0.5)

    def test_keyword_only_strategy(self) -> None:
        results = self.retriever.retrieve(
            "night mode contrast",
            strategy=RetrievalStrategy.KEYWORD_ONLY,
        )
        self.assertGreaterEqual(len(results), 1)
        self.assertEqual(results[0].item.key, "theme")
        self.assertEqual(results[0].source, RetrievalSource.KEYWORD)

    def test_metadata_only_strategy(self) -> None:
        results = self.retriever.retrieve(
            "",
            strategy=RetrievalStrategy.METADATA_ONLY,
            metadata_filters={"pinned": True},
        )
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].item.key, "hey_luck")
        self.assertEqual(results[0].source, RetrievalSource.METADATA)

    def test_semantic_preferred_with_fallback(self) -> None:
        # Disable semantic engine
        sem = self.retriever.get_engine("semantic_engine")
        if sem:
            setattr(sem, "_enabled", False)

        # Must gracefully fall back to keyword/metadata without error
        results = self.retriever.retrieve(
            "autonomous agent",
            strategy=RetrievalStrategy.SEMANTIC_PREFERRED,
        )
        self.assertGreaterEqual(len(results), 1)
        self.assertEqual(results[0].item.key, "hey_luck")

    def test_context_manager_with_retriever(self) -> None:
        ctx_mgr = ContextManager(
            repository=self.repo,
            token_budget=500,
            retriever=self.retriever,
        )
        self.assertIsNotNone(ctx_mgr.retriever)

        context_data = ctx_mgr.retrieve_context("autonomous voice agent")
        self.assertIn("memories", context_data)
        memories = context_data["memories"]
        self.assertGreaterEqual(len(memories), 1)
        self.assertEqual(memories[0]["key"], "hey_luck")

    def test_chat_orchestrator_initialization_with_retriever(self) -> None:
        mock_provider = MagicMock()
        mock_provider.generate_reply.return_value = "Hello Lakshman"

        orchestrator = ChatOrchestrator(
            ai_provider=mock_provider,
            memory_repository=self.repo,
            session_manager=self.session_mgr,
            memory_retriever=self.retriever,
        )
        self.assertIsNotNone(orchestrator._context_mgr.retriever)


if __name__ == "__main__":
    unittest.main()
