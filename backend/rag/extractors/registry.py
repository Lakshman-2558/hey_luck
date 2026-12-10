"""Registry of document text extractors."""

from __future__ import annotations

from pathlib import Path

from backend.core.logging import get_logger
from backend.rag.extractors.base import BaseDocumentExtractor
from backend.rag.extractors.docx_extractor import DocxExtractor
from backend.rag.extractors.pdf_extractor import PdfExtractor
from backend.rag.extractors.text_extractor import TextExtractor
from backend.rag.security import assert_not_sensitive_path, is_sensitive_path

logger = get_logger(__name__)


class DocumentExtractorRegistry:
    """Dispatches document extraction based on file extension."""

    def __init__(self) -> None:
        self._extractors: dict[str, BaseDocumentExtractor] = {}
        self._register_defaults()

    def _register_defaults(self) -> None:
        """Register default standard extractors."""
        self.register_extractor(TextExtractor())
        self.register_extractor(DocxExtractor())
        self.register_extractor(PdfExtractor())

    def register_extractor(self, extractor: BaseDocumentExtractor) -> None:
        """Register an extractor for all its supported extensions."""
        for ext in extractor.supported_extensions:
            norm_ext = ext.lower()
            if not norm_ext.startswith("."):
                norm_ext = f".{norm_ext}"
            self._extractors[norm_ext] = extractor

    def is_supported(self, file_path: Path | str) -> bool:
        """Return True if an extractor is registered for this non-sensitive file."""
        blocked, _ = is_sensitive_path(file_path)
        if blocked:
            return False
        ext = Path(file_path).suffix.lower()
        return ext in self._extractors

    def get_extractor(self, file_path: Path | str) -> BaseDocumentExtractor | None:
        """Lookup extractor for given non-sensitive file path."""
        blocked, _ = is_sensitive_path(file_path)
        if blocked:
            return None
        ext = Path(file_path).suffix.lower()
        return self._extractors.get(ext)

    def extract(self, file_path: Path | str) -> str:
        """Extract text from the specified file using the appropriate extractor."""
        assert_not_sensitive_path(file_path)
        path = Path(file_path)
        extractor = self.get_extractor(path)
        if not extractor:
            raise ValueError(f"No document extractor registered for extension '{path.suffix}' ({path.name})")

        return extractor.extract_text(path)

    @property
    def supported_extensions(self) -> set[str]:
        """Return all supported file extensions."""
        return set(self._extractors.keys())
