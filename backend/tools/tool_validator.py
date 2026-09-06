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
            raw_path = Path(path_str)
            if raw_path.is_absolute():
                resolved = raw_path.resolve()
            else:
                resolved = (self.workspace_dir / raw_path).resolve()

            # Check directory traversal / sandbox breakout
            if not str(resolved).startswith(str(self.workspace_dir)):
                return (
                    False,
                    None,
                    f"Access denied. Path '{path_str}' is outside the safe workspace boundary.",
                )

            return True, resolved, None
        except Exception as e:
            return False, None, f"Invalid path syntax '{path_str}': {e}"
