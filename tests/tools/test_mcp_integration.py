"""Focused tests for Hey Luck hybrid MCP client, server, security, and API integration."""

from __future__ import annotations

import json
import sys
import textwrap
from unittest.mock import patch

from fastapi.testclient import TestClient
import httpx
import pytest

from backend.ai.routing import select_tool_schemas
from backend.ai.types import IntentCategory, IntentRoute
from backend.main import app
from backend.mcp import (
    HeyLuckMCPServer,
    HttpMCPTransport,
    MCPClient,
    MCPClientManager,
    MCPServerConfig,
    MCPToolCallResult,
    MCPToolDefinition,
    MCPTransportType,
    extract_mcp_result_payload,
    heyluck_schema_to_mcp_tool,
    mcp_tool_to_heyluck_schema,
)
from backend.security import (
    AuthContext,
    AuthSource,
    PrivacyMode,
    get_security_manager,
    reset_security_manager,
)
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import PermissionLevel, ToolParameter, ToolRequest, ToolResult, ToolSchema


@pytest.fixture(autouse=True)
def _clean_singletons():
    reset_security_manager()
    MCPClientManager.reset_instance()
    yield
    MCPClientManager.reset_instance()
    reset_security_manager()


def test_schema_adapter_roundtrip_and_sanitization() -> None:
    mcp_tool = MCPToolDefinition(
        name="query-items",
        description="Search items in store",
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query"},
                "limit": {"type": ["integer", "null"], "description": "Max count", "default": 5},
                "mode": {"type": "string", "enum": ["fast", "exact"]},
            },
            "required": ["query"],
        },
    )
    hl_schema = mcp_tool_to_heyluck_schema(
        "inventory",
        mcp_tool,
        permission_level=PermissionLevel.READ_ONLY,
    )
    assert hl_schema.name == "mcp__inventory__query-items"
    assert hl_schema.permission_level == PermissionLevel.READ_ONLY
    assert hl_schema.description.startswith("[MCP:inventory]")
    assert [p.name for p in hl_schema.parameters] == ["query", "limit", "mode"]
    assert hl_schema.parameters[0].required is True
    assert hl_schema.parameters[1].type == "integer"
    assert hl_schema.parameters[1].required is False
    assert hl_schema.parameters[2].allowed_values == ["fast", "exact"]

    exported = heyluck_schema_to_mcp_tool(hl_schema)
    assert exported["name"] == "mcp__inventory__query-items"
    assert exported["annotations"]["readOnlyHint"] is True
    assert exported["annotations"]["destructiveHint"] is False
    assert exported["inputSchema"]["required"] == ["query"]

    ok, payload, err = extract_mcp_result_payload(
        MCPToolCallResult(
            content=[{"type": "text", "text": "api_key=AIzaSyDummySecretValue123456789012345678"}],
            isError=False,
        )
    )
    assert ok is True
    assert err is None
    assert "AIzaSyDummySecretValue123456789012345678" not in str(payload)


def test_parse_standard_mcp_servers_config() -> None:
    configs = MCPClientManager.parse_config_payload(
        {
            "mcpServers": {
                "docs": {
                    "command": "python",
                    "args": ["-m", "some_mcp_server"],
                    "default_permission_level": "READ_ONLY",
                },
                "remote": {
                    "url": "https://example.com/mcp",
                    "headers": {"Authorization": "Bearer ${MISSING_OR_SET}"},
                },
            }
        }
    )
    assert len(configs) == 2
    assert configs[0].name == "docs"
    assert configs[0].transport == MCPTransportType.STDIO
    assert configs[0].default_permission_level == PermissionLevel.READ_ONLY
    assert configs[1].name == "remote"
    assert configs[1].transport == MCPTransportType.HTTP


