"""Abstract base class for document text extractors."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path


class BaseDocumentExtractor(ABC):
    """Interface for extracting text from a specific document file format."""

    @property
    @abstractmethod
    def supported_extensions(self) -> set[str]:
        """Set of lower-case file extensions handled (e.g. {'.txt', '.md'})."""
        ...

    @abstractmethod
    def extract_text(self, file_path: Path | str) -> str:
        """Extract clean text content from the file.

        Raises:
            FileNotFoundError if file doesn't exist.
            ValueError if file is unreadable or malformed.
        """
        ...
