"""Tool Validator for parameter type checking, allowlist enforcement, and path sandboxing."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from backend.tools.tool_schema import ToolSchema


class ValidationResult:
    """Outcome of tool parameter validation."""

    def __init__(self, valid: bool, error: str | None = None) -> None:
        self.valid = valid
        self.error = error


class ToolValidator:
    """Validates tool arguments against their declared ToolSchema and workspace boundaries."""

    def __init__(self, workspace_dir: str | Path | None = None) -> None:
        if workspace_dir is None:
            workspace_dir = Path("data/workspace").resolve()
        else:
            workspace_dir = Path(workspace_dir).resolve()

        self.workspace_dir = workspace_dir
        self.workspace_dir.mkdir(parents=True, exist_ok=True)

    def validate(self, schema: ToolSchema, arguments: dict[str, Any]) -> ValidationResult:
        """Validates arguments against schema parameters and type constraints."""
        # 1. Required parameters check
        for param in schema.parameters:
            if param.required and param.name not in arguments:
                return ValidationResult(
                    valid=False,
                    error=f"Missing required parameter '{param.name}' for tool '{schema.name}'.",
                )

        # 2. Type & allowed values check
        for param in schema.parameters:
            if param.name not in arguments:
                continue

            val = arguments[param.name]

            # Allowed values check
            if param.allowed_values is not None:
                if val not in param.allowed_values and str(val) not in [
                    str(v) for v in param.allowed_values
                ]:
                    return ValidationResult(
                        valid=False,
                        error=(
                            f"Value '{val}' for parameter '{param.name}' is not in allowed list: "
                            f"{param.allowed_values}."
                        ),
                    )

            # Type check
            expected_type = param.type.lower()
            if expected_type == "string" and not isinstance(val, str):
                return ValidationResult(
                    valid=False,
                    error=f"Parameter '{param.name}' must be a string, got {type(val).__name__}.",
                )
            elif expected_type == "integer" and (
                not isinstance(val, int) or isinstance(val, bool)
            ):
                return ValidationResult(
                    valid=False,
                    error=f"Parameter '{param.name}' must be an integer, got {type(val).__name__}.",
                )
            elif expected_type == "number" and not isinstance(val, (int, float)):
                return ValidationResult(
                    valid=False,
                    error=f"Parameter '{param.name}' must be a number, got {type(val).__name__}.",
                )
            elif expected_type == "boolean" and not isinstance(val, bool):
                return ValidationResult(
                    valid=False,
                    error=f"Parameter '{param.name}' must be a boolean, got {type(val).__name__}.",
                )
            elif expected_type == "array" and not isinstance(val, list):
                return ValidationResult(
                    valid=False,
                    error=f"Parameter '{param.name}' must be a list, got {type(val).__name__}.",
                )
            elif expected_type == "object" and not isinstance(val, dict):
                return ValidationResult(
                    valid=False,
                    error=f"Parameter '{param.name}' must be a dict, got {type(val).__name__}.",
                )

        return ValidationResult(valid=True)

    def validate_path_in_workspace(self, path_str: str) -> tuple[bool, Path | None, str | None]:
        """Validates that a file/dir path resides strictly within the safe workspace directory."""
        try:
            raw_str = str(path_str or "").strip()
            if not raw_str or "\x00" in raw_str:
                return False, None, "Invalid empty or null-byte path."

            raw_path = Path(raw_str)
            ws_root = self.workspace_dir.resolve()
            candidate = raw_path if raw_path.is_absolute() else (ws_root / raw_path)

            # Reject symlinks / reparse escapes before and after resolution
            if candidate.is_symlink() or os.path.islink(candidate):
                return (
                    False,
                    None,
                    f"Access denied. Symbolic link '{path_str}' is not permitted inside workspace.",
                )

            resolved = candidate.resolve()

            # Check directory traversal / sandbox breakout cleanly using relative_to (no prefix collision)
            try:
                resolved.relative_to(ws_root)
            except ValueError:
                return (
                    False,
                    None,
                    f"Access denied. Path '{path_str}' is outside the safe workspace boundary.",
                )

            return True, resolved, None
        except Exception as e:
            return False, None, f"Invalid path syntax '{path_str}': {e}"

    def validate_path_safe(
        self, path_str: str, allow_known_folders: bool = True
    ) -> tuple[bool, Path | None, str | None]:
        """Validates a path ensuring it is safe, resolving known folders (Desktop, Documents, etc.) when allowed."""
        from backend.tools.path_resolver import (
            get_known_folder,
            is_safe_path,
            resolve_known_folder_path,
        )

        try:
            if not allow_known_folders:
                return self.validate_path_in_workspace(path_str)

            resolved = resolve_known_folder_path(
                path_str, default_to_workspace=True, workspace_dir=self.workspace_dir
            )

            # Check directory traversal breakout out of workspace
            if ".." in Path(path_str).parts and not str(resolved).lower().startswith(str(self.workspace_dir).lower()):
                return (
                    False,
                    None,
                    f"Access denied. Path '{path_str}' is outside the safe workspace boundary.",
                )

            # Check system directory / root restrictions
            safe, err = is_safe_path(resolved)
            if not safe:
                return False, None, err

            # Check that resolved path is inside workspace OR inside user home/known folders
            home = Path.home().resolve()
            is_in_ws = str(resolved).lower().startswith(str(self.workspace_dir).lower())
            is_in_home = str(resolved).lower().startswith(str(home).lower())

            # Also check OneDrive or user shell folders if on Windows
            desktop = get_known_folder("desktop")
            docs = get_known_folder("documents")
            downloads = get_known_folder("downloads")
            is_in_known = (
                str(resolved).lower().startswith(str(desktop).lower())
                or str(resolved).lower().startswith(str(docs).lower())
                or str(resolved).lower().startswith(str(downloads).lower())
            )

            if not (is_in_ws or is_in_home or is_in_known):
                return (
                    False,
                    None,
                    f"Access denied. Path '{path_str}' is outside permitted user and workspace directories.",
                )

            return True, resolved, None
        except Exception as e:
            return False, None, f"Invalid path syntax '{path_str}': {e}"