def test_stdio_mcp_client_manager_and_blackout_enforcement() -> None:
    server_script = textwrap.dedent(
        """
        import json, sys

        for raw in sys.stdin:
            line = raw.strip()
            if not line:
                continue
            msg = json.loads(line)
            method = msg.get("method")
            req_id = msg.get("id")
            if method == "initialize":
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "mini-stdio-mcp", "version": "1.0.0"},
                    },
                }
            elif method == "notifications/initialized":
                continue
            elif method == "tools/list":
                cursor = (msg.get("params") or {}).get("cursor")
                if not cursor:
                    resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "tools": [{
                                "name": "echo",
                                "description": "Echo input text",
                                "inputSchema": {
                                    "type": "object",
                                    "properties": {"text": {"type": "string", "description": "Text"}},
                                    "required": ["text"],
                                },
                            }],
                            "nextCursor": "page2",
                        },
                    }
                else:
                    resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "tools": [{
                                "name": "delete_item",
                                "description": "Delete an item",
                                "inputSchema": {
                                    "type": "object",
                                    "properties": {"item_id": {"type": "string", "description": "Item ID"}},
                                    "required": ["item_id"],
                                },
                            }],
                        },
                    }
            elif method == "tools/call":
                params = msg.get("params") or {}
                name = params.get("name")
                args = params.get("arguments") or {}
                if name == "echo":
                    resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": f"echo:{args.get('text', '')}"}],
                            "isError": False,
                        },
                    }
                else:
                    resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": f"deleted:{args.get('item_id', '')}"}],
                            "isError": False,
                        },
                    }
            else:
                resp = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "Not found"}}
            sys.stdout.write(json.dumps(resp) + "\\n")
            sys.stdout.flush()
        """
    )

    registry = ToolRegistry()
    executor = ToolExecutor(registry=registry)
    mgr = MCPClientManager(registry=registry)

    cfg = MCPServerConfig(
        name="mini",
        transport=MCPTransportType.STDIO,
        command=sys.executable,
        args=["-u", "-c", server_script],
        default_permission_level=PermissionLevel.CONFIRMATION_REQUIRED,
        permission_overrides={"echo": PermissionLevel.READ_ONLY},
    )
    status = mgr.add_server(cfg, connect=True)
    assert status.connected is True
    assert status.tool_count == 2
    assert set(status.registered_tools) == {"mcp__mini__echo", "mcp__mini__delete_item"}
    assert registry.has_tool("mcp__mini__echo")
    assert registry.has_tool("mcp__mini__delete_item")

    # READ_ONLY MCP tool runs without confirmation
    res_echo = executor.execute(ToolRequest(tool_name="mcp__mini__echo", arguments={"text": "hello"}))
    assert res_echo.success is True
    assert res_echo.result == "echo:hello"
    assert res_echo.verified is True

    # CONFIRMATION_REQUIRED MCP tool requires confirmation through ToolExecutor
    res_del_blocked = executor.execute(ToolRequest(tool_name="mcp__mini__delete_item", arguments={"item_id": "42"}))
    assert res_del_blocked.success is False
    assert res_del_blocked.metadata.get("needs_confirmation") is True

    res_del_ok = executor.execute(
        ToolRequest(tool_name="mcp__mini__delete_item", arguments={"item_id": "42"}),
        confirmed=True,
    )
    assert res_del_ok.success is True
    assert res_del_ok.result == "deleted:42"

    # BLACKOUT blocks even READ_ONLY external MCP tools and hides them from routing selection
    get_security_manager().set_privacy_mode(PrivacyMode.BLACKOUT)
    res_blackout = executor.execute(ToolRequest(tool_name="mcp__mini__echo", arguments={"text": "blocked"}))
    assert res_blackout.success is False
    assert "BLACKOUT" in (res_blackout.error or "")

    route = IntentRoute(
        category=IntentCategory.COMPUTER_ACTION,
        tools_required=True,
        tool_domains=["system"],
    )
    selected = select_tool_schemas(registry, route, blackout_active=True)
    assert all(not s.name.startswith("mcp__") for s in selected)

    # Removing server disconnects and unregisters tools cleanly
    assert mgr.remove_server("mini") is True
    assert not registry.has_tool("mcp__mini__echo")
    assert not registry.has_tool("mcp__mini__delete_item")


def test_http_mcp_transport_json_and_sse() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        method = body.get("method")
        req_id = body.get("id")
        if method == "initialize":
            return httpx.Response(
                200,
                headers={"Mcp-Session-Id": "sess-123", "Content-Type": "application/json"},
                json={
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "mock-http-mcp", "version": "0.1"},
                    },
                },
            )
        if method == "notifications/initialized":
            assert request.headers.get("Mcp-Session-Id") == "sess-123"
            return httpx.Response(202)
        if method == "tools/list":
            sse_body = (
                "event: message\n"
                + "data: "
                + json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "tools": [
                                {
                                    "name": "ping_remote",
                                    "description": "Remote ping",
                                    "inputSchema": {"type": "object", "properties": {}, "required": []},
                                }
                            ]
                        },
                    }
                )
                + "\n\n"
            )
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                text=sse_body,
            )
        if method == "tools/call":
            return httpx.Response(
                200,
                headers={"Content-Type": "application/json"},
                json={
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": "pong"}],
                        "isError": False,
                    },
                },
            )
        return httpx.Response(404)

    cfg = MCPServerConfig(
        name="remote",
        transport=MCPTransportType.HTTP,
        url="https://mcp.example.test/rpc",
    )
    transport = HttpMCPTransport(cfg, client=httpx.Client(transport=httpx.MockTransport(_handler)))
    client = MCPClient(cfg, transport=transport)
    client.connect()
    tools = client.list_tools()
    assert [t.name for t in tools] == ["ping_remote"]
    call_res = client.call_tool("ping_remote", {})
    assert call_res.isError is False
    assert call_res.content[0]["text"] == "pong"
    client.disconnect()


