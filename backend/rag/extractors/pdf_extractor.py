"""PDF text extractor with optional pypdf/pymupdf fallback and built-in stream parser."""

from __future__ import annotations

import re
import zlib
from pathlib import Path

from backend.core.logging import get_logger
from backend.rag.extractors.base import BaseDocumentExtractor
from backend.rag.security import assert_not_sensitive_path, scan_content_for_secrets

logger = get_logger(__name__)


def _extract_text_from_pdf_stream(data: bytes) -> str:
    """Zero-dependency parser extracting text blocks from PDF streams."""
    extracted_fragments: list[str] = []

    # Find stream ... endstream blocks
    stream_pattern = re.compile(b"stream\r?\n(.*?)\r?\nendstream", re.DOTALL)
    for match in stream_pattern.finditer(data):
        stream_bytes = match.group(1)

        # Decompress if flate-encoded
        decompressed: bytes | None = None
        try:
            decompressed = zlib.decompress(stream_bytes)
        except Exception:
            # Might already be plain text or decompress with -15 wbits
            try:
                decompressed = zlib.decompress(stream_bytes, -15)
            except Exception:
                decompressed = stream_bytes

        if not decompressed:
            continue

        # Look for text inside parenthesis in Tj or TJ operators e.g. (Hello World) Tj
        try:
            text_block = decompressed.decode("latin-1", errors="ignore")
            # Match (text) Tj or [(t1) 20 (t2)] TJ
            # Extracts literal strings inside parentheses
            tj_matches = re.findall(r"\((.*?)\)\s*T[jJ]", text_block)
            if tj_matches:
                for fragment in tj_matches:
                    clean = fragment.replace(r"\(", "(").replace(r"\)", ")").strip()
                    if clean:
                        extracted_fragments.append(clean)
        except Exception:
            continue

    return " ".join(extracted_fragments).strip()


class PdfExtractor(BaseDocumentExtractor):
    """Extracts text from PDF documents using installed libraries or built-in stream decoder."""

    @property
    def supported_extensions(self) -> set[str]:
        return {".pdf"}

    def extract_text(self, file_path: Path | str) -> str:
        assert_not_sensitive_path(file_path)
        path = Path(file_path).resolve()
        assert_not_sensitive_path(path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {path}")

        extracted_text = ""
        # 1. Try pypdf if installed
        try:
            import pypdf
            reader = pypdf.PdfReader(str(path))
            pages_text = []
            for p in reader.pages:
                t = p.extract_text()
                if t and t.strip():
                    pages_text.append(t.strip())
            if pages_text:
                extracted_text = "\n\n".join(pages_text)
        except ImportError:
            pass
        except Exception as e:
            logger.warning("pypdf extraction failed on %s: %s", path, e)

        # 2. Try fitz (PyMuPDF) if installed
        if not extracted_text:
            try:
                import fitz
                doc = fitz.open(str(path))
                pages_text = []
                for page in doc:
                    t = page.get_text()
                    if t and t.strip():
                        pages_text.append(t.strip())
                doc.close()
                if pages_text:
                    extracted_text = "\n\n".join(pages_text)
            except ImportError:
                pass
            except Exception as e:
                logger.warning("fitz extraction failed on %s: %s", path, e)

        # 3. Standard-library stream decoder fallback
        if not extracted_text:
            try:
                raw_bytes = path.read_bytes()
                extracted = _extract_text_from_pdf_stream(raw_bytes)
                if extracted:
                    extracted_text = extracted
            except Exception as e:
                logger.error("Built-in PDF stream extraction failed: %s", e)

        if extracted_text:
            has_secret, secret_reason = scan_content_for_secrets(extracted_text, source_name=path.name)
            if has_secret:
                raise PermissionError(f"Security error: {secret_reason}")
        return extracted_text
