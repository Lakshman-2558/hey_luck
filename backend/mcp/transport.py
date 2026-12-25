"""Replaceable MCP JSON-RPC 2.0 transport implementations (Stdio and Streamable HTTP)."""

from __future__ import annotations

from abc import ABC, abstractmethod
import json
import os
import queue
import subprocess
import threading
from typing import Any

import httpx

from backend.core.logging import get_logger
from backend.mcp.adapter import resolve_env_placeholders
from backend.mcp.models import MCPServerConfig
from backend.security.sanitizer import SecretSanitizer

logger = get_logger(__name__)


class MCPTransportError(Exception):
    """Raised when an MCP transport fails to connect, send, or parse JSON-RPC messages."""

    pass


class MCPTransport(ABC):
    """Abstract transport interface for JSON-RPC 2.0 MCP communication."""

    @property
    @abstractmethod
    def is_connected(self) -> bool:
        """Return True when the transport is ready to exchange JSON-RPC messages."""
        ...

    @abstractmethod
    def open(self) -> None:
        """Establish the underlying transport connection."""
        ...

    @abstractmethod
    def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Send a JSON-RPC 2.0 request and return the parsed 'result' object."""
        ...

    @abstractmethod
    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        """Send a JSON-RPC 2.0 notification (no response expected)."""
        ...

    @abstractmethod
    def close(self) -> None:
        """Close the transport and release all resources."""
        ...


class StdioMCPTransport(MCPTransport):
    """Line-delimited JSON-RPC 2.0 over subprocess stdin/stdout (never shell=True)."""

    def __init__(self, config: MCPServerConfig) -> None:
        self._config = config
        self._proc: subprocess.Popen[str] | None = None
        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending: dict[int, queue.Queue[dict[str, Any]]] = {}
        self._next_id = 1
        self._reader_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._closed = False

    @property
    def is_connected(self) -> bool:
        return self._proc is not None and self._proc.poll() is None and not self._closed

    def open(self) -> None:
        if self.is_connected:
            return
        if not self._config.command:
            raise MCPTransportError(f"MCP stdio server '{self._config.name}' has no command.")

        self._closed = False
        proc_env = os.environ.copy()
        if self._config.env:
            proc_env.update(resolve_env_placeholders(self._config.env))

        cmd = [self._config.command, *self._config.args]
        try:
            self._proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self._config.cwd or None,
                env=proc_env,
                shell=False,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except Exception as exc:
            self._proc = None
            raise MCPTransportError(
                f"Failed to launch MCP stdio server '{self._config.name}': {SecretSanitizer.sanitize_text(str(exc))}"
            ) from exc

        self._reader_thread = threading.Thread(
            target=self._read_stdout_loop,
            name=f"mcp-stdio-read-{self._config.name}",
            daemon=True,
        )
        self._stderr_thread = threading.Thread(
            target=self._read_stderr_loop,
            name=f"mcp-stdio-err-{self._config.name}",
            daemon=True,
        )
        self._reader_thread.start()
        self._stderr_thread.start()

    def _read_stdout_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    logger.debug("[MCP:%s] Ignored non-JSON stdout line.", self._config.name)
                    continue
                if not isinstance(msg, dict):
                    continue
                req_id = msg.get("id")
                if isinstance(req_id, int):
                    with self._pending_lock:
                        waiter = self._pending.get(req_id)
                    if waiter is not None:
                        waiter.put(msg)
        except Exception as exc:
            logger.debug("[MCP:%s] Stdout reader stopped: %s", self._config.name, exc)
        finally:
            self._fail_pending("MCP stdio server closed stdout stream.")

    def _read_stderr_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        try:
            for raw_line in proc.stderr:
                line = raw_line.strip()
                if line:
                    logger.debug(
                        "[MCP:%s][stderr] %s",
                        self._config.name,
                        SecretSanitizer.sanitize_text(line),
                    )
        except Exception:
            pass

    def _fail_pending(self, reason: str) -> None:
        with self._pending_lock:
            pending_items = list(self._pending.values())
            self._pending.clear()
        for q in pending_items:
            q.put({"error": {"code": -32000, "message": reason}})

    def _send_line(self, payload: dict[str, Any]) -> None:
        if not self.is_connected or self._proc is None or self._proc.stdin is None:
            raise MCPTransportError(f"MCP stdio server '{self._config.name}' is not connected.")
        encoded = json.dumps(payload, separators=(",", ":")) + "\n"
        with self._write_lock:
            try:
                self._proc.stdin.write(encoded)
                self._proc.stdin.flush()
            except Exception as exc:
                raise MCPTransportError(
                    f"Failed writing to MCP server '{self._config.name}': {exc}"
                ) from exc

    def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        if not self.is_connected:
            raise MCPTransportError(f"MCP stdio server '{self._config.name}' is not connected.")

        waiter: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)
        with self._pending_lock:
            req_id = self._next_id
            self._next_id += 1
            self._pending[req_id] = waiter

        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
        }
        if params is not None:
            payload["params"] = params

        try:
            self._send_line(payload)
            effective_timeout = timeout or self._config.timeout_seconds
            response = waiter.get(timeout=effective_timeout)
        except queue.Empty as exc:
            raise MCPTransportError(
                f"MCP request '{method}' to '{self._config.name}' timed out after {timeout or self._config.timeout_seconds}s."
            ) from exc
        finally:
            with self._pending_lock:
                self._pending.pop(req_id, None)

        if "error" in response and response["error"] is not None:
            err = response["error"]
            err_msg = err.get("message") if isinstance(err, dict) else str(err)
            raise MCPTransportError(f"MCP error ({method}): {SecretSanitizer.sanitize_text(str(err_msg))}")

        result = response.get("result")
        return result if isinstance(result, dict) else {}

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "method": method,
        }
        if params is not None:
            payload["params"] = params
        self._send_line(payload)

    def close(self) -> None:
        self._closed = True
        self._fail_pending("MCP transport closed.")
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except Exception:
            pass


class HttpMCPTransport(MCPTransport):
    """Streamable HTTP JSON-RPC 2.0 transport using httpx."""

    def __init__(self, config: MCPServerConfig, client: httpx.Client | None = None) -> None:
        self._config = config
        self._external_client = client
        self._client: httpx.Client | None = client
        self._session_id: str | None = None
        self._next_id = 1
        self._lock = threading.Lock()
        self._connected = False

    @property
    def is_connected(self) -> bool:
        return self._connected and self._client is not None

    def open(self) -> None:
        if not self._config.url:
            raise MCPTransportError(f"MCP HTTP server '{self._config.name}' has no URL.")
        if self._client is None:
            self._client = httpx.Client(timeout=self._config.timeout_seconds)
        self._connected = True

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self._config.headers:
            headers.update(resolve_env_placeholders(self._config.headers))
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    @staticmethod
    def _parse_sse_json(body: str, expected_id: int | None) -> dict[str, Any]:
        last_msg: dict[str, Any] = {}
        data_lines: list[str] = []
        for raw_line in body.splitlines():
            line = raw_line.strip()
            if line.startswith("data:"):
                data_lines.append(line[5:].strip())
            elif not line and data_lines:
                raw_json = "\n".join(data_lines)
                data_lines.clear()
                try:
                    parsed = json.loads(raw_json)
                    if isinstance(parsed, dict):
                        last_msg = parsed
                        if expected_id is not None and parsed.get("id") == expected_id:
                            return parsed
                except json.JSONDecodeError:
                    continue
        if data_lines:
            try:
                parsed = json.loads("\n".join(data_lines))
                if isinstance(parsed, dict):
                    last_msg = parsed
            except json.JSONDecodeError:
                pass
        return last_msg

    def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        if not self.is_connected or self._client is None or not self._config.url:
            raise MCPTransportError(f"MCP HTTP server '{self._config.name}' is not connected.")

        with self._lock:
            req_id = self._next_id
            self._next_id += 1

        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
        }
        if params is not None:
            payload["params"] = params

        try:
            resp = self._client.post(
                self._config.url,
                json=payload,
                headers=self._build_headers(),
                timeout=timeout or self._config.timeout_seconds,
            )
            resp.raise_for_status()
        except Exception as exc:
            raise MCPTransportError(
                f"MCP HTTP request '{method}' failed: {SecretSanitizer.sanitize_text(str(exc))}"
            ) from exc

        sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
        if sid:
            self._session_id = sid

        content_type = (resp.headers.get("content-type") or "").lower()
        if "text/event-stream" in content_type:
            parsed = self._parse_sse_json(resp.text, req_id)
        else:
            try:
                parsed = resp.json()
            except Exception as exc:
                raise MCPTransportError(f"Invalid JSON from MCP HTTP server: {exc}") from exc

        if not isinstance(parsed, dict):
            raise MCPTransportError("MCP HTTP server returned non-object JSON-RPC payload.")
        if "error" in parsed and parsed["error"] is not None:
            err = parsed["error"]
            err_msg = err.get("message") if isinstance(err, dict) else str(err)
            raise MCPTransportError(f"MCP error ({method}): {SecretSanitizer.sanitize_text(str(err_msg))}")

        result = parsed.get("result")
        return result if isinstance(result, dict) else {}

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        if not self.is_connected or self._client is None or not self._config.url:
            raise MCPTransportError(f"MCP HTTP server '{self._config.name}' is not connected.")
        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "method": method,
        }
        if params is not None:
            payload["params"] = params
        try:
            resp = self._client.post(
                self._config.url,
                json=payload,
                headers=self._build_headers(),
                timeout=self._config.timeout_seconds,
            )
            if resp.status_code not in (200, 202, 204):
                resp.raise_for_status()
        except Exception as exc:
            raise MCPTransportError(
                f"MCP HTTP notification '{method}' failed: {SecretSanitizer.sanitize_text(str(exc))}"
            ) from exc

    def close(self) -> None:
        self._connected = False
        self._session_id = None
        if self._client is not None and self._external_client is None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None
