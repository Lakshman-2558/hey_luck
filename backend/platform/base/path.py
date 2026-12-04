"""Base abstract interface for OS and platform-specific path resolution."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path


class BasePathPlatform(ABC):
    """Abstract interface for mapping known folders and verifying storage sandboxes."""

    @abstractmethod
    def get_known_folder(self, name: str) -> Path:
        """Resolves known folder aliases (Desktop, Documents, Downloads, etc.) to an absolute Path."""
        pass

    @abstractmethod
    def get_temp_directory(self) -> Path:
        """Returns the platform-safe temporary working directory."""
        pass

    @abstractmethod
    def is_path_safe(self, path: Path | str) -> bool:
        """Validates that a path is safe and does not traverse into protected system folders."""
        pass
