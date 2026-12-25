"""Standalone stdio MCP Server entrypoint for Hey Luck (python -m backend.mcp.stdio_server)."""

from __future__ import annotations

import json
import logging
import sys

from backend.mcp.server import HeyLuckMCPServer
from backend.security.types import AuthContext, AuthSource
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tools import register_default_tools


def run_stdio_server(
    *,
    registry: ToolRegistry | None = None,
    executor: ToolExecutor | None = None,
    confirmed: bool = False,
) -> None:
    """Read line-delimited JSON-RPC 2.0 MCP requests from stdin and write responses to stdout."""
    # Ensure standard Python logging never pollutes stdout JSON-RPC framing
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, force=True)

    reg = registry or register_default_tools(ToolRegistry())
    exe = executor or ToolExecutor(registry=reg)
    server = HeyLuckMCPServer(registry=reg, executor=exe)
    auth_ctx = AuthContext(
        source=AuthSource.UI,
        device_authenticated=False,
    )

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            err_resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            sys.stdout.write(json.dumps(err_resp, separators=(",", ":")) + "\n")
            sys.stdout.flush()
            continue

        resp = server.handle_message(payload, auth_context=auth_ctx, confirmed=confirmed)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, separators=(",", ":")) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    run_stdio_server()
