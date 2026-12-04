"""Unit tests for TextChunker."""

import unittest

from backend.rag.chunker import TextChunker


class TestTextChunker(unittest.TestCase):
    def test_single_chunk_for_short_text(self) -> None:
        chunker = TextChunker(chunk_size=500, chunk_overlap=100)
        text = "Short summary of Hey Luck architecture."
        chunks = chunker.chunk_text(text, document_id="doc_123")

        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0].id, "doc_123#chunk_0")
        self.assertEqual(chunks[0].text, text)
        self.assertEqual(chunks[0].document_id, "doc_123")
        self.assertEqual(chunks[0].chunk_index, 0)
        self.assertGreater(chunks[0].token_count, 0)

    def test_multi_chunk_with_overlap(self) -> None:
        chunker = TextChunker(chunk_size=100, chunk_overlap=25, min_chunk_length=10)
        # Create text with several sentences
        text = (
            "Sentence one describes the system. "
            "Sentence two explains the planner. "
            "Sentence three details the tool executor. "
            "Sentence four summarizes verification. "
            "Sentence five concludes the pipeline."
        )
        chunks = chunker.chunk_text(text, document_id="doc_456")

        self.assertGreater(len(chunks), 1)

        # Check sequential chunk indices and IDs
        for i, c in enumerate(chunks):
            self.assertEqual(c.chunk_index, i)
            self.assertEqual(c.id, f"doc_456#chunk_{i}")
            self.assertGreater(len(c.text), 10)

    def test_boundary_preservation(self) -> None:
        chunker = TextChunker(chunk_size=120, chunk_overlap=20)
        text = (
            "Paragraph one has some introductory details.\n\n"
            "Paragraph two introduces the core concepts and architecture.\n\n"
            "Paragraph three provides the conclusion."
        )
        chunks = chunker.chunk_text(text, document_id="doc_789")

        self.assertGreaterEqual(len(chunks), 2)
        # First chunk should stop around paragraph boundary rather than cutting a word in half
        self.assertTrue(chunks[0].text.endswith(".") or "\n" in chunks[0].text)

    def test_empty_text_returns_empty_list(self) -> None:
        chunker = TextChunker()
        self.assertEqual(chunker.chunk_text("", document_id="doc_0"), [])
        self.assertEqual(chunker.chunk_text("   \n\t  ", document_id="doc_0"), [])


if __name__ == "__main__":
    unittest.main()
