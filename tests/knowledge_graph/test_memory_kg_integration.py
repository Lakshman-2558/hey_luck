"""Integration tests for Knowledge Graph with MemoryRetrievalService, ContextManager, and ChatOrchestrator."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from backend.ai.base import AIProvider
from backend.ai.types import ProviderType
from backend.knowledge_graph.models import Entity
from backend.knowledge_graph.retrieval_engine import KnowledgeGraphRetrievalEngine
from backend.knowledge_graph.service import KnowledgeGraphService
from backend.knowledge_graph.storage.memory_storage import InMemoryGraphStorage
from backend.memory.context.context_manager import ContextManager
from backend.memory.long_term.profile_repository import ProfileRepository
from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.memory.models.schemas import (
    MemoryCategory,
    MemoryItem,
    MemoryPayload,
    UserProfile,
)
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
from backend.memory.storage.storage import MemoryRepository


class TestMemoryKGIntegration(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_integration.db"

        self.repo = MemoryRepository(db_path=self.db_path)
        self.prof_repo = ProfileRepository(db_path=self.db_path)
        self.sess_mgr = SessionManager()

        self.kg_storage = InMemoryGraphStorage()
        self.kg_service = KnowledgeGraphService(storage=self.kg_storage)

        # Mock RAG service
        self.mock_rag = MagicMock()
        self.mock_rag.build_context.return_value = "### RAG Document Context\n- [Doc1#chunk0]: Architecture overview."

    def tearDown(self):
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_multi_engine_retrieval_with_graph(self):
        # 1. Store memory item
        self.repo.create(
            category="preferences",
            key="favorite_editor",
            content="VSCode with dark theme",
        )

        # 2. Ingest graph knowledge
        self.kg_service.ingest_text("Lakshman uses VSCode and develops Hey Luck.")

        # 3. Create retriever with both RAG and KG services wired
        retriever = create_default_retriever(
            repository=self.repo,
            session_manager=self.sess_mgr,
            profile_repository=self.prof_repo,
            rag_service=self.mock_rag,
            kg_service=self.kg_service,
            semantic_enabled=False,
        )

        # Query with graph enabled
        query = RetrievalQuery(query="VSCode", include_graph=True, limit=10)
        results = retriever.retrieve(query)

        sources = {r.source for r in results}
        self.assertIn(RetrievalSource.KEYWORD, sources)
        self.assertIn(RetrievalSource.GRAPH, sources)

    def test_context_manager_graph_retrieval(self):
        self.kg_service.ingest_text("Lakshman works on Hey Luck.")
        ctx_mgr = ContextManager(
            repository=self.repo,
            kg_service=self.kg_service,
            rag_service=self.mock_rag,
        )

        # Retrieve graph context block
        kg_context = ctx_mgr.retrieve_graph_context("Lakshman")
        self.assertIn("Knowledge Graph Context", kg_context)
        self.assertIn("Lakshman", kg_context)
        self.assertIn("Hey Luck", kg_context)

        # Retrieve RAG context block
        rag_context = ctx_mgr.retrieve_rag_context("Architecture")
        self.assertIn("RAG Document Context", rag_context)

    def test_chat_orchestrator_receives_graph_and_rag_context(self):
        self.kg_service.ingest_text("Lakshman lives in Hyderabad.")

        mock_provider = MagicMock(spec=AIProvider)
        mock_provider.provider_type = ProviderType.LOCAL
        mock_provider.provider_name = "mock"
        mock_provider.model_name = "test-model"
        mock_provider.is_available.return_value = True
        mock_provider.generate_reply.return_value = ("Hello Lakshman!", [])

        orchestrator = ChatOrchestrator(
            memory_repository=self.repo,
            ai_provider=mock_provider,
            rag_service=self.mock_rag,
            kg_service=self.kg_service,
        )

        response = orchestrator.handle("Where does Lakshman live?")
        self.assertEqual(response, "Hello Lakshman!")

        # Verify that memory_brief passed to generate_reply contains graph and RAG context
        call_args = mock_provider.generate_reply.call_args
        memory_brief = call_args[1].get("memory_brief") or call_args[0][2]
        self.assertIn("Knowledge Graph Context", memory_brief)
        self.assertIn("Lakshman", memory_brief)
        self.assertIn("Hyderabad", memory_brief)
        self.assertIn("RAG Document Context", memory_brief)


if __name__ == "__main__":
    unittest.main()