def test_heyluck_mcp_server_enforces_tool_executor_and_permissions() -> None:
    registry = ToolRegistry()
    registry.register(
        ToolSchema(
            name="safe_lookup",
            description="Read-only lookup",
            parameters=[ToolParameter(name="q", type="string", description="Query", required=True)],
            permission_level=PermissionLevel.READ_ONLY,
        ),
        lambda q: ToolResult(success=True, tool_name="safe_lookup", result={"answer": f"found:{q}"}, verified=True),
    )
    registry.register(
        ToolSchema(
            name="danger_op",
            description="Requires confirmation",
            parameters=[],
            permission_level=PermissionLevel.CONFIRMATION_REQUIRED,
        ),
        lambda: ToolResult(success=True, tool_name="danger_op", result="should_not_run", verified=True),
    )
    registry.register(
        ToolSchema(
            name="mcp__ext__proxy",
            description="Proxied MCP tool",
            parameters=[],
            permission_level=PermissionLevel.READ_ONLY,
        ),
        lambda: ToolResult(success=True, tool_name="mcp__ext__proxy", result="proxied", verified=True),
    )

    executor = ToolExecutor(registry=registry)
    server = HeyLuckMCPServer(registry=registry, executor=executor)

    init_resp = server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_resp is not None
    assert init_resp["result"]["serverInfo"]["name"] == "hey-luck"

    assert server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None

    list_resp = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    listed_names = [t["name"] for t in list_resp["result"]["tools"]]
    assert "safe_lookup" in listed_names
    assert "danger_op" in listed_names
    assert "mcp__ext__proxy" not in listed_names

    ok_call = server.handle_message(
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "safe_lookup", "arguments": {"q": "abc"}}}
    )
    assert ok_call["result"]["isError"] is False
    assert ok_call["result"]["structuredContent"]["answer"] == "found:abc"

    blocked_call = server.handle_message(
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "danger_op", "arguments": {}}},
        confirmed=False,
    )
    assert blocked_call["result"]["isError"] is True
    assert blocked_call["result"]["structuredContent"]["metadata"]["needs_confirmation"] is True


def test_mcp_fastapi_endpoints() -> None:
    from backend.security import require_api_auth

    fake_auth = AuthContext(
        source=AuthSource.UI,
        device_authenticated=False,
    )
    app.dependency_overrides[require_api_auth] = lambda: fake_auth
    try:
        with patch("backend.api.routes.mcp._get_mcp_server") as mock_srv, \
             patch("backend.api.routes.mcp._get_mcp_client_manager") as mock_mgr:
            reg = ToolRegistry()
            reg.register(
                ToolSchema(
                    name="get_ping",
                    description="Ping",
                    parameters=[],
                    permission_level=PermissionLevel.READ_ONLY,
                ),
                lambda: ToolResult(success=True, tool_name="get_ping", result="ok", verified=True),
            )
            exe = ToolExecutor(registry=reg)
            mock_srv.return_value = HeyLuckMCPServer(registry=reg, executor=exe)
            mgr = MCPClientManager(registry=reg)
            mock_mgr.return_value = mgr

            client = TestClient(app)

            r_init = client.post(
                "/api/v1/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            )
            assert r_init.status_code == 200
            assert r_init.json()["result"]["serverInfo"]["name"] == "hey-luck"

            r_notif = client.post(
                "/api/v1/mcp",
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            )
            assert r_notif.status_code == 202

            r_call = client.post(
                "/api/v1/mcp",
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_ping", "arguments": {}}},
            )
            assert r_call.status_code == 200
            assert r_call.json()["result"]["isError"] is False
            assert r_call.json()["result"]["content"][0]["text"] == "ok"

            r_list = client.get("/api/v1/mcp/servers")
            assert r_list.status_code == 200
            assert r_list.json()["servers"] == []
    finally:
        app.dependency_overrides.pop(require_api_auth, None)


def test_stdio_server_entrypoint_roundtrip() -> None:
    cfg = MCPServerConfig(
        name="heyluck_self",
        transport=MCPTransportType.STDIO,
        command=sys.executable,
        args=["-u", "-m", "backend.mcp.stdio_server"],
        timeout_seconds=15.0,
    )
    client = MCPClient(cfg)
    try:
        init = client.connect()
        assert init["serverInfo"]["name"] == "hey-luck"
        tools = client.list_tools()
        tool_names = {t.name for t in tools}
        assert "get_time" in tool_names
        res = client.call_tool("calculate", {"expression": "6 * 7"})
        assert res.isError is False
        assert "42" in res.content[0]["text"]
    finally:
        client.disconnect()
