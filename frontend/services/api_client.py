"""HTTP client for the local Hey Luck FastAPI brain with SSE streaming support."""

from __future__ import annotations

from typing import Any, Iterator

import httpx

from backend.core.config import get_settings
from backend.core.logging import get_logger

logger = get_logger(__name__)


class APIClientError(Exception):
    """Raised when the backend cannot be reached or returns an error."""


class APIClient:
    """Wrapper around POST /api/v1/chat and POST /api/v1/chat/stream."""

    def __init__(self, base_url: str | None = None, timeout: float = 60.0) -> None:
        settings = get_settings()
        self._base_url = (base_url or settings.api_base_url).rstrip("/")
        self._timeout = timeout

    def health(self) -> bool:
        """Return True if GET /health succeeds."""
        try:
            with httpx.Client(timeout=5.0) as client:
                response = client.get(f"{self._base_url}/health")
                return response.status_code == 200
        except httpx.HTTPError:
            return False

    def chat(
        self,
        message: str,
        history: list[dict[str, Any]] | None = None,
        language: str | None = None,
    ) -> str:
        """Send user text (+ optional session history); return assistant reply."""
        reply, _ = self.chat_detailed(message, history=history, language=language)
        return reply

    def chat_detailed(
        self,
        message: str,
        history: list[dict[str, Any]] | None = None,
        language: str | None = None,
    ) -> tuple[str, list[str]]:
        """Send user text; return assistant reply and list of tools executed."""
        url = f"{self._base_url}/api/v1/chat"
        payload: dict[str, Any] = {"message": message, "history": history or []}
        if language:
            payload["language"] = language
        try:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.post(url, json=payload)
        except httpx.TimeoutException as exc:
            raise APIClientError(
                "The assistant brain timed out. Is Gemini slow or the backend hung?"
            ) from exc
        except httpx.HTTPError as exc:
            raise APIClientError(
                "Cannot reach the Hey Luck backend. Start it with: "
                "python scripts/run_backend.py"
            ) from exc

        if response.status_code >= 400:
            detail = _extract_detail(response)
            raise APIClientError(detail or f"Backend error HTTP {response.status_code}")

        data = response.json()
        reply = (data.get("reply") or "").strip()
        if not reply:
            raise APIClientError("Backend returned an empty reply.")
        tools_used = data.get("tools_used") or []
        logger.info("Chat OK (reply chars=%s, tools=%s)", len(reply), tools_used)
        return reply, tools_used

    def chat_stream(
        self,
        message: str,
        history: list[dict[str, Any]] | None = None,
        language: str | None = None,
    ) -> Iterator[str]:
        """Stream sentence text chunks from backend over HTTP SSE."""
        url = f"{self._base_url}/api/v1/chat/stream"
        payload: dict[str, Any] = {"message": message, "history": history or []}
        if language:
            payload["language"] = language
        try:
            with httpx.Client(timeout=self._timeout) as client:
                with client.stream("POST", url, json=payload) as response:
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
