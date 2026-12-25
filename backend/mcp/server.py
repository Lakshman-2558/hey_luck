"""Hey Luck MCP Server exposing ToolRegistry & ToolExecutor over JSON-RPC 2.0.

All tool executions route strictly through ToolExecutor and PermissionManager so
external MCP clients never bypass Hey Luck security, BLACKOUT, or confirmation gates.
"""

from __future__ import annotations

from typing import Any

from backend.core.logging import get_logger
from backend.mcp.adapter import heyluck_schema_to_mcp_tool
from backend.mcp.models import MCP_PROTOCOL_VERSION, SUPPORTED_MCP_PROTOCOL_VERSIONS
from backend.security.manager import get_security_manager
from backend.security.sanitizer import SecretSanitizer
from backend.security.types import AuthContext
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import ToolRequest

logger = get_logger(__name__)

_JSONRPC_PARSE_ERROR = -32700
_JSONRPC_INVALID_REQUEST = -32600
_JSONRPC_METHOD_NOT_FOUND = -32601
_JSONRPC_INVALID_PARAMS = -32602
_JSONRPC_INTERNAL_ERROR = -32603


class HeyLuckMCPServer:
    """Stateless JSON-RPC 2.0 MCP server backed by Hey Luck's ToolRegistry and ToolExecutor."""

    def __init__(
        self,
        registry: ToolRegistry,
        executor: ToolExecutor,
        *,
        include_proxied_mcp_tools: bool = False,
        server_name: str = "hey-luck",
        server_version: str = "0.2.0",
    ) -> None:
        self._registry = registry
        self._executor = executor
        self._include_proxied = include_proxied_mcp_tools
        self._server_name = server_name
        self._server_version = server_version

    @staticmethod
    def _ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    @staticmethod
    def _error(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
        err: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        return {"jsonrpc": "2.0", "id": req_id, "error": err}

    def handle_message(
        self,
        payload: Any,
        *,
        auth_context: AuthContext | None = None,
        confirmed: bool = False,
    ) -> dict[str, Any] | None:
        """Process one JSON-RPC 2.0 MCP message. Returns None for notifications."""
        if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
            req_id = payload.get("id") if isinstance(payload, dict) else None
            return self._error(req_id, _JSONRPC_INVALID_REQUEST, "Invalid JSON-RPC 2.0 request.")

        method = payload.get("method")
        req_id = payload.get("id")
        is_notification = "id" not in payload
        params = payload.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            if is_notification:
                return None
            return self._error(req_id, _JSONRPC_INVALID_PARAMS, "JSON-RPC 'params' must be an object.")

        if not isinstance(method, str) or not method.strip():
            if is_notification:
                return None
            return self._error(req_id, _JSONRPC_INVALID_REQUEST, "Missing JSON-RPC 'method'.")

        # Notifications do not produce a response body
        if method == "notifications/initialized" or is_notification:
            return None

        try:
            if method == "initialize":
                return self._handle_initialize(req_id, params)
            if method == "ping":
                return self._ok(req_id, {})
            if method == "tools/list":
                return self._handle_tools_list(req_id)
            if method == "tools/call":
                return self._handle_tools_call(
                    req_id,
                    params,
                    auth_context=auth_context,
                    confirmed=confirmed,
                )
            return self._error(req_id, _JSONRPC_METHOD_NOT_FOUND, f"Method '{method}' not found.")
        except Exception as exc:
            logger.error("[MCP_SERVER] Unhandled error for method '%s': %s", method, exc)
            return self._error(
                req_id,
                _JSONRPC_INTERNAL_ERROR,
                SecretSanitizer.sanitize_text(str(exc)),
            )

    def _handle_initialize(self, req_id: Any, params: dict[str, Any]) -> dict[str, Any]:
        requested_ver = str(params.get("protocolVersion") or MCP_PROTOCOL_VERSION)
        negotiated = (
            requested_ver
            if requested_ver in SUPPORTED_MCP_PROTOCOL_VERSIONS
            else MCP_PROTOCOL_VERSION
        )
        return self._ok(
            req_id,
            {
                "protocolVersion": negotiated,
                "capabilities": {
                    "tools": {"listChanged": False},
                },
                "serverInfo": {
                    "name": self._server_name,
                    "version": self._server_version,
                },
            },
        )

    def _handle_tools_list(self, req_id: Any) -> dict[str, Any]:
        blackout = get_security_manager().is_blackout
        tools: list[dict[str, Any]] = []
        for schema in self._registry.list_schemas():
            if not self._include_proxied and schema.name.startswith("mcp__"):
                continue
            if blackout and schema.name.startswith("mcp__"):
                continue
            tools.append(heyluck_schema_to_mcp_tool(schema))
        return self._ok(req_id, {"tools": tools})

    def _handle_tools_call(
        self,
        req_id: Any,
        params: dict[str, Any],
        *,
        auth_context: AuthContext | None = None,
        confirmed: bool = False,
    ) -> dict[str, Any]:
        tool_name = params.get("name")
        if not isinstance(tool_name, str) or not tool_name.strip():
            return self._error(req_id, _JSONRPC_INVALID_PARAMS, "tools/call requires a non-empty 'name'.")

        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            return self._error(req_id, _JSONRPC_INVALID_PARAMS, "tools/call 'arguments' must be an object.")

        req = ToolRequest(
            tool_name=tool_name.strip(),
            arguments=arguments,
            request_id=str(req_id) if req_id is not None else None,
        )
        tool_res = self._executor.execute(req, confirmed=confirmed, auth_context=auth_context)

        if tool_res.success:
            if isinstance(tool_res.result, dict):
                sanitized_obj = SecretSanitizer.sanitize_dict(tool_res.result)
                text_out = str(sanitized_obj)
                return self._ok(
                    req_id,
                    {
                        "content": [{"type": "text", "text": text_out}],
                        "structuredContent": sanitized_obj,
                        "isError": False,
                    },
                )
            text_out = SecretSanitizer.sanitize_text("" if tool_res.result is None else str(tool_res.result))
            return self._ok(
                req_id,
                {
                    "content": [{"type": "text", "text": text_out}],
                    "isError": False,
                },
            )

        err_text = SecretSanitizer.sanitize_text(tool_res.error or "Tool execution failed.")
        return self._ok(
            req_id,
            {
                "content": [{"type": "text", "text": err_text}],
                "isError": True,
                "structuredContent": {
                    "error": err_text,
                    "metadata": SecretSanitizer.sanitize_dict(tool_res.metadata),
                },
            },
        )
