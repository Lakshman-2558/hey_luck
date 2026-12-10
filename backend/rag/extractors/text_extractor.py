"""Text extractor for plain text, Markdown, code, JSON, and common text formats."""

from __future__ import annotations

from pathlib import Path

from backend.core.logging import get_logger
from backend.rag.extractors.base import BaseDocumentExtractor
from backend.rag.security import assert_not_sensitive_path, scan_content_for_secrets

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
        }

    def extract_text(self, file_path: Path | str) -> str:
        assert_not_sensitive_path(file_path)
        path = Path(file_path).resolve()
        assert_not_sensitive_path(path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {path}")

        extracted: str | None = None
        # Try common encodings: utf-8, then utf-8 with replacement, then latin-1
        for encoding in ("utf-8", "utf-8-sig", "latin-1", "cp1252"):
            try:
                text = path.read_text(encoding=encoding)
                extracted = text.strip()
                break
            except (UnicodeDecodeError, UnicodeError):
                continue

        if extracted is None:
            # Fallback with ignore errors
            extracted = path.read_text(encoding="utf-8", errors="ignore").strip()

        has_secret, secret_reason = scan_content_for_secrets(extracted, source_name=path.name)
        if has_secret:
            raise PermissionError(f"Security error: {secret_reason}")
        return extracted
