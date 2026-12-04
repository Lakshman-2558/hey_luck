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
    """Lists files and directories inside the safe workspace or allowed user folders."""
    validator = _get_validator()
    valid, target_dir, error_msg = validator.validate_path_safe(directory, allow_known_folders=True)
    if not valid or target_dir is None:
        return ToolResult(success=False, tool_name="list_files", error=error_msg, verified=False)

    if not target_dir.exists():
        return ToolResult(
            success=False,
            tool_name="list_files",
            error=f"Directory '{directory}' does not exist.",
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
    """Reads a text file inside safe workspace or allowed user folders."""
    validator = _get_validator()
    valid, file_path, error_msg = validator.validate_path_safe(path, allow_known_folders=True)
    if not valid or file_path is None:
        return ToolResult(success=False, tool_name="read_file", error=error_msg, verified=False)

    if not file_path.exists():
        return ToolResult(
            success=False,
            tool_name="read_file",
            error=f"File '{path}' does not exist.",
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
    """Creates or overwrites a file inside safe workspace or allowed user folders and verifies filesystem state."""
    validator = _get_validator()
    valid, file_path, error_msg = validator.validate_path_safe(path, allow_known_folders=True)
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
            result=f"File '{path}' created successfully.",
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


def create_directory_handler(path: str) -> ToolResult:
    """Creates a directory directly on Desktop, Documents, or workspace and verifies existence."""
    from backend.tools.task_verifier import TaskVerifier

    validator = _get_validator()
    valid, target_dir, error_msg = validator.validate_path_safe(path, allow_known_folders=True)
    if not valid or target_dir is None:
        return ToolResult(success=False, tool_name="create_directory", error=error_msg, verified=False)

    try:
        os.makedirs(target_dir, exist_ok=True)
        v_res = TaskVerifier.verify_directory_exists(str(target_dir), action="create_directory")
        if v_res.verified:
            return ToolResult(
                success=True,
                tool_name="create_directory",
                result=f"Directory '{target_dir}' created successfully and verified.",
                verified=True,
                metadata={"path": str(target_dir), "verified": True},
            )
        else:
            return ToolResult(
                success=False,
                tool_name="create_directory",
                error=f"Directory creation attempted, but directory '{target_dir}' could not be verified on filesystem.",
                verified=False,
                metadata={"path": str(target_dir), "verified": False},
            )
    except Exception as e:
        return ToolResult(
            success=False,
            tool_name="create_directory",
            error=f"Failed to create directory '{path}': {e}",
            verified=False,
        )


def delete_file_handler(path: str) -> ToolResult:
    """Deletes a file inside safe workspace or allowed user folders and verifies file removal."""
    validator = _get_validator()
    valid, file_path, error_msg = validator.validate_path_safe(path, allow_known_folders=True)
    if not valid or file_path is None:
        return ToolResult(success=False, tool_name="delete_file", error=error_msg, verified=False)

    if not file_path.exists():
        return ToolResult(
            success=False,
            tool_name="delete_file",
            error=f"File '{path}' does not exist.",
            verified=False,
        )

    try:
        file_path.unlink()

        # Post-delete filesystem verification
        deletion_verified = not file_path.exists()
        return ToolResult(
            success=deletion_verified,
            tool_name="delete_file",
            result=f"File '{path}' deleted successfully.",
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
    description="List files in safe workspace directory or allowed user folder",
    permission_level=PermissionLevel.READ_ONLY,
    parameters=[
        ToolParameter(
            name="directory",
            type="string",
            description="Directory path relative to workspace or known folder (default: '.')",
            required=False,
            default=".",
        )
    ],
)

READ_FILE_SCHEMA = ToolSchema(
    name="read_file",
    description="Read contents of a file inside workspace or allowed user folder",
    permission_level=PermissionLevel.READ_ONLY,
    parameters=[
        ToolParameter(
            name="path",
            type="string",
            description="Path of file inside workspace or known folder (e.g. 'Desktop/note.txt')",
            required=True,
        )
    ],
)

CREATE_FILE_SCHEMA = ToolSchema(
    name="create_file",
    description="Create or write text content to a file inside workspace or allowed user folder",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="path",
            type="string",
            description="Path of file inside workspace or known folder (e.g. 'Desktop/note.txt')",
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

CREATE_DIRECTORY_SCHEMA = ToolSchema(
    name="create_directory",
    description="Create a directory or folder directly on Desktop, Documents, or workspace and verify existence",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="path",
            type="string",
            description="Directory path to create (e.g. 'Desktop/TestFolder', 'Documents/Reports', or workspace path)",
            required=True,
        )
    ],
)

DELETE_FILE_SCHEMA = ToolSchema(
    name="delete_file",
    description="Delete a file inside workspace or allowed user folder (Requires confirmation)",
    permission_level=PermissionLevel.CONFIRMATION_REQUIRED,
    parameters=[
        ToolParameter(
            name="path",
            type="string",
            description="Path of file inside workspace or known folder",
            required=True,
        )
    ],
)
