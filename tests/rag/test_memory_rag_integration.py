"""Integration tests combining Memory Retrieval Service and RAG Service."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from backend.memory.context.context_manager import ContextManager
from backend.memory.long_term.profile_repository import ProfileRepository
from backend.memory.managers.chat_orchestrator import ChatOrchestrator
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
from backend.rag.retrieval_engine import RAGRetrievalEngine
from backend.rag.service import RAGService
from backend.rag.storage import RAGRepository


class TestMemoryRAGIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        self.db_path = self.temp_path / "test_integration_rag.db"
        init_db(self.db_path)

        # 1. Memory persistence
        self.memory_repo = MemoryRepository(self.db_path)
        self.profile_repo = ProfileRepository(self.db_path)
        self.session_mgr = SessionManager()

        # Seed memory facts
        self.memory_repo.create(
            category="projects",
            key="hey_luck",
            content="Hey Luck is an autonomous personal AI computer agent",
            importance=0.9,
            priority=8,
            pinned=True,
        )

        # 2. RAG persistence & service
        from backend.tools.tool_validator import ToolValidator
        self.rag_repo = RAGRepository(self.db_path)
        self.rag_validator = ToolValidator(workspace_dir=self.temp_path)
        self.rag_service = RAGService(repository=self.rag_repo, validator=self.rag_validator, auto_sync=False)

        # Ingest document
        doc_file = self.temp_path / "agent_specs.md"
        doc_file.write_text(
            "# Agent Specifications\n\nHey Luck architecture mandates deterministic tool execution boundaries.",
            encoding="utf-8",
        )
        self.rag_service.ingest_file(doc_file)

        # 3. Create unified retriever with RAG engine registered
        self.retriever = create_default_retriever(
            repository=self.memory_repo,
            session_manager=self.session_mgr,
            profile_repository=self.profile_repo,
            rag_service=self.rag_service,
        )

    def tearDown(self) -> None:
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_multi_engine_search_includes_rag_chunks(self) -> None:
        # Search query with include_rag = True
        q = RetrievalQuery(
            query="deterministic tool execution boundaries",
            include_rag=True,
            limit=5,
        )
        results = self.retriever.retrieve(q)

        self.assertGreaterEqual(len(results), 1)
        sources = [r.source for r in results]
        self.assertIn(RetrievalSource.RAG, sources)

        # Check RAG result item is a DocumentChunk
        rag_hit = next(r for r in results if r.source == RetrievalSource.RAG)
        self.assertTrue(hasattr(rag_hit.item, "document_id"))
        self.assertIn("deterministic", rag_hit.text.lower())

    def test_context_manager_retrieves_both_memory_and_rag(self) -> None:
        ctx_mgr = ContextManager(
            repository=self.memory_repo,
            retriever=self.retriever,
            rag_service=self.rag_service,
        )

        # 1. Memory context
        mem_data = ctx_mgr.retrieve_context("Hey Luck autonomous")
        self.assertIn("memories", mem_data)
        self.assertGreaterEqual(len(mem_data["memories"]), 1)

        # 2. RAG context
        rag_block = ctx_mgr.retrieve_rag_context("tool execution boundaries")
        self.assertIn("RETRIEVED DOCUMENT DATA", rag_block)
        self.assertIn("agent_specs.md", rag_block)

    def test_chat_orchestrator_integration_with_rag(self) -> None:
        mock_provider = MagicMock()
        mock_provider.generate_reply.return_value = "Verified with RAG context."

        orchestrator = ChatOrchestrator(
            ai_provider=mock_provider,
            memory_repository=self.memory_repo,
            session_manager=self.session_mgr,
            memory_retriever=self.retriever,
            rag_service=self.rag_service,
        )

        reply = orchestrator.handle("Explain the tool execution boundaries")
        self.assertEqual(reply, "Verified with RAG context.")

        # Verify generate_reply was called and memory_brief contained the RAG document block
        call_args = mock_provider.generate_reply.call_args
        memory_brief = call_args.kwargs.get("memory_brief") or call_args[1].get("memory_brief")
        self.assertIn("RETRIEVED DOCUMENT DATA", memory_brief)
        self.assertIn("agent_specs.md", memory_brief)


if __name__ == "__main__":
    unittest.main()
