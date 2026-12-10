"""Structured tool schema models for tool definition, request, result, and permissions."""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class PermissionLevel(str, Enum):
    """Classification of tool risk for security enforcement."""

    READ_ONLY = "READ_ONLY"
    LOW_RISK = "LOW_RISK"
    CONFIRMATION_REQUIRED = "CONFIRMATION_REQUIRED"
    HIGH_RISK = "HIGH_RISK"


class ToolParameter(BaseModel):
    """Specification of a single parameter required by a tool."""

    name: str = Field(..., min_length=1, description="Parameter identifier name")
    type: str = Field(
        default="string",
        description="Data type (string, integer, number, boolean, array, object)",
    )
    description: str = Field(..., description="Human-readable description for LLM context")
    required: bool = Field(default=True, description="Whether this parameter is mandatory")
    default: Any | None = Field(default=None, description="Default value if parameter is omitted")
    allowed_values: list[Any] | None = Field(
        default=None, description="Optional enum list of permitted parameter values"
    )


class ToolSchema(BaseModel):
    """Formal interface definition of an executable tool."""

    name: str = Field(..., min_length=1, description="Unique function name")
    description: str = Field(..., min_length=1, description="Tool capability description")
    parameters: list[ToolParameter] = Field(
        default_factory=list, description="List of parameters accepted by the tool"
    )
    permission_level: PermissionLevel = Field(
        default=PermissionLevel.LOW_RISK, description="Associated risk classification"
    )

    def to_gemini_declaration(self) -> dict[str, Any]:
        """Converts internal schema to Google Gemini API Function Declaration schema format."""
        properties: dict[str, Any] = {}
        required: list[str] = []

        type_map = {
            "string": "STRING",
            "integer": "INTEGER",
            "number": "NUMBER",
            "boolean": "BOOLEAN",
            "array": "ARRAY",
            "object": "OBJECT",
        }

        for param in self.parameters:
            param_type = type_map.get(param.type.lower(), "STRING")
            param_dict: dict[str, Any] = {
                "type": param_type,
                "description": param.description,
            }
            if param_type == "ARRAY":
                item_t = type_map.get((getattr(param, "items_type", "string") or "string").lower(), "STRING")
                param_dict["items"] = {"type": item_t}
            if param.allowed_values:
                param_dict["enum"] = [str(v) for v in param.allowed_values]
            properties[param.name] = param_dict
            if param.required:
                required.append(param.name)

        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "OBJECT",
                "properties": properties,
                "required": required,
            },
        }

    def to_openai_declaration(self) -> dict[str, Any]:
        """Convert internal schema to OpenAI/Ollama lowercase function-calling JSON schema."""
        properties: dict[str, Any] = {}
        required: list[str] = []

        type_map = {
            "string": "string",
            "integer": "integer",
            "number": "number",
            "boolean": "boolean",
            "array": "array",
            "object": "object",
        }

        for param in self.parameters:
            param_type = type_map.get(param.type.lower(), "string")
            param_dict: dict[str, Any] = {
                "type": param_type,
                "description": param.description,
            }
            if param_type == "array":
                item_t = type_map.get((getattr(param, "items_type", "string") or "string").lower(), "string")
                param_dict["items"] = {"type": item_t}
            if param.allowed_values:
                param_dict["enum"] = [str(v) for v in param.allowed_values]
            properties[param.name] = param_dict
            if param.required:
                required.append(param.name)

        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                },
            },
        }


def _lowercase_json_schema_types(node: Any) -> Any:
    """Recursively convert Gemini uppercase JSON schema types (OBJECT/STRING) to standard JSON Schema lowercase."""
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        for k, v in node.items():
            if k == "type" and isinstance(v, str):
                out[k] = v.lower()
            else:
                out[k] = _lowercase_json_schema_types(v)
        return out
    if isinstance(node, list):
        return [_lowercase_json_schema_types(item) for item in node]
    return node


def normalize_tools_for_openai(tools: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Convert Gemini-style or OpenAI-style tool declarations into standard OpenAI/Ollama schema."""
    if not tools:
        return []

    normalized: list[dict[str, Any]] = []
    for item in tools:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "function" and isinstance(item.get("function"), dict):
            fn = dict(item["function"])
            if "parameters" in fn:
                fn["parameters"] = _lowercase_json_schema_types(fn["parameters"])
            normalized.append({"type": "function", "function": fn})
        elif "name" in item:
            params = _lowercase_json_schema_types(
                item.get("parameters") or {"type": "object", "properties": {}, "required": []}
            )
            normalized.append({
                "type": "function",
                "function": {
                    "name": item["name"],
                    "description": item.get("description", ""),
                    "parameters": params,
                },
            })
    return normalized


class ToolRequest(BaseModel):
    """Payload sent when requesting a tool invocation."""

    tool_name: str = Field(..., min_length=1, description="Target tool name to execute")
    arguments: dict[str, Any] = Field(
        default_factory=dict, description="Key-value arguments generated by LLM"
    )
    request_id: str | None = Field(
        default=None, description="Optional correlation ID for tracing execution"
    )


class ToolResult(BaseModel):
    """Structured response produced after tool validation or execution."""

    success: bool = Field(..., description="Whether tool execution succeeded")
    tool_name: str = Field(..., min_length=1, description="Name of executed tool")
    result: Any | None = Field(default=None, description="Return payload on success")
    error: str | None = Field(default=None, description="Error message on failure")
    verified: bool = Field(default=False, description="Whether real-world operation outcome was explicitly verified")
    execution_time_ms: float = Field(default=0.0, ge=0.0, description="Time taken in milliseconds")
    metadata: dict[str, Any] = Field(
        default_factory=dict, description="Additional debug or contextual metrics"
    )
