"""Schema and payload adapters bridging MCP and Hey Luck ToolRegistry/ToolExecutor."""

from __future__ import annotations

import os
import re
from typing import Any

from backend.mcp.models import MCPToolCallResult, MCPToolDefinition
from backend.security.sanitizer import SecretSanitizer
from backend.tools.tool_schema import PermissionLevel, ToolParameter, ToolSchema

_JSON_SCHEMA_TO_HEYLUCK_TYPE = {
    "string": "string",
    "integer": "integer",
    "number": "number",
    "boolean": "boolean",
    "array": "array",
    "object": "object",
}

_ENV_PLACEHOLDER_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def make_mcp_tool_name(server_name: str, mcp_tool_name: str) -> str:
    """Build deterministic namespaced ToolRegistry identifier: mcp__<server>__<tool>."""
    clean_server = re.sub(r"[^a-zA-Z0-9_-]", "_", server_name.strip())
    clean_tool = re.sub(r"[^a-zA-Z0-9_-]", "_", mcp_tool_name.strip())
    return f"mcp__{clean_server}__{clean_tool}"


def _resolve_schema_type(raw_type: Any) -> str:
    """Normalize JSON Schema type field (including nullable union arrays) to ToolParameter type."""
    if isinstance(raw_type, list):
        non_null = [str(t).lower() for t in raw_type if str(t).lower() != "null"]
        raw_type = non_null[0] if non_null else "string"
    if not isinstance(raw_type, str):
        return "string"
    return _JSON_SCHEMA_TO_HEYLUCK_TYPE.get(raw_type.strip().lower(), "string")


def mcp_tool_to_heyluck_schema(
    server_name: str,
    tool_def: MCPToolDefinition,
    permission_level: PermissionLevel = PermissionLevel.CONFIRMATION_REQUIRED,
) -> ToolSchema:
    """Convert an MCP Tool definition into a Hey Luck ToolSchema."""
    input_schema = tool_def.inputSchema if isinstance(tool_def.inputSchema, dict) else {}
    properties = input_schema.get("properties")
    if not isinstance(properties, dict):
        properties = {}

    raw_required = input_schema.get("required")
    required_set = set(raw_required) if isinstance(raw_required, list) else set()

    parameters: list[ToolParameter] = []
    for param_name, prop_spec in properties.items():
        if not isinstance(param_name, str) or not param_name.strip():
            continue
        spec = prop_spec if isinstance(prop_spec, dict) else {}
        param_type = _resolve_schema_type(spec.get("type"))
        desc = str(spec.get("description") or f"Parameter '{param_name}' for MCP tool '{tool_def.name}'.").strip()
        allowed = spec.get("enum")
        allowed_values = list(allowed) if isinstance(allowed, list) and allowed else None
        parameters.append(
            ToolParameter(
                name=param_name.strip(),
                type=param_type,
                description=desc,
                required=param_name in required_set,
                default=spec.get("default"),
                allowed_values=allowed_values,
            )
        )

    description = (tool_def.description or "").strip()
    if not description:
        description = f"External MCP tool '{tool_def.name}' from server '{server_name}'."
    else:
        description = f"[MCP:{server_name}] {description}"

    return ToolSchema(
        name=make_mcp_tool_name(server_name, tool_def.name),
        description=description,
        parameters=parameters,
        permission_level=permission_level,
    )


def heyluck_schema_to_mcp_tool(schema: ToolSchema) -> dict[str, Any]:
    """Convert a Hey Luck ToolSchema into an MCP tools/list Tool descriptor."""
    openai_decl = schema.to_openai_declaration()
    fn = openai_decl.get("function", {})
    input_schema = fn.get("parameters") or {
        "type": "object",
        "properties": {},
        "required": [],
    }

    annotations = {
        "readOnlyHint": schema.permission_level == PermissionLevel.READ_ONLY,
        "destructiveHint": schema.permission_level in (
            PermissionLevel.CONFIRMATION_REQUIRED,
            PermissionLevel.HIGH_RISK,
        ),
        "idempotentHint": schema.permission_level == PermissionLevel.READ_ONLY,
        "openWorldHint": False,
    }

    return {
        "name": schema.name,
        "description": schema.description,
        "inputSchema": input_schema,
        "annotations": annotations,
    }


def extract_mcp_result_payload(result: MCPToolCallResult) -> tuple[bool, Any, str | None]:
    """Normalize MCPToolCallResult into (success, sanitized_payload, error_message)."""
    text_parts: list[str] = []
    extra_parts: list[dict[str, Any]] = []

    for item in result.content:
        if not isinstance(item, dict):
            continue
        item_type = str(item.get("type") or "").lower()
        if item_type == "text" and "text" in item:
            text_parts.append(SecretSanitizer.sanitize_text(str(item["text"])))
        else:
            extra_parts.append(SecretSanitizer.sanitize_dict(item))

    if result.structuredContent is not None:
        payload: Any = SecretSanitizer.sanitize_dict(result.structuredContent)
        if text_parts and isinstance(payload, dict) and "text" not in payload:
            payload = {**payload, "text": "\n".join(text_parts)}
    elif extra_parts and not text_parts:
        payload = extra_parts[0] if len(extra_parts) == 1 else extra_parts
    elif text_parts:
        combined = "\n".join(text_parts)
        payload = combined if not extra_parts else {"text": combined, "items": extra_parts}
    else:
        payload = None

    if result.isError:
        err_msg = "\n".join(text_parts).strip() if text_parts else "External MCP tool returned an error."
        return False, payload, err_msg

    return True, payload, None


def resolve_env_placeholders(mapping: dict[str, str]) -> dict[str, str]:
    """Resolve ${ENV_VAR} placeholders using process environment without mutating input dict."""
    resolved: dict[str, str] = {}
    for key, val in mapping.items():
        text = str(val)

        def _replace(match: re.Match[str]) -> str:
            var_name = match.group(1)
            return os.environ.get(var_name, "")

        resolved[key] = _ENV_PLACEHOLDER_RE.sub(_replace, text)
    return resolved
