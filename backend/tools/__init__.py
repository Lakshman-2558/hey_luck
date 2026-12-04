"""Tool Engine for Hey Luck voice assistant.

Provides schema definitions, tool registry, permission checking, argument validation,
and safe execution of real-world desktop and system tools.
"""

from backend.tools.permission_manager import PermissionDecision, PermissionManager
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import (
    RegisteredTool,
    ToolRegistry,
    ToolRegistryError,
)
from backend.tools.tool_schema import (
    PermissionLevel,
    ToolParameter,
    ToolRequest,
    ToolResult,
    ToolSchema,
)
from backend.tools.tool_validator import ToolValidator, ValidationResult
from backend.tools.custom import (
    CustomTool,
    CustomToolType,
    CustomToolService,
    CustomToolValidator,
    CustomToolStorage,
    SQLiteCustomToolStorage,
    InMemoryCustomToolStorage,
)

__all__ = [
    "PermissionDecision",
    "PermissionLevel",
    "PermissionManager",
    "RegisteredTool",
    "ToolExecutor",
    "ToolParameter",
    "ToolRegistry",
    "ToolRegistryError",
    "ToolRequest",
    "ToolResult",
    "ToolSchema",
    "ToolValidator",
    "ValidationResult",
    "CustomTool",
    "CustomToolType",
    "CustomToolService",
    "CustomToolValidator",
    "CustomToolStorage",
    "SQLiteCustomToolStorage",
    "InMemoryCustomToolStorage",
]

