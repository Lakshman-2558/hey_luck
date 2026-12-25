"""MCP Client and MCPClientManager for integrating external MCP servers into ToolRegistry."""

from __future__ import annotations

import json
from pathlib import Path
import threading
from typing import Any, Callable

from backend.core.logging import get_logger
from backend.mcp.adapter import extract_mcp_result_payload, mcp_tool_to_heyluck_schema
from backend.mcp.models import (
    MCP_PROTOCOL_VERSION,
    MCPServerConfig,
    MCPServerStatus,
    MCPToolCallResult,
    MCPToolDefinition,
    MCPTransportType,
)
from backend.mcp.transport import HttpMCPTransport, MCPTransport, MCPTransportError, StdioMCPTransport
from backend.security.manager import get_security_manager
from backend.security.sanitizer import SecretSanitizer
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import PermissionLevel, ToolResult

logger = get_logger(__name__)

_MAX_TOOL_LIST_PAGES = 50


def create_transport(config: MCPServerConfig) -> MCPTransport:
    """Create the appropriate MCPTransport implementation for a server config."""
    if config.transport == MCPTransportType.HTTP:
        return HttpMCPTransport(config)
    return StdioMCPTransport(config)


class MCPClient:
    """Protocol client communicating with a single MCP server over an MCPTransport."""

    def __init__(
        self,
        config: MCPServerConfig,
        transport: MCPTransport | None = None,
    ) -> None:
        self.config = config
        self._transport = transport or create_transport(config)
        self._server_info: dict[str, Any] = {}
        self._capabilities: dict[str, Any] = {}
        self._initialized = False

    @property
    def is_connected(self) -> bool:
        return self._initialized and self._transport.is_connected

    @property
    def server_info(self) -> dict[str, Any]:
        return dict(self._server_info)

    def connect(self) -> dict[str, Any]:
        """Open transport and execute the MCP initialize handshake."""
        self._transport.open()
        try:
            init_res = self._transport.request(
                "initialize",
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "hey-luck", "version": "0.2.0"},
                },
                timeout=self.config.timeout_seconds,
            )
            self._server_info = init_res.get("serverInfo") if isinstance(init_res.get("serverInfo"), dict) else {}
            self._capabilities = init_res.get("capabilities") if isinstance(init_res.get("capabilities"), dict) else {}
            self._transport.notify("notifications/initialized")
            self._initialized = True
            return init_res
        except Exception:
            self.disconnect()
            raise

    def list_tools(self) -> list[MCPToolDefinition]:
        """Retrieve all tools advertised by the MCP server (supporting cursor pagination)."""
        if not self.is_connected:
            raise MCPTransportError(f"MCP client '{self.config.name}' is not connected.")

        tools: list[MCPToolDefinition] = []
        cursor: str | None = None
        for _ in range(_MAX_TOOL_LIST_PAGES):
            params = {"cursor": cursor} if cursor else {}
            res = self._transport.request(
                "tools/list",
                params,
                timeout=self.config.timeout_seconds,
            )
            raw_tools = res.get("tools") or []
            if isinstance(raw_tools, list):
                for item in raw_tools:
                    if isinstance(item, dict) and item.get("name"):
                        tools.append(MCPToolDefinition(**item))
            next_cursor = res.get("nextCursor")
            if not next_cursor or not isinstance(next_cursor, str):
                break
            cursor = next_cursor
        return tools

    def call_tool(self, tool_name: str, arguments: dict[str, Any] | None = None) -> MCPToolCallResult:
        """Invoke a remote MCP tool via tools/call."""
        if not self.is_connected:
            raise MCPTransportError(f"MCP client '{self.config.name}' is not connected.")

        res = self._transport.request(
            "tools/call",
            {
                "name": tool_name,
                "arguments": arguments or {},
            },
            timeout=self.config.timeout_seconds,
        )
        return MCPToolCallResult(
            content=res.get("content") if isinstance(res.get("content"), list) else [],
            isError=bool(res.get("isError", False)),
            structuredContent=res.get("structuredContent") if isinstance(res.get("structuredContent"), dict) else None,
        )

    def disconnect(self) -> None:
        self._initialized = False
        self._transport.close()


