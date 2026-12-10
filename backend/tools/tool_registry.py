"""Tool Registry for registering, discovering, and looking up executable tools."""

from __future__ import annotations

from typing import Any, Callable

from backend.tools.tool_schema import ToolResult, ToolSchema


class ToolRegistryError(Exception):
    """Raised when tool registration, lookup, or validation fails."""

    pass


class RegisteredTool:
    """Encapsulates a ToolSchema alongside its Python handler function."""

    def __init__(self, schema: ToolSchema, handler: Callable[..., ToolResult]) -> None:
        self.schema = schema
        self.handler = handler


class ToolRegistry:
    """Central repository for discovering, registering, and retrieving tools.

    Does NOT contain tool implementation logic. Only manages registrations.
    """

    def __init__(self) -> None:
        self._tools: dict[str, RegisteredTool] = {}

    def register(
        self, schema: ToolSchema, handler: Callable[..., ToolResult], allow_override: bool = False
    ) -> None:
        """Registers a new tool handler with its associated schema."""
        if not allow_override and schema.name in self._tools:
            raise ToolRegistryError(f"Tool '{schema.name}' is already registered.")
        self._tools[schema.name] = RegisteredTool(schema=schema, handler=handler)

    def get(self, name: str) -> RegisteredTool:
        """Retrieves a registered tool by name."""
        if name not in self._tools:
            raise ToolRegistryError(f"Tool '{name}' is not registered.")
        return self._tools[name]

    def has_tool(self, name: str) -> bool:
        """Checks if a tool name is registered."""
        return name in self._tools

    def list_tools(self) -> list[str]:
        """Returns list of registered tool names."""
        return list(self._tools.keys())

    def list_schemas(self) -> list[ToolSchema]:
        """Returns list of all registered tool schemas."""
        return [t.schema for t in self._tools.values()]

    def get_gemini_declarations(self) -> list[dict[str, Any]]:
        """Generates list of Gemini API function declarations for all registered tools."""
        return [t.schema.to_gemini_declaration() for t in self._tools.values()]

    def get_openai_declarations(self) -> list[dict[str, Any]]:
        """Generate OpenAI/Ollama-compatible function tool declarations for all registered tools."""
        return [t.schema.to_openai_declaration() for t in self._tools.values()]

    def get_declarations_for_provider(self, schema_format: str = "gemini") -> list[dict[str, Any]]:
        """Return tool declarations formatted for the requested provider schema ('gemini' or 'openai')."""
        fmt = (schema_format or "gemini").strip().lower()
        if fmt == "openai":
            return self.get_openai_declarations()
        return self.get_gemini_declarations()

    def unregister(self, name: str) -> None:
        """Removes a tool from the registry if present."""
        if name in self._tools:
            del self._tools[name]

    def clear(self) -> None:
        """Clears all registered tools."""
        self._tools.clear()
