"""Built-in File Tools for workspace sandboxed file management."""

from __future__ import annotations

import os
from pathlib import Path

from backend.tools.tool_schema import (
    PermissionLevel,
    ToolParameter,
    ToolResult,
    ToolSchema,
)
from backend.tools.tool_validator import ToolValidator


def _get_validator() -> ToolValidator:
    return ToolValidator()


def list_files_handler(directory: str = ".") -> ToolResult:
    """Lists files and directories inside the safe workspace."""
    validator = _get_validator()
    valid, target_dir, error_msg = validator.validate_path_in_workspace(directory)
    if not valid or target_dir is None:
        return ToolResult(success=False, tool_name="list_files", error=error_msg, verified=False)

    if not target_dir.exists():
        return ToolResult(
            success=False,
            tool_name="list_files",
            error=f"Directory '{directory}' does not exist in workspace.",
            verified=False,
        )

    if not target_dir.is_dir():
        return ToolResult(
            success=False,
            tool_name="list_files",
            error=f"Path '{directory}' is not a directory.",
            verified=False,
        )

    try:
        items = []
        for entry in os.scandir(target_dir):
            items.append({
                "name": entry.name,
                "is_dir": entry.is_dir(),
                "size_bytes": entry.stat().st_size if entry.is_file() else 0,
            })
        return ToolResult(
            success=True,
            tool_name="list_files",
            result=items,
            verified=True,
            metadata={"directory": str(target_dir)},
        )
    except Exception as e:
        return ToolResult(
            success=False,
            tool_name="list_files",
            error=f"Failed to list directory contents: {e}",
            verified=False,
        )


def read_file_handler(path: str) -> ToolResult:
    """Reads a text file inside the safe workspace."""
    validator = _get_validator()
    valid, file_path, error_msg = validator.validate_path_in_workspace(path)
    if not valid or file_path is None:
        return ToolResult(success=False, tool_name="read_file", error=error_msg, verified=False)

    if not file_path.exists():
        return ToolResult(
            success=False,
            tool_name="read_file",
            error=f"File '{path}' does not exist in workspace.",
            verified=False,
        )

    if not file_path.is_file():
        return ToolResult(
            success=False,
            tool_name="read_file",
            error=f"Path '{path}' is a directory, not a file.",
            verified=False,
        )

    try:
        content = file_path.read_text(encoding="utf-8")
        return ToolResult(
            success=True,
            tool_name="read_file",
            result=content,
            verified=True,
            metadata={"path": str(file_path), "size_bytes": len(content)},
        )
    except Exception as e:
        return ToolResult(
            success=False,
            tool_name="read_file",
            error=f"Failed to read file '{path}': {e}",
            verified=False,
        )


def create_file_handler(path: str, content: str = "") -> ToolResult:
    """Creates or overwrites a file inside the safe workspace and verifies filesystem state."""
    validator = _get_validator()
    valid, file_path, error_msg = validator.validate_path_in_workspace(path)
    if not valid or file_path is None:
        return ToolResult(success=False, tool_name="create_file", error=error_msg, verified=False)

    try:
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content, encoding="utf-8")

        # Post-write filesystem verification
        file_verified = file_path.exists() and (file_path.read_text(encoding="utf-8") == content)
        return ToolResult(
            success=file_verified,
            tool_name="create_file",
            result=f"File '{path}' created successfully in workspace.",
            verified=file_verified,
            metadata={"path": str(file_path), "verified": file_verified},
        )
    except Exception as e:
        return ToolResult(
            success=False,
            tool_name="create_file",
            error=f"Failed to create file '{path}': {e}",
            verified=False,
        )


def delete_file_handler(path: str) -> ToolResult:
    """Deletes a file inside the safe workspace and verifies file removal."""
    validator = _get_validator()
    valid, file_path, error_msg = validator.validate_path_in_workspace(path)
    if not valid or file_path is None:
        return ToolResult(success=False, tool_name="delete_file", error=error_msg, verified=False)

    if not file_path.exists():
        return ToolResult(
            success=False,
            tool_name="delete_file",
            error=f"File '{path}' does not exist in workspace.",
            verified=False,
        )

    try:
        file_path.unlink()

        # Post-delete filesystem verification
        deletion_verified = not file_path.exists()
        return ToolResult(
            success=deletion_verified,
            tool_name="delete_file",
            result=f"File '{path}' deleted successfully from workspace.",
            verified=deletion_verified,
        )
    except Exception as e:
        return ToolResult(
            success=False,
            tool_name="delete_file",
            error=f"Failed to delete file '{path}': {e}",
            verified=False,
        )


LIST_FILES_SCHEMA = ToolSchema(
    name="list_files",
    description="List files in safe workspace directory",
    permission_level=PermissionLevel.READ_ONLY,
    parameters=[
        ToolParameter(
            name="directory",
            type="string",
            description="Directory path relative to workspace root (default: '.')",
            required=False,
            default=".",
        )
    ],
)

READ_FILE_SCHEMA = ToolSchema(
    name="read_file",
    description="Read contents of a file inside workspace",
    permission_level=PermissionLevel.READ_ONLY,
    parameters=[
        ToolParameter(
            name="path",
            type="string",
            description="Relative path of file inside workspace",
            required=True,
        )
    ],
)

CREATE_FILE_SCHEMA = ToolSchema(
    name="create_file",
    description="Create or write text content to a file inside workspace",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="path",
            type="string",
            description="Relative path of file inside workspace",
            required=True,
        ),
        ToolParameter(
            name="content",
            type="string",
            description="Text content to write into file",
            required=False,
            default="",
        ),
    ],
)

DELETE_FILE_SCHEMA = ToolSchema(
    name="delete_file",
    description="Delete a file inside workspace (Requires confirmation)",
    permission_level=PermissionLevel.CONFIRMATION_REQUIRED,
    parameters=[
        ToolParameter(
            name="path",
            type="string",
            description="Relative path of file inside workspace",
            required=True,
        )
    ],
)
