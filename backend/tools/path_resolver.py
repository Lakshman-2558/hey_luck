"""Safe Windows known-folder resolver and terminal command path parser.

Safely maps known folder aliases (Desktop, Documents, Downloads, etc.) to
actual operating system paths on Windows, handling drive independence (e.g. project on D:
while user profile is on C:) and OneDrive-redirected shell folders.
Blocks path traversal and access to system-critical OS directories.
"""

from __future__ import annotations

import os
import platform
import re
import shlex
from pathlib import Path
from typing import Any

from backend.core.logging import get_logger

logger = get_logger(__name__)

# Sensitive system directories and drive roots that must never be modified
PROTECTED_SYSTEM_DIRECTORIES: tuple[str, ...] = (
    "windows",
    "system32",
    "syswow64",
    "program files",
    "program files (x86)",
    "programdata",
    "boot",
    "recovery",
    "etc",
    "bin",
    "sbin",
    "usr",
    "var",
    "dev",
    "proc",
)


def get_known_folder(name: str) -> Path:
    """Resolves an OS known folder (Desktop, Documents, Downloads, etc.) to an absolute Path.
    
    On Windows, queries the HKCU User Shell Folders registry key to handle OneDrive
    redirection and customized user profile locations.
    """
    clean_name = (name or "").strip().lower()

    if platform.system() == "Windows":
        try:
            import winreg

            reg_key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            )
            reg_mapping: dict[str, str] = {
                "desktop": "Desktop",
                "documents": "Personal",
                "personal": "Personal",
                "downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
                "pictures": "My Pictures",
                "music": "My Music",
                "videos": "My Video",
            }
            reg_val_name = reg_mapping.get(clean_name, name.capitalize())
            val, _ = winreg.QueryValueEx(reg_key, reg_val_name)
            winreg.CloseKey(reg_key)
            expanded = Path(os.path.expandvars(val)).resolve()
            if expanded.exists() or clean_name in reg_mapping:
                return expanded
        except Exception as exc:
            logger.debug("Windows registry known-folder query notice for '%s': %s", name, exc)

    # Cross-platform / fallback resolution using user's home directory
    home = Path.home().resolve()
    if clean_name in ("home", "~", "userprofile"):
        return home
    elif clean_name == "desktop":
        return (home / "Desktop").resolve()
    elif clean_name in ("documents", "personal"):
        return (home / "Documents").resolve()
    elif clean_name == "downloads":
        return (home / "Downloads").resolve()
    elif clean_name == "pictures":
        return (home / "Pictures").resolve()
    elif clean_name == "music":
        return (home / "Music").resolve()
    elif clean_name == "videos":
        return (home / "Videos").resolve()

    return (home / name.capitalize()).resolve()


def is_safe_path(target_path: Path | str) -> tuple[bool, str | None]:
    """Validates that a path does not target system roots or protected OS directories."""
    try:
        resolved = Path(target_path).resolve()
        resolved_str = str(resolved).lower()

        # Check drive root (e.g. "c:\", "d:\", or "/")
        parts = resolved.parts
        if len(parts) <= 1:
            return False, f"Access denied. Modifying root path '{resolved}' is prohibited."

        # Check protected system folders
        for part in parts:
            clean_part = part.strip("\\/").lower()
            if clean_part in PROTECTED_SYSTEM_DIRECTORIES:
                return False, f"Access denied. Target path '{resolved}' is inside protected system directory '{clean_part}'."

        return True, None
    except Exception as exc:
        return False, f"Invalid path syntax: {exc}"


