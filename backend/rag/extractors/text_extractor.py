"""Text extractor for plain text, Markdown, code, JSON, and common text formats."""

from __future__ import annotations

from pathlib import Path

from backend.core.logging import get_logger
from backend.rag.extractors.base import BaseDocumentExtractor

logger = get_logger(__name__)


class TextExtractor(BaseDocumentExtractor):
    """Extracts text from UTF-8 / ASCII / standard text documents."""

    @property
    def supported_extensions(self) -> set[str]:
        return {
            ".txt",
            ".md",
            ".markdown",
            ".py",
            ".json",
            ".csv",
            ".log",
            ".yaml",
            ".yml",
            ".ini",
            ".toml",
            ".rst",
            ".env",
            ".cfg",
        }

    def extract_text(self, file_path: Path | str) -> str:
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {path}")

        # Try common encodings: utf-8, then utf-8 with replacement, then latin-1
        for encoding in ("utf-8", "utf-8-sig", "latin-1", "cp1252"):
            try:
                text = path.read_text(encoding=encoding)
                return text.strip()
            except (UnicodeDecodeError, UnicodeError):
                continue

        # Fallback with ignore errors
        return path.read_text(encoding="utf-8", errors="ignore").strip()
