"""Pydantic models for Hey Luck hybrid MCP client/server integration."""

from __future__ import annotations

from enum import Enum
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator, model_validator

from backend.tools.tool_schema import PermissionLevel

MCP_PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_MCP_PROTOCOL_VERSIONS = frozenset({"2024-11-05", "2025-03-26", "2025-06-18"})


class MCPTransportType(str, Enum):
    """Supported MCP transport layers."""

    STDIO = "stdio"
    HTTP = "http"


class MCPServerConfig(BaseModel):
    """Configuration for connecting Hey Luck to an external MCP server."""

    name: str = Field(
        ...,
        min_length=1,
        max_length=40,
        pattern=r"^[a-zA-Z0-9_-]+$",
        description="Unique server identifier used for tool namespacing (mcp__<name>__<tool>).",
    )
    transport: MCPTransportType = Field(
        default=MCPTransportType.STDIO,
        description="Transport mechanism ('stdio' or 'http').",
    )
    enabled: bool = Field(default=True, description="Whether this server is active.")
    command: str | None = Field(
        default=None,
        description="Executable path or binary name for stdio MCP servers (never run via shell).",
    )
    args: list[str] = Field(
        default_factory=list,
        description="Command-line arguments passed directly to the stdio executable.",
    )
    env: dict[str, str] = Field(
        default_factory=dict,
        description="Extra environment variables for stdio process (supports ${ENV_VAR} placeholders).",
    )
    cwd: str | None = Field(
        default=None,
        description="Optional working directory for stdio MCP server process.",
    )
    url: str | None = Field(
        default=None,
        description="Endpoint URL for Streamable HTTP MCP servers (http:// or https://).",
    )
    headers: dict[str, str] = Field(
        default_factory=dict,
        description="HTTP headers for HTTP MCP servers (supports ${ENV_VAR} placeholders).",
    )
    timeout_seconds: float = Field(
        default=15.0,
        ge=1.0,
        le=120.0,
        description="Per-request RPC timeout in seconds.",
    )
    default_permission_level: PermissionLevel = Field(
        default=PermissionLevel.CONFIRMATION_REQUIRED,
        description="Default Hey Luck PermissionLevel applied to tools imported from this server.",
    )
    permission_overrides: dict[str, PermissionLevel] = Field(
        default_factory=dict,
        description="Per-tool PermissionLevel overrides keyed by original MCP tool name.",
    )

    @field_validator("command")
    @classmethod
    def _validate_command(cls, value: str | None) -> str | None:
        if value is None:
            return None
        clean = value.strip()
        if not clean or "\x00" in clean:
            raise ValueError("MCP stdio command cannot be empty or contain null bytes.")
        return clean

    @field_validator("url")
    @classmethod
    def _validate_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        clean = value.strip()
        parsed = urlparse(clean)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            raise ValueError("MCP HTTP server URL must use http:// or https:// with a valid host.")
        return clean

    @model_validator(mode="after")
    def _validate_transport_fields(self) -> "MCPServerConfig":
        if self.transport == MCPTransportType.STDIO and not self.command:
            raise ValueError(f"MCP server '{self.name}' with transport='stdio' requires 'command'.")
        if self.transport == MCPTransportType.HTTP and not self.url:
            raise ValueError(f"MCP server '{self.name}' with transport='http' requires 'url'.")
        return self


class MCPToolDefinition(BaseModel):
    """MCP Tool descriptor returned by tools/list."""

    name: str = Field(..., min_length=1)
    description: str = Field(default="")
    inputSchema: dict[str, Any] = Field(
        default_factory=lambda: {"type": "object", "properties": {}, "required": []}
    )
    annotations: dict[str, Any] | None = Field(default=None)


class MCPToolCallResult(BaseModel):
    """MCP tools/call result payload."""

    content: list[dict[str, Any]] = Field(default_factory=list)
    isError: bool = Field(default=False)
    structuredContent: dict[str, Any] | None = Field(default=None)


class MCPServerStatus(BaseModel):
    """Observable runtime status of a configured MCP server."""

    name: str
    transport: MCPTransportType
    enabled: bool
    connected: bool
    tool_count: int = 0
    registered_tools: list[str] = Field(default_factory=list)
    server_info: dict[str, Any] = Field(default_factory=dict)
    last_error: str | None = None
