"""Unit tests for RAG document text extractors."""

import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

from backend.rag.extractors.docx_extractor import DocxExtractor
from backend.rag.extractors.pdf_extractor import PdfExtractor
from backend.rag.extractors.registry import DocumentExtractorRegistry
from backend.rag.extractors.text_extractor import TextExtractor


class TestExtractors(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        self.registry = DocumentExtractorRegistry()

    def tearDown(self) -> None:
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_text_extractor_formats(self) -> None:
        # .txt
        txt_file = self.temp_path / "notes.txt"
        txt_file.write_text("Meeting notes: finish Phase 2 RAG implementation.", encoding="utf-8")
        extracted_txt = self.registry.extract(txt_file)
        self.assertIn("Meeting notes", extracted_txt)

        # .md
        md_file = self.temp_path / "README.md"
        md_file.write_text("# Project Hey Luck\n\nVoice AI Assistant.", encoding="utf-8")
        extracted_md = self.registry.extract(md_file)
        self.assertIn("Project Hey Luck", extracted_md)

        # .py
        py_file = self.temp_path / "script.py"
        py_file.write_text("def hello():\n    return 'world'", encoding="utf-8")
        extracted_py = self.registry.extract(py_file)
        self.assertIn("def hello():", extracted_py)

        # .json
        json_file = self.temp_path / "config.json"
        json_file.write_text('{"name": "Hey Luck", "version": "2.0"}', encoding="utf-8")
        extracted_json = self.registry.extract(json_file)
        self.assertIn('"Hey Luck"', extracted_json)

    def test_docx_extractor(self) -> None:
        docx_file = self.temp_path / "sample.docx"

        # Create a valid minimal docx zip archive containing word/document.xml
        word_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
        <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
            <w:body>
                <w:p>
                    <w:r>
                        <w:t>Hello from Hey Luck Word Document!</w:t>
                    </w:r>
                </w:p>
                <w:p>
                    <w:r>
                        <w:t>Second paragraph discussing architecture.</w:t>
                    </w:r>
                </w:p>
            </w:body>
        </w:document>"""

        with zipfile.ZipFile(docx_file, "w") as zf:
            zf.writestr("word/document.xml", word_xml)

        extractor = DocxExtractor()
        extracted = extractor.extract_text(docx_file)

        self.assertIn("Hello from Hey Luck Word Document!", extracted)
        self.assertIn("Second paragraph discussing architecture.", extracted)

        # Registry test
        reg_extracted = self.registry.extract(docx_file)
        self.assertEqual(reg_extracted, extracted)

    def test_pdf_stream_extractor(self) -> None:
        pdf_file = self.temp_path / "sample.pdf"

        # Construct a minimal single-page PDF containing a compressed text stream
        stream_content = b"BT\n/F1 12 Tf\n(Hey Luck Autonomous Agent) Tj\nET"
        compressed_stream = zlib.compress(stream_content)

        pdf_bytes = (
            b"%PDF-1.4\n"
            b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
            b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>\nendobj\n"
            b"4 0 obj\n<< /Length " + str(len(compressed_stream)).encode() + b" /Filter /FlateDecode >>\nstream\n"
            + compressed_stream +
            b"\nendstream\nendobj\nxref\n0 5\n0000000000 65535 f\n"
            b"trailer\n<< /Root 1 0 R /Size 5 >>\nstartxref\n99\n%%EOF"
        )
        pdf_file.write_bytes(pdf_bytes)

        extractor = PdfExtractor()
        extracted = extractor.extract_text(pdf_file)
        self.assertIn("Hey Luck Autonomous Agent", extracted)

    def test_unsupported_file_format(self) -> None:
        fake_bin = self.temp_path / "data.bin"
        fake_bin.write_bytes(b"\x00\x01\x02")
        self.assertFalse(self.registry.is_supported(fake_bin))
        with self.assertRaises(ValueError):
            self.registry.extract(fake_bin)


if __name__ == "__main__":
    unittest.main()
