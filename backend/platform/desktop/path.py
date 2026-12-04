"""Desktop path platform adapter wrapping path_resolver and Windows registry resolution."""

from __future__ import annotations

import tempfile
from pathlib import Path
from backend.platform.base.path import BasePathPlatform
from backend.tools.path_resolver import get_known_folder, is_safe_path


class DesktopPathPlatform(BasePathPlatform):
    """Desktop implementation using OS user profile, registry known-folders, and security rules."""

    def get_known_folder(self, name: str) -> Path:
        """Resolves known folder (Desktop, Documents, Downloads, etc.)."""
        return get_known_folder(name)

    def get_temp_directory(self) -> Path:
        """Returns system temp directory."""
        return Path(tempfile.gettempdir()).resolve()

    def is_path_safe(self, path: Path | str) -> bool:
        """Validates that path does not traverse into protected OS roots."""
        is_safe, _ = is_safe_path(path)
        return bool(is_safe)
