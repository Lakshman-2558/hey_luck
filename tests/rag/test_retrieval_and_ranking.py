"""Unit tests for RAG retrieval, ranking, and citations."""

import tempfile
import unittest
from pathlib import Path

from backend.memory.storage.database import init_db
from backend.rag.service import RAGService
from backend.rag.storage import RAGRepository
from backend.tools.tool_validator import ToolValidator


class TestRetrievalAndRanking(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        self.db_path = self.temp_path / "test_retrieval.db"
        init_db(self.db_path)
        self.repo = RAGRepository(self.db_path)
        self.validator = ToolValidator(workspace_dir=self.temp_path)
        self.service = RAGService(repository=self.repo, validator=self.validator, auto_sync=False)

        # Ingest test docs
        doc1_path = self.temp_path / "architecture.md"
        doc1_path.write_text(
            "# Architecture\n\nHey Luck utilizes a provider-agnostic AIProviderManager abstraction "
            "with local and cloud fallbacks for deterministic safety.",
            encoding="utf-8",
        )
        self.service.ingest_file(doc1_path)

        doc2_path = self.temp_path / "recipe.txt"
        doc2_path.write_text(
            "Delicious Biryani recipe with basmati rice, saffron, and aromatic Indian spices.",
            encoding="utf-8",
        )
        self.service.ingest_file(doc2_path)

    def tearDown(self) -> None:
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_top_k_retrieval_ranking(self) -> None:
        results = self.service.search("AIProviderManager provider-agnostic", top_k=3)
        self.assertGreaterEqual(len(results), 1)

        top_hit = results[0]
        self.assertEqual(top_hit.document.filename, "architecture.md")
        self.assertIn("AIProviderManager", top_hit.chunk.text)
        self.assertGreater(top_hit.score, 0.2)

    def test_relevance_threshold(self) -> None:
        # High threshold should exclude weak matches
        results = self.service.search("completely irrelevant quantum galaxies astrophysics", relevance_threshold=0.8)
        self.assertEqual(len(results), 0)

    def test_citation_formatting(self) -> None:
        results = self.service.search("Biryani spices saffron", top_k=1)
        self.assertEqual(len(results), 1)

        hit = results[0]
        self.assertIn("Doc: recipe.txt", hit.citation)
        self.assertIn("Chunk #1", hit.citation)

    def test_build_context_with_citations(self) -> None:
        context_block = self.service.build_context("AIProviderManager")
        self.assertIn("RETRIEVED DOCUMENT DATA", context_block)
        self.assertIn("architecture.md", context_block)
        self.assertIn("AIProviderManager", context_block)


if __name__ == "__main__":
    unittest.main()