class MCPClientManager:
    """Manages external MCP server connections and registers their tools into ToolRegistry."""

    _instance: MCPClientManager | None = None
    _instance_lock = threading.Lock()

    def __init__(
        self,
        registry: ToolRegistry | None = None,
        client_factory: Callable[[MCPServerConfig], MCPClient] | None = None,
    ) -> None:
        self._registry = registry
        self._client_factory = client_factory or (lambda cfg: MCPClient(cfg))
        self._lock = threading.RLock()
        self._configs: dict[str, MCPServerConfig] = {}
        self._clients: dict[str, MCPClient] = {}
        self._registered_tool_names: dict[str, list[str]] = {}
        self._last_errors: dict[str, str | None] = {}

    @classmethod
    def get_instance(cls, registry: ToolRegistry | None = None) -> MCPClientManager:
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = cls(registry=registry)
            elif registry is not None and cls._instance._registry is None:
                cls._instance._registry = registry
            return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        with cls._instance_lock:
            if cls._instance is not None:
                cls._instance.shutdown()
            cls._instance = None

    def attach_registry(self, registry: ToolRegistry) -> None:
        with self._lock:
            self._registry = registry

    @staticmethod
    def parse_config_payload(raw: Any) -> list[MCPServerConfig]:
        """Parse either {'mcpServers': {...}} (standard MCP format) or {'servers': [...]} config."""
        if not isinstance(raw, dict):
            raise ValueError("MCP server config root must be a JSON object.")

        configs: list[MCPServerConfig] = []
        if "mcpServers" in raw and isinstance(raw["mcpServers"], dict):
            for name, entry in raw["mcpServers"].items():
                if not isinstance(entry, dict):
                    continue
                item = dict(entry)
                item.setdefault("name", name)
                if "transport" not in item:
                    item["transport"] = "http" if item.get("url") else "stdio"
                configs.append(MCPServerConfig(**item))
        elif "servers" in raw and isinstance(raw["servers"], list):
            for entry in raw["servers"]:
                if isinstance(entry, dict):
                    configs.append(MCPServerConfig(**entry))
        return configs

    def load_config_file(self, config_path: str | Path, *, connect_enabled: bool = True) -> list[MCPServerStatus]:
        """Load MCP server configurations from JSON file (returns [] safely if file does not exist)."""
        path = Path(config_path)
        if not path.exists():
            logger.debug("[MCP] No MCP server config file at %s; skipping external MCP discovery.", path)
            return []

        raw = json.loads(path.read_text(encoding="utf-8"))
        configs = self.parse_config_payload(raw)
        statuses: list[MCPServerStatus] = []
        for cfg in configs:
            statuses.append(self.add_server(cfg, connect=connect_enabled and cfg.enabled))
        return statuses

    def add_server(self, config: MCPServerConfig, *, connect: bool = True) -> MCPServerStatus:
        """Register an MCP server config and optionally connect + import its tools."""
        with self._lock:
            if config.name in self._clients:
                self.remove_server(config.name)
            self._configs[config.name] = config
            self._last_errors[config.name] = None
            if connect and config.enabled:
                return self.connect_server(config.name)
            return self.get_server_status(config.name)

    def connect_server(self, server_name: str) -> MCPServerStatus:
        """Connect to a configured MCP server and register its tools into ToolRegistry."""
        with self._lock:
            cfg = self._configs.get(server_name)
            if cfg is None:
                raise KeyError(f"MCP server '{server_name}' is not configured.")

            if not cfg.enabled:
                self._last_errors[server_name] = "Server is disabled."
                return self.get_server_status(server_name)

            # Clear prior registration if reconnecting
            self._unregister_server_tools(server_name)
            old_client = self._clients.pop(server_name, None)
            if old_client is not None:
                old_client.disconnect()

            client = self._client_factory(cfg)
            try:
                client.connect()
                tools = client.list_tools()
            except Exception as exc:
                err_txt = SecretSanitizer.sanitize_text(str(exc))
                self._last_errors[server_name] = err_txt
                logger.warning("[MCP:%s] Failed connecting or discovering tools: %s", server_name, err_txt)
                client.disconnect()
                return self.get_server_status(server_name)

            self._clients[server_name] = client
            self._last_errors[server_name] = None

            registered_names: list[str] = []
            if self._registry is not None:
                for tool_def in tools:
                    perm = cfg.permission_overrides.get(tool_def.name, cfg.default_permission_level)
                    schema = mcp_tool_to_heyluck_schema(
                        server_name=cfg.name,
                        tool_def=tool_def,
                        permission_level=perm,
                    )
                    handler = self._build_tool_handler(
                        server_name=cfg.name,
                        mcp_tool_name=tool_def.name,
                        heyluck_tool_name=schema.name,
                    )
                    self._registry.register(schema, handler, allow_override=True)
                    registered_names.append(schema.name)

            self._registered_tool_names[server_name] = registered_names
            logger.info(
                "[MCP:%s] Connected (%s); registered %d tool(s).",
                server_name,
                cfg.transport.value,
                len(registered_names),
            )
            return self.get_server_status(server_name)

    def _build_tool_handler(
        self,
        *,
        server_name: str,
        mcp_tool_name: str,
        heyluck_tool_name: str,
    ):
        def _handler(**kwargs: Any) -> ToolResult:
            # Defense-in-depth BLACKOUT check inside handler as well as PermissionManager
            if get_security_manager().is_blackout:
                return ToolResult(
                    success=False,
                    tool_name=heyluck_tool_name,
                    error=f"External MCP tool '{heyluck_tool_name}' is blocked in BLACKOUT mode.",
                    verified=False,
                )

            with self._lock:
                client = self._clients.get(server_name)
            if client is None or not client.is_connected:
                return ToolResult(
                    success=False,
                    tool_name=heyluck_tool_name,
                    error=f"MCP server '{server_name}' is not connected.",
                    verified=False,
                )

            try:
                mcp_res = client.call_tool(mcp_tool_name, kwargs)
                ok, payload, err_msg = extract_mcp_result_payload(mcp_res)
                return ToolResult(
                    success=ok,
                    tool_name=heyluck_tool_name,
                    result=payload,
                    error=err_msg,
                    verified=ok,
                    metadata={
                        "mcp_server": server_name,
                        "mcp_tool": mcp_tool_name,
                        "untrusted_external_data": True,
                    },
                )
            except Exception as exc:
                return ToolResult(
                    success=False,
                    tool_name=heyluck_tool_name,
                    error=SecretSanitizer.sanitize_text(str(exc)),
                    verified=False,
                    metadata={"mcp_server": server_name, "mcp_tool": mcp_tool_name},
                )

        return _handler

    def _unregister_server_tools(self, server_name: str) -> None:
        names = self._registered_tool_names.pop(server_name, [])
        if self._registry is not None:
            for name in names:
                self._registry.unregister(name)

    def remove_server(self, server_name: str) -> bool:
        """Disconnect an MCP server and unregister all of its tools."""
        with self._lock:
            existed = server_name in self._configs or server_name in self._clients
            self._unregister_server_tools(server_name)
            client = self._clients.pop(server_name, None)
            if client is not None:
                client.disconnect()
            self._configs.pop(server_name, None)
            self._last_errors.pop(server_name, None)
            return existed

    def get_server_status(self, server_name: str) -> MCPServerStatus:
        with self._lock:
            cfg = self._configs.get(server_name)
            if cfg is None:
                raise KeyError(f"MCP server '{server_name}' is not configured.")
            client = self._clients.get(server_name)
            reg_tools = list(self._registered_tool_names.get(server_name, []))
            return MCPServerStatus(
                name=cfg.name,
                transport=cfg.transport,
                enabled=cfg.enabled,
                connected=bool(client and client.is_connected),
                tool_count=len(reg_tools),
                registered_tools=reg_tools,
                server_info=client.server_info if client else {},
                last_error=self._last_errors.get(server_name),
            )

    def list_servers(self) -> list[MCPServerStatus]:
        with self._lock:
            return [self.get_server_status(name) for name in sorted(self._configs.keys())]

    def shutdown(self) -> None:
        with self._lock:
            for name in list(self._clients.keys()):
                self._unregister_server_tools(name)
                client = self._clients.pop(name, None)
                if client is not None:
                    client.disconnect()
