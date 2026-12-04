"""Unit tests for RAGRepository SQLite persistence."""

import tempfile
import unittest
from pathlib import Path

from backend.memory.storage.database import init_db
from backend.rag.models import DocumentChunk, DocumentMetadata
from backend.rag.storage import RAGRepository


class TestRAGStorage(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_rag.db"
        init_db(self.db_path)
        self.repo = RAGRepository(self.db_path)

    def tearDown(self) -> None:
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_save_and_get_document(self) -> None:
        doc = DocumentMetadata(
            id="doc_test_1",
            filename="architecture.md",
            file_path=str(Path("/safe/workspace/architecture.md").resolve()),
            file_hash="abcd1234hash",
            file_size=1024,
            mime_type=".md",
            total_chunks=2,
            extra_metadata={"author": "Lakshman"},
        )

        self.repo.save_document(doc)

        # Lookup by ID
        fetched = self.repo.get_document_by_id("doc_test_1")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.filename, "architecture.md")
        self.assertEqual(fetched.file_hash, "abcd1234hash")
        self.assertEqual(fetched.extra_metadata.get("author"), "Lakshman")

        # Lookup by Hash
        by_hash = self.repo.get_document_by_hash("abcd1234hash")
        self.assertIsNotNone(by_hash)
        self.assertEqual(by_hash.id, "doc_test_1")

        # Lookup by Path
        by_path = self.repo.get_document_by_path(doc.file_path)
        self.assertIsNotNone(by_path)
        self.assertEqual(by_path.id, "doc_test_1")

    def test_save_chunks_and_cascade_delete(self) -> None:
        doc = DocumentMetadata(
            id="doc_test_2",
            filename="notes.txt",
            file_path=str(Path("/safe/workspace/notes.txt").resolve()),
            file_hash="hash9876",
            file_size=500,
            mime_type=".txt",
            total_chunks=2,
        )
        self.repo.save_document(doc)

        chunk1 = DocumentChunk(
            id="doc_test_2#chunk_0",
            document_id="doc_test_2",
            chunk_index=0,
            text="First section of notes.",
            token_count=5,
        )
        chunk2 = DocumentChunk(
            id="doc_test_2#chunk_1",
            document_id="doc_test_2",
            chunk_index=1,
            text="Second section of notes.",
            token_count=5,
        )

        self.repo.save_chunks([chunk1, chunk2])

        chunks = self.repo.get_chunks_by_doc_id("doc_test_2")
        self.assertEqual(len(chunks), 2)
        self.assertEqual(chunks[0].id, "doc_test_2#chunk_0")
        self.assertEqual(chunks[1].id, "doc_test_2#chunk_1")

        # Delete document - should cascade delete chunks
        deleted = self.repo.delete_document("doc_test_2")
        self.assertTrue(deleted)
        self.assertIsNone(self.repo.get_document_by_id("doc_test_2"))
        self.assertEqual(len(self.repo.get_chunks_by_doc_id("doc_test_2")), 0)

    def test_delete_chunks_by_doc_id(self) -> None:
        doc = DocumentMetadata(
            id="doc_test_3",
            filename="data.csv",
            file_path=str(Path("/safe/workspace/data.csv").resolve()),
            file_hash="hash_csv",
            file_size=200,
            mime_type=".csv",
            total_chunks=1,
        )
        self.repo.save_document(doc)
        chunk = DocumentChunk(
            id="doc_test_3#chunk_0",
            document_id="doc_test_3",
            chunk_index=0,
            text="col1,col2\nval1,val2",
        )
        self.repo.save_chunks([chunk])

        # Delete only chunks
        deleted_count = self.repo.delete_chunks_by_doc_id("doc_test_3")
        self.assertEqual(deleted_count, 1)

        # Document still exists, chunks are gone
        self.assertIsNotNone(self.repo.get_document_by_id("doc_test_3"))
        self.assertEqual(len(self.repo.get_chunks_by_doc_id("doc_test_3")), 0)


if __name__ == "__main__":
    unittest.main()
