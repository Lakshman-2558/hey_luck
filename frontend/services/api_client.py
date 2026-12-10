"""HTTP client for the local Hey Luck FastAPI brain with SSE streaming support."""

from __future__ import annotations

import os
import threading
import time
from typing import Any, Iterator
from urllib.parse import urlparse

import httpx

from backend.core.config import get_settings
from backend.core.logging import get_logger
from backend.devices.identity import (
    LocalDeviceIdentity,
    load_or_create_desktop_identity,
    save_desktop_identity,
)
from backend.security.token_auth import load_local_bootstrap_secret, mint_signed_token

logger = get_logger(__name__)


class APIClientError(Exception):
    """Raised when the backend cannot be reached or returns an error."""


class APIClient:
    """Wrapper around POST /api/v1/chat and POST /api/v1/chat/stream."""

    def __init__(
        self,
        base_url: str | None = None,
        timeout: float = 60.0,
        api_token: str | None = None,
        session_id: str | None = None,
        device_identity: LocalDeviceIdentity | None = None,
    ) -> None:
        settings = get_settings()
        self._base_url = (base_url or settings.api_base_url).rstrip("/")
        self._timeout = timeout
        self._explicit_token = (api_token or "").strip() or None
        self._cached_token: str | None = None
        self._cached_token_exp: float = 0.0
        self._session_id: str | None = (session_id or "").strip() or None
        self._last_chat_response: dict[str, Any] = {}
        self._device_identity = device_identity or load_or_create_desktop_identity()
        self._device_registered: bool = False
        self._heartbeat_stop = threading.Event()
        self._heartbeat_thread: threading.Thread | None = None
        self._heartbeat_lock = threading.Lock()

    @property
    def device_id(self) -> str:
        """Return persistent UUID for this local desktop client."""
        return self._device_identity.device_id

    @property
    def device_identity(self) -> LocalDeviceIdentity:
        return self._device_identity

    @property
    def session_id(self) -> str | None:
        """Return the active persistent backend session ID held by this client."""
        return self._session_id

    @session_id.setter
    def session_id(self, value: str | None) -> None:
        self._session_id = (value or "").strip() or None

    @property
    def last_chat_response(self) -> dict[str, Any]:
        """Return the full JSON payload from the most recent /api/v1/chat call."""
        return dict(self._last_chat_response)

    def _is_loopback_target(self) -> bool:
        host = (urlparse(self._base_url).hostname or "").lower()
        return host in ("127.0.0.1", "localhost", "::1")

    def _get_auth_headers(self) -> dict[str, str]:
        if self._explicit_token:
            headers = {"Authorization": f"Bearer {self._explicit_token}"}
            if self._device_registered:
                headers["X-Device-Id"] = self._device_identity.device_id
            return headers

        now = time.time()
        if self._cached_token and now < (self._cached_token_exp - 30.0):
            headers = {"Authorization": f"Bearer {self._cached_token}"}
            if self._device_registered:
                headers["X-Device-Id"] = self._device_identity.device_id
            return headers

        settings = get_settings()
        secret = (os.environ.get("HEY_LUCK_API_KEY") or getattr(settings, "mobile_api_key", "") or "").strip()
        if not secret and self._is_loopback_target():
            secret = (load_local_bootstrap_secret(create_if_missing=True) or "").strip()

        if not secret:
            return {}

        ttl = 3600
        token, _ = mint_signed_token(
            secret,
            subject="desktop",
            scope="desktop",
            ttl_seconds=ttl,
            now=now,
            owner="local",
        )
        self._cached_token = token
        self._cached_token_exp = now + ttl
        self._device_registered = False
        return {"Authorization": f"Bearer {token}"}

    def health(self) -> bool:
        """Return True if GET /health succeeds."""
        try:
            with httpx.Client(timeout=5.0) as client:
                response = client.get(f"{self._base_url}/health")
                return response.status_code == 200
        except httpx.HTTPError:
            return False

    def create_session(self, title: str | None = None, session_id: str | None = None) -> dict[str, Any]:
        """Create and bind a persistent session on the backend."""
        payload: dict[str, Any] = {}
        if title:
            payload["title"] = title
        if session_id:
            payload["session_id"] = session_id
        data = self._request_json("POST", "/api/v1/sessions", payload=payload)
        if isinstance(data, dict) and data.get("session_id"):
            self._session_id = str(data["session_id"])
        return data

    def list_sessions(
        self,
        *,
        status: str | None = None,
        include_archived: bool = False,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """List persistent sessions owned by the desktop/mobile user (active by default)."""
        params: dict[str, Any] = {"include_archived": include_archived, "limit": limit}
        if status:
            params["status"] = status
        data = self._request_json("GET", "/api/v1/sessions", params=params)
        return list(data) if isinstance(data, list) else []

    def list_archived_sessions(self, *, limit: int = 50) -> list[dict[str, Any]]:
        """List only archived sessions owned by the desktop/mobile user."""
        data = self._request_json("GET", "/api/v1/sessions/archived", params={"limit": limit})
        return list(data) if isinstance(data, list) else []

    def get_session(self, session_id: str) -> dict[str, Any]:
        """Fetch session metadata, history, and task state."""
        return self._request_json("GET", f"/api/v1/sessions/{session_id}")

    def resume_session(self, session_id: str) -> dict[str, Any]:
        """Resume an existing persistent session and bind this client to it."""
        data = self._request_json("POST", f"/api/v1/sessions/{session_id}/resume")
        if isinstance(data, dict) and data.get("session_id"):
            self._session_id = str(data["session_id"])
        return data

    def get_session_history(self, session_id: str) -> list[dict[str, Any]]:
        """Fetch chronological turns for a persistent session."""
        data = self._request_json("GET", f"/api/v1/sessions/{session_id}/history")
        return list(data) if isinstance(data, list) else []

    def rename_session(self, session_id: str, title: str) -> dict[str, Any]:
        """Rename an owned persistent session."""
        return self._request_json("PATCH", f"/api/v1/sessions/{session_id}", payload={"title": title})

    def archive_session(self, session_id: str) -> dict[str, Any]:
        """Archive a persistent session on the backend."""
        data = self._request_json("POST", f"/api/v1/sessions/{session_id}/archive")
        if self._session_id == session_id:
            self._session_id = None
        return data

    def unarchive_session(self, session_id: str) -> dict[str, Any]:
        """Restore an archived session back to the active list."""
        return self._request_json("POST", f"/api/v1/sessions/{session_id}/unarchive")

    def delete_session(self, session_id: str) -> dict[str, Any]:
        """Permanently delete a persistent session and its turns."""
        data = self._request_json("DELETE", f"/api/v1/sessions/{session_id}")
        if self._session_id == session_id:
            self._session_id = None
        return data

    # ── Device Identity, Pairing, Heartbeat & Registry ────────────────────────

    def register_desktop_device(self) -> dict[str, Any]:
        """Register this desktop's persistent device identity and store its device-bound token."""
        ident = self._device_identity
        data = self._request_json(
            "POST",
            "/api/v1/devices/register",
            payload={
                "device_id": ident.device_id,
                "device_name": ident.device_name,
                "device_type": ident.device_type,
                "platform_os": ident.platform_os,
                "platform_arch": ident.platform_arch,
                "app_version": ident.app_version,
                "capabilities": list(ident.capabilities),
            },
        )
        if isinstance(data, dict) and data.get("token"):
            ttl = int(data.get("expires_in") or 3600)
            self._cached_token = str(data["token"])
            self._cached_token_exp = time.time() + ttl
            self._explicit_token = None
            self._device_registered = True
        return data if isinstance(data, dict) else {}

    def create_pairing_code(self, *, ttl_seconds: int | None = None) -> dict[str, Any]:
        """Create a short-lived one-time pairing challenge for another device."""
        payload = {"ttl_seconds": ttl_seconds} if ttl_seconds is not None else {}
        data = self._request_json("POST", "/api/v1/devices/pairing-code", payload=payload)
        return data if isinstance(data, dict) else {}

    def list_devices(self, *, include_revoked: bool = True) -> list[dict[str, Any]]:
        """List all registered devices belonging to the authenticated owner."""
        data = self._request_json(
            "GET",
            "/api/v1/devices",
            params={"include_revoked": include_revoked},
        )
        return list(data) if isinstance(data, list) else []

    def rename_device(self, device_id: str, device_name: str) -> dict[str, Any]:
        """Update a device's human-readable name cleanly."""
        data = self._request_json(
            "PATCH",
            f"/api/v1/devices/{device_id}",
            payload={"device_name": device_name},
        )
        if isinstance(data, dict) and device_id == self._device_identity.device_id and data.get("device_name"):
            self._device_identity.device_name = str(data["device_name"])
            save_desktop_identity(self._device_identity)
        return data if isinstance(data, dict) else {}

    def send_heartbeat(self, *, connection_status: str = "online") -> dict[str, Any] | None:
        """Report presence for this desktop device."""
        try:
            data = self._request_json(
                "POST",
                f"/api/v1/devices/{self._device_identity.device_id}/heartbeat",
                payload={"connection_status": connection_status},
            )
            return data if isinstance(data, dict) else None
        except APIClientError:
            return None

    def revoke_device(self, device_id: str, *, reason: str = "Revoked by user") -> dict[str, Any]:
        """Revoke access for a registered device immediately."""
        data = self._request_json(
            "POST",
            f"/api/v1/devices/{device_id}/revoke",
            payload={"reason": reason},
        )
        if device_id == self._device_identity.device_id:
            self._cached_token = None
            self._device_registered = False
        return data if isinstance(data, dict) else {}

    def remove_device(self, device_id: str) -> dict[str, Any]:
        """Remove a device from the persistent registry."""
        data = self._request_json("DELETE", f"/api/v1/devices/{device_id}")
        if device_id == self._device_identity.device_id:
            self._cached_token = None
            self._device_registered = False
        return data if isinstance(data, dict) else {}

    def start_heartbeat(self, interval_seconds: float | None = None) -> None:
        """Register desktop device and start periodic background presence heartbeat."""
        interval = float(
            interval_seconds
            if interval_seconds is not None
            else getattr(get_settings(), "device_heartbeat_interval_seconds", 30)
        )
        interval = max(5.0, interval)

        with self._heartbeat_lock:
            if self._heartbeat_thread is not None and self._heartbeat_thread.is_alive():
                return
            self._heartbeat_stop.clear()

            def _loop() -> None:
                try:
                    self.register_desktop_device()
                except Exception as exc:
                    logger.debug("Desktop initial device registration deferred: %s", exc)
                while not self._heartbeat_stop.wait(timeout=interval):
                    try:
                        if not self._device_registered:
                            self.register_desktop_device()
                        else:
                            self.send_heartbeat(connection_status="online")
                    except Exception as exc:
                        logger.debug("Desktop heartbeat iteration notice: %s", exc)

            self._heartbeat_thread = threading.Thread(
                target=_loop,
                name="DesktopDeviceHeartbeat",
                daemon=True,
            )
            self._heartbeat_thread.start()

    def stop_heartbeat(self, *, send_offline: bool = True) -> None:
        """Stop periodic heartbeat safely and mark desktop device offline cleanly."""
        self._heartbeat_stop.set()
        if send_offline and self._device_registered:
            self.send_heartbeat(connection_status="offline")
        th = self._heartbeat_thread
        if th is not None and th.is_alive() and th is not threading.current_thread():
            try:
                th.join(timeout=1.5)
            except Exception:
                pass
        self._heartbeat_thread = None

    def close(self) -> None:
        """Release background heartbeat cleanly."""
        self.stop_heartbeat(send_offline=True)

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        url = f"{self._base_url}{path}"
        try:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.request(
                    method,
                    url,
                    json=payload,
                    params=params,
                    headers=self._get_auth_headers(),
                )
        except httpx.TimeoutException as exc:
            raise APIClientError("The backend request timed out.") from exc
        except httpx.HTTPError as exc:
            raise APIClientError(
                "Cannot reach the Hey Luck backend. Start it with: "
                "python scripts/run_backend.py"
            ) from exc

        if response.status_code == 401:
            self._cached_token = None
            raise APIClientError("Authentication failed or token expired. Check HEY_LUCK_API_KEY.")
        if response.status_code == 429:
            raise APIClientError("Too many requests. Please wait a moment and retry.")
        if response.status_code >= 400:
            detail = _extract_detail(response)
            raise APIClientError(detail or f"Backend error HTTP {response.status_code}")
        return response.json()

    def chat(
        self,
        message: str,
        history: list[dict[str, Any]] | None = None,
        language: str | None = None,
        session_id: str | None = None,
        client_message_id: str | None = None,
    ) -> str:
        """Send user text (+ optional session history); return assistant reply."""
        reply, _ = self.chat_detailed(
            message,
            history=history,
            language=language,
            session_id=session_id,
            client_message_id=client_message_id,
        )
        return reply

    def chat_detailed(
        self,
        message: str,
        history: list[dict[str, Any]] | None = None,
        language: str | None = None,
        session_id: str | None = None,
        client_message_id: str | None = None,
    ) -> tuple[str, list[str]]:
        """Send user text; return assistant reply and list of tools executed."""
        url = f"{self._base_url}/api/v1/chat"
        resolved_sid = (session_id or self._session_id or "").strip() or None
        payload: dict[str, Any] = {"message": message, "history": history or []}
        if language:
            payload["language"] = language
        if resolved_sid:
            payload["session_id"] = resolved_sid
        if client_message_id:
            payload["client_message_id"] = client_message_id
        try:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.post(url, json=payload, headers=self._get_auth_headers())
        except httpx.TimeoutException as exc:
            raise APIClientError(
                "The assistant brain timed out. Is Gemini slow or the backend hung?"
            ) from exc
        except httpx.HTTPError as exc:
            raise APIClientError(
                "Cannot reach the Hey Luck backend. Start it with: "
                "python scripts/run_backend.py"
            ) from exc

        if response.status_code == 401:
            self._cached_token = None
            raise APIClientError("Authentication failed or token expired. Check HEY_LUCK_API_KEY.")
        if response.status_code == 429:
            raise APIClientError("Too many requests. Please wait a moment and retry.")
        if response.status_code >= 400:
            detail = _extract_detail(response)
            raise APIClientError(detail or f"Backend error HTTP {response.status_code}")

        data = response.json()
        self._last_chat_response = data if isinstance(data, dict) else {}
        if isinstance(data, dict) and data.get("session_id"):
            self._session_id = str(data["session_id"])
        reply = (data.get("reply") or "").strip()
        if not reply:
            raise APIClientError("Backend returned an empty reply.")
        tools_used = data.get("tools_used") or []
        logger.info("Chat OK (session=%s, reply chars=%s, tools=%s)", self._session_id, len(reply), tools_used)
        return reply, tools_used

    def chat_stream(
        self,
        message: str,
        history: list[dict[str, Any]] | None = None,
        language: str | None = None,
        session_id: str | None = None,
        client_message_id: str | None = None,
    ) -> Iterator[str]:
        """Stream sentence text chunks from backend over HTTP SSE."""
        url = f"{self._base_url}/api/v1/chat/stream"
        resolved_sid = (session_id or self._session_id or "").strip() or None
        payload: dict[str, Any] = {"message": message, "history": history or []}
        if language:
            payload["language"] = language
        if resolved_sid:
            payload["session_id"] = resolved_sid
        if client_message_id:
            payload["client_message_id"] = client_message_id
        try:
            with httpx.Client(timeout=self._timeout) as client:
                with client.stream("POST", url, json=payload, headers=self._get_auth_headers()) as response:
                    if response.status_code == 401:
                        self._cached_token = None
                        raise APIClientError("Authentication failed or token expired. Check HEY_LUCK_API_KEY.")
                    if response.status_code == 429:
                        raise APIClientError("Too many requests. Please wait a moment and retry.")
                    if response.status_code >= 400:
                        detail = _extract_detail(response)
                        raise APIClientError(detail or f"Backend error HTTP {response.status_code}")
                    for line in response.iter_lines():
                        if line and line.startswith("data: "):
                            text_chunk = line[6:].strip()
                            if text_chunk:
                                yield text_chunk
        except httpx.TimeoutException as exc:
            raise APIClientError("Streaming brain response timed out.") from exc
        except httpx.HTTPError as exc:
            raise APIClientError(f"Cannot reach backend stream: {exc}") from exc


def _extract_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return response.text.strip()
    detail = payload.get("detail")
    if isinstance(detail, list):
        return "; ".join(str(item) for item in detail)
    if detail is not None:
        return str(detail)
    return response.text.strip()