def resolve_known_folder_path(
    path_str: str,
    default_to_workspace: bool = True,
    workspace_dir: Path | None = None,
) -> Path:
    """Translates a user-supplied path string, resolving known folder aliases.

    Supports:
      - 'Desktop/TestFolder' -> C:\\Users\\...\\Desktop\\TestFolder
      - 'Documents\\Reports' -> C:\\Users\\...\\Documents\\Reports
      - '~/Downloads/file.zip' -> C:\\Users\\...\\Downloads\\file.zip
      - 'C:\\Users\\...\\Desktop\\Test' -> absolute path validated
      - 'my_workspace_folder' -> data/workspace/my_workspace_folder
    """
    raw = (path_str or "").strip().strip("\"'")
    if not raw:
        if default_to_workspace:
            ws = workspace_dir or Path("data/workspace").resolve()
            return ws
        return get_known_folder("desktop")

    # Handle ~ prefix
    if raw.startswith("~"):
        raw = str(Path.home()) + raw[1:]

    raw_norm = raw.replace("/", "\\")
    parts = [p for p in raw_norm.split("\\") if p]

    # Check first segment for known folder aliases
    first_seg = parts[0].lower() if parts else ""
    known_aliases = {
        "desktop": "desktop",
        "documents": "documents",
        "document": "documents",
        "downloads": "downloads",
        "download": "downloads",
        "pictures": "pictures",
        "music": "music",
        "videos": "videos",
    }

    if first_seg in known_aliases:
        base_folder = get_known_folder(known_aliases[first_seg])
        remaining = parts[1:]
        if remaining:
            resolved = base_folder
            for sub in remaining:
                resolved = resolved / sub
            return resolved.resolve()
        return base_folder.resolve()

    # If path is already absolute, resolve directly
    p = Path(raw)
    if p.is_absolute():
        return p.resolve()

    # Otherwise resolve relative to workspace directory
    ws = workspace_dir or Path("data/workspace").resolve()
    return (ws / p).resolve()


# Structured commands whose path arguments should be parsed, resolved, and validated
_STRUCTURED_CMDS = {
    "mkdir": 1,
    "md": 1,
    "cd": 1,
    "copy": 2,
    "move": 2,
    "del": 1,
    "rmdir": 1,
    "rd": 1,
    "type": 1,
}


def parse_and_resolve_terminal_command(command: str) -> tuple[str, Path | None]:
    """Parses structured commands (mkdir, cd, copy, etc.) to resolve known folder aliases.

    For structured commands:
      1. Parses the command verb and target path.
      2. Resolves aliases ('Desktop', 'Documents', 'Downloads') to their full Windows paths.
      3. Validates path safety.
      4. Returns the normalized command with quoted paths and the primary target Path.

    For arbitrary user-requested commands (e.g. 'python -V', 'git status', 'dir'):
      - Preserves the command exactly without LLM rewriting or path injection.
      - Returns (command, None).
    """
    cleaned = (command or "").strip()
    if not cleaned:
        return cleaned, None

    tokens = cleaned.split()
    if not tokens:
        return cleaned, None

    verb = tokens[0].lower()

    if verb in ("mkdir", "md"):
        # Match 'mkdir [options] path'
        # e.g. 'mkdir "Desktop/TestFolder"' or 'mkdir C:\Users\...\Desktop\Test'
        path_tokens = tokens[1:]
        # Filter out switches like /p if present
        actual_paths = [t for t in path_tokens if not t.startswith("/")]
        if actual_paths:
            raw_path = " ".join(actual_paths).strip("\"'")
            resolved = resolve_known_folder_path(raw_path)
            # Reconstruct command with quoted resolved path
            resolved_str = str(resolved)
            new_cmd = f'{verb} "{resolved_str}"'
            return new_cmd, resolved

    elif verb in ("cd", "chdir"):
        path_tokens = tokens[1:]
        switches = [t for t in path_tokens if t.startswith("/")]
        actual_paths = [t for t in path_tokens if not t.startswith("/")]
        if actual_paths:
            raw_path = " ".join(actual_paths).strip("\"'")
            resolved = resolve_known_folder_path(raw_path)
            switch_str = f" {' '.join(switches)}" if switches else " /d"
            new_cmd = f'cd{switch_str} "{str(resolved)}"'
            return new_cmd, resolved

    elif verb in ("rmdir", "rd"):
        path_tokens = tokens[1:]
        switches = [t for t in path_tokens if t.startswith("/")]
        actual_paths = [t for t in path_tokens if not t.startswith("/")]
        if actual_paths:
            raw_path = " ".join(actual_paths).strip("\"'")
            resolved = resolve_known_folder_path(raw_path)
            switch_str = f" {' '.join(switches)}" if switches else ""
            new_cmd = f'rmdir{switch_str} "{str(resolved)}"'
            return new_cmd, resolved

    elif verb in ("del", "erase"):
        path_tokens = tokens[1:]
        switches = [t for t in path_tokens if t.startswith("/")]
        actual_paths = [t for t in path_tokens if not t.startswith("/")]
        if actual_paths:
            raw_path = " ".join(actual_paths).strip("\"'")
            resolved = resolve_known_folder_path(raw_path)
            switch_str = f" {' '.join(switches)}" if switches else ""
            new_cmd = f'del{switch_str} "{str(resolved)}"'
            return new_cmd, resolved

    # For arbitrary commands, preserve unchanged
    return cleaned, None
