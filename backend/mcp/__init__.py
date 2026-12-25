"""Hybrid MCP (Model Context Protocol) client and server adapters for Hey Luck."""

from backend.mcp.adapter import (
    extract_mcp_result_payload,
    heyluck_schema_to_mcp_tool,
    make_mcp_tool_name,
    mcp_tool_to_heyluck_schema,
)
from backend.mcp.client import MCPClient, MCPClientManager, create_transport
from backend.mcp.models import (
    MCP_PROTOCOL_VERSION,
    MCPServerConfig,
    MCPServerStatus,
    MCPToolCallResult,
    MCPToolDefinition,
    MCPTransportType,
)
from backend.mcp.server import HeyLuckMCPServer
from backend.mcp.transport import HttpMCPTransport, MCPTransport, MCPTransportError, StdioMCPTransport

__all__ = [
    "HeyLuckMCPServer",
    "HttpMCPTransport",
    "MCPClient",
    "MCPClientManager",
    "MCPServerConfig",
    "MCPServerStatus",
    "MCPToolCallResult",
    "MCPToolDefinition",
    "MCPTransport",
    "MCPTransportError",
    "MCPTransportType",
    "MCP_PROTOCOL_VERSION",
    "StdioMCPTransport",
    "create_transport",
    "extract_mcp_result_payload",
    "heyluck_schema_to_mcp_tool",
    "make_mcp_tool_name",
    "mcp_tool_to_heyluck_schema",
]
