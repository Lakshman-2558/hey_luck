"""Unit tests for RAG ingestion, duplicate detection, updates, and deletion."""

import tempfile
import unittest
from pathlib import Path

from backend.memory.storage.database import init_db
from backend.rag.service import RAGService
from backend.rag.storage import RAGRepository
from backend.tools.tool_validator import ToolValidator


class TestIngestionAndUpdates(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        self.db_path = self.temp_path / "test_ingestion.db"
        init_db(self.db_path)
        self.repo = RAGRepository(self.db_path)
        self.validator = ToolValidator(workspace_dir=self.temp_path)
        self.service = RAGService(repository=self.repo, validator=self.validator, auto_sync=False)

    def tearDown(self) -> None:
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_ingest_file_creates_chunks_and_vectors(self) -> None:
        file_path = self.temp_path / "guide.txt"
        file_path.write_text(
            "Hey Luck is an agentic coding assistant designed for local execution and automation.",
            encoding="utf-8",
        )

        doc, is_new = self.service.ingest_file(file_path)
        self.assertTrue(is_new)
        self.assertIsNotNone(doc.id)
        self.assertEqual(doc.filename, "guide.txt")
        self.assertGreater(doc.total_chunks, 0)
        self.assertGreater(self.service.vector_index.total_indexed, 0)

    def test_duplicate_detection(self) -> None:
        file_path = self.temp_path / "report.md"
        file_path.write_text("# Quarterly Report\n\nAll targets achieved.", encoding="utf-8")

        # 1. First ingest
        doc1, is_new1 = self.service.ingest_file(file_path)
        self.assertTrue(is_new1)
        initial_indexed = self.service.vector_index.total_indexed

        # 2. Second ingest with identical content -> should detect duplicate
        doc2, is_new2 = self.service.ingest_file(file_path)
        self.assertFalse(is_new2)
        self.assertEqual(doc1.id, doc2.id)
        self.assertEqual(doc1.file_hash, doc2.file_hash)
        # Vector index count should not increase with duplicates
        self.assertEqual(self.service.vector_index.total_indexed, initial_indexed)

    def test_incremental_update_on_content_change(self) -> None:
        file_path = self.temp_path / "status.txt"
        file_path.write_text("Version 1.0 of software released.", encoding="utf-8")

        # Ingest v1
        doc1, is_new1 = self.service.ingest_file(file_path)
        self.assertTrue(is_new1)
        v1_id = doc1.id

        # Modify file content (v2)
        file_path.write_text("Version 2.0 released with RAG support and multi-engine memory.", encoding="utf-8")

        # Ingest v2 -> should detect content change and perform incremental re-index
        doc2, is_new2 = self.service.ingest_file(file_path)
        self.assertTrue(is_new2)
        self.assertEqual(doc2.id, v1_id)  # Same document ID preserved
        self.assertNotEqual(doc1.file_hash, doc2.file_hash)

        # Chunks in DB should reflect new content
        chunks = self.repo.get_chunks_by_doc_id(v1_id)
        self.assertIn("Version 2.0", chunks[0].text)

    def test_delete_document_cleans_db_and_index(self) -> None:
        file_path = self.temp_path / "temp.txt"
        file_path.write_text("Temporary file to be deleted.", encoding="utf-8")

        doc, _ = self.service.ingest_file(file_path)
        doc_id = doc.id
        self.assertGreater(self.service.vector_index.total_indexed, 0)

        # Delete document
        deleted = self.service.delete_document(doc_id)
        self.assertTrue(deleted)

        self.assertIsNone(self.repo.get_document_by_id(doc_id))
        self.assertEqual(len(self.repo.get_chunks_by_doc_id(doc_id)), 0)
        self.assertEqual(self.service.vector_index.total_indexed, 0)


if __name__ == "__main__":
    unittest.main()
