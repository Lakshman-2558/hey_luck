"""Tests for graceful fallback when vector engine is unavailable or errors out."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from backend.memory.storage.database import init_db
from backend.rag.service import RAGService
from backend.rag.storage import RAGRepository
from backend.rag.vector_index import RAGVectorIndex
from backend.tools.tool_validator import ToolValidator


class TestRAGFallback(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        self.db_path = self.temp_path / "test_fallback.db"
        init_db(self.db_path)
        self.repo = RAGRepository(self.db_path)

        # Ingest a sample doc
        doc_file = self.temp_path / "manual.txt"
        doc_file.write_text("Deployment manual for microservices and cloud infrastructure.", encoding="utf-8")

        self.validator = ToolValidator(workspace_dir=self.temp_path)
        self.service = RAGService(repository=self.repo, validator=self.validator, auto_sync=False)
        self.service.ingest_file(doc_file)

    def tearDown(self) -> None:
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_vector_engine_disabled_fallback_to_token_search(self) -> None:
        # Disable vector index
        disabled_index = RAGVectorIndex(enabled=False)
        resilient_service = RAGService(
            repository=self.repo,
            vector_index=disabled_index,
            auto_sync=False,
        )

        # Search should not crash, but fall back to token search over DB chunks
        results = resilient_service.search("microservices deployment", top_k=2)
        self.assertGreaterEqual(len(results), 1)
        self.assertIn("microservices", results[0].chunk.text.lower())

    def test_vector_engine_exception_fallback(self) -> None:
        # Mock vector index raising error
        faulty_index = MagicMock()
        faulty_index.is_available.return_value = True
        faulty_index.search.side_effect = RuntimeError("Embedding service unavailable")

        resilient_service = RAGService(
            repository=self.repo,
            vector_index=faulty_index,
            auto_sync=False,
        )

        results = resilient_service.search("microservices cloud", top_k=2)
        self.assertGreaterEqual(len(results), 1)
        self.assertIn("microservices", results[0].chunk.text.lower())


if __name__ == "__main__":
    unittest.main()
