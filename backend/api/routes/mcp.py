"""MCP (Model Context Protocol) server endpoint & external MCP server management API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel

from backend.core.config import get_settings
from backend.mcp.client import MCPClientManager
from backend.mcp.models import MCPServerConfig, MCPServerStatus
from backend.mcp.server import HeyLuckMCPServer
from backend.memory.managers.chat_orchestrator import get_chat_orchestrator
from backend.security import AuthContext, rate_limit_dependency, require_api_auth

router = APIRouter(
    prefix="/api/v1/mcp",
    tags=["mcp"],
    dependencies=[
        Depends(require_api_auth),
        Depends(
            rate_limit_dependency(
                "mcp",
                setting_attr="rate_limit_mobile_per_minute",
                default_limit=120,
                window_seconds=60.0,
            )
        ),
    ],
)


class MCPServersListResponse(BaseModel):
    """Response listing all configured external MCP servers."""

    servers: list[MCPServerStatus]


class MCPServerDeleteResponse(BaseModel):
    """Response after removing an external MCP server."""

    removed: bool
    name: str


def _get_mcp_server() -> HeyLuckMCPServer:
    orchestrator = get_chat_orchestrator()
    return HeyLuckMCPServer(
        registry=orchestrator._tool_registry,
        executor=orchestrator._tool_executor,
    )


def _get_mcp_client_manager() -> MCPClientManager:
    orchestrator = get_chat_orchestrator()
    return MCPClientManager.get_instance(registry=orchestrator._tool_registry)


@router.post("")
@router.post("/")
async def mcp_jsonrpc_endpoint(
    request: Request,
    auth: AuthContext = Depends(require_api_auth),
) -> Response:
    """Streamable HTTP JSON-RPC 2.0 MCP server endpoint backed by ToolRegistry & ToolExecutor."""
    settings = get_settings()
    if not settings.mcp_server_enabled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="MCP server endpoint is disabled.",
        )

    try:
        payload: Any = await request.json()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid JSON payload: {exc}",
        ) from exc

    server = _get_mcp_server()
    # Never allow external HTTP MCP callers to self-assert confirmed=True
    result = server.handle_message(payload, auth_context=auth, confirmed=False)
    if result is None:
        return Response(status_code=status.HTTP_202_ACCEPTED)

    import json

    return Response(
        content=json.dumps(result),
        media_type="application/json",
        status_code=status.HTTP_200_OK,
    )


@router.get("/servers", response_model=MCPServersListResponse)
def list_mcp_servers() -> MCPServersListResponse:
    """List configured external MCP servers and their connection/tool status."""
    mgr = _get_mcp_client_manager()
    return MCPServersListResponse(servers=mgr.list_servers())


@router.post("/servers", response_model=MCPServerStatus)
def add_mcp_server(config: MCPServerConfig) -> MCPServerStatus:
    """Register and optionally connect an external MCP server into ToolRegistry."""
    settings = get_settings()
    if not settings.mcp_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="External MCP client integration is disabled.",
        )
    mgr = _get_mcp_client_manager()
    return mgr.add_server(config, connect=config.enabled)


@router.post("/servers/{server_name}/reconnect", response_model=MCPServerStatus)
def reconnect_mcp_server(server_name: str) -> MCPServerStatus:
    """Reconnect to a configured MCP server and refresh its registered tools."""
    mgr = _get_mcp_client_manager()
    try:
        return mgr.connect_server(server_name)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.delete("/servers/{server_name}", response_model=MCPServerDeleteResponse)
def remove_mcp_server(server_name: str) -> MCPServerDeleteResponse:
    """Disconnect an external MCP server and unregister its tools from ToolRegistry."""
    mgr = _get_mcp_client_manager()
    removed = mgr.remove_server(server_name)
    if not removed:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"MCP server '{server_name}' not found.",
        )
    return MCPServerDeleteResponse(removed=True, name=server_name)
