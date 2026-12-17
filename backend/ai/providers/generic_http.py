"""Generic HTTP OpenAI-compatible provider implementation (works for Local or Cloud)."""

from __future__ import annotations

import json
from typing import Any, Iterator
import httpx
from pydantic import BaseModel

from backend.ai.base import AIProvider
from backend.ai.types import (
    AIProviderError,
    ProviderMetadata,
    ProviderTimeoutError,
    ProviderType,
    ProviderUnavailableError,
)
from backend.core.logging import get_logger

logger = get_logger(__name__)


class GenericHTTPProvider(AIProvider):
    """Generic OpenAI-compatible HTTP client provider."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:1234/v1",
        api_key: str = "",
        model_name: str = "default",
        provider_type: ProviderType = ProviderType.LOCAL,
        provider_name: str = "generic_http",
        assistant_name: str = "Hey Luck",
        timeout_sec: float = 30.0,
        supports_tools: bool = True,
    ) -> None:
        self._base_url = (base_url or "http://127.0.0.1:1234/v1").rstrip("/")
        self._api_key = api_key or ""
        self._model_name = model_name or "default"
        self._provider_type = provider_type
        self._provider_name = provider_name
        self._assistant_name = assistant_name
        self._timeout_sec = float(timeout_sec)
        self._supports_tools = bool(supports_tools)
        self._last_used_model = self._model_name

    @property
    def supports_tools(self) -> bool:
        return self._supports_tools

    @property
    def tool_schema_format(self) -> str:
        return "openai" if self._supports_tools else "none"

    @property
    def provider_type(self) -> ProviderType:
        return self._provider_type

    @property
    def provider_name(self) -> str:
        return self._provider_name

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def supports_vision(self) -> bool:
        return False

    def get_metadata(
        self,
        latency: float = 0.0,
        fallback_used: bool = False,
        success: bool = True,
        error: str | None = None,
    ) -> ProviderMetadata:
        return ProviderMetadata(
            provider_type=self.provider_type.value,
            provider_name=self.provider_name,
            model=self._last_used_model or self._model_name,
            latency=latency,
            fallback_used=fallback_used,
            success=success,
            error=error,
        )

    def is_available(self) -> bool:
        try:
            headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
            with httpx.Client(timeout=1.5) as client:
                res = client.get(f"{self._base_url}/models", headers=headers)
                return res.status_code == 200
        except Exception:
            return False

    def _get_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def generate_reply(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        memory_brief: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        *,
        model_override: str | None = None,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
        timeout_sec: float | None = None,
    ) -> tuple[str | None, list[dict[str, Any]]]:
        cleaned = (message or "").strip()
        if not cleaned:
            raise AIProviderError("Message cannot be empty.")

        target_model = (model_override or "").strip() or self._model_name
        effective_timeout = float(timeout_sec) if timeout_sec is not None else self._timeout_sec
        self._last_used_model = target_model

        messages = []
        if memory_brief:
            messages.append({"role": "system", "content": f"Context facts:\n{memory_brief.strip()}"})
        for turn in history or []:
            if turn.get("content"):
                messages.append({"role": turn.get("role", "user"), "content": turn["content"]})
        messages.append({"role": "user", "content": cleaned})

        payload: dict[str, Any] = {
            "model": target_model,
            "messages": messages,
            "stream": False,
        }
        if temperature is not None:
            payload["temperature"] = float(temperature)
        if max_output_tokens is not None:
            payload["max_tokens"] = int(max_output_tokens)
        if tools:
            if not self._supports_tools:
                raise NotImplementedError(
                    f"Provider '{self._provider_name}' does not support tool calling."
                )
            from backend.tools.tool_schema import normalize_tools_for_openai
            openai_tools = normalize_tools_for_openai(tools)
            if openai_tools:
                payload["tools"] = openai_tools

        try:
            with httpx.Client(timeout=effective_timeout) as client:
                res = client.post(f"{self._base_url}/chat/completions", headers=self._get_headers(), json=payload)
                if res.status_code != 200:
                    raise AIProviderError(f"HTTP Provider error ({res.status_code}): {res.text}")
                data = res.json()
        except httpx.ConnectError as exc:
            raise ProviderUnavailableError(f"Cannot connect to {self._base_url}: {exc}") from exc
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(f"Provider timed out after {effective_timeout}s") from exc
        except AIProviderError:
            raise
        except Exception as exc:
            raise AIProviderError(f"Provider generation error: {exc}") from exc

        choices = data.get("choices") or []
        if not choices:
            raise AIProviderError("Provider returned no choices.")

        msg = choices[0].get("message") or {}
        text = (msg.get("content") or "").strip()
        raw_calls = msg.get("tool_calls") or []
        function_calls: list[dict[str, Any]] = []
        for tc in raw_calls:
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments", {})
            if isinstance(raw_args, str):
                try:
                    raw_args = json.loads(raw_args) if raw_args.strip() else {}
                except json.JSONDecodeError:
                    raw_args = {}
            elif not isinstance(raw_args, dict):
                raw_args = {}
            function_calls.append({
                "name": fn.get("name", ""),
                "args": raw_args,
            })

        return (text if text else None, function_calls)

    def generate_reply_stream(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        memory_brief: str | None = None,
        *,
        model_override: str | None = None,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
        timeout_sec: float | None = None,
    ) -> Iterator[str]:
        cleaned = (message or "").strip()
        if not cleaned:
            raise AIProviderError("Message cannot be empty.")

        target_model = (model_override or "").strip() or self._model_name
        effective_timeout = float(timeout_sec) if timeout_sec is not None else self._timeout_sec
        self._last_used_model = target_model

        messages = []
        if memory_brief:
            messages.append({"role": "system", "content": f"Context facts:\n{memory_brief.strip()}"})
        for turn in history or []:
            if turn.get("content"):
                messages.append({"role": turn.get("role", "user"), "content": turn["content"]})
        messages.append({"role": "user", "content": cleaned})

        payload: dict[str, Any] = {
            "model": target_model,
            "messages": messages,
            "stream": True,
        }
        if temperature is not None:
            payload["temperature"] = float(temperature)
        if max_output_tokens is not None:
            payload["max_tokens"] = int(max_output_tokens)

        buffer = ""
        try:
            with httpx.Client(timeout=effective_timeout) as client:
                with client.stream("POST", f"{self._base_url}/chat/completions", headers=self._get_headers(), json=payload) as response:
                    if response.status_code != 200:
                        raise AIProviderError(f"Stream error ({response.status_code})")
                    for line in response.iter_lines():
                        if not line or not line.startswith("data: "):
                            continue
                        data_str = line[6:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                            delta = chunk["choices"][0].get("delta", {}).get("content", "")
                        except Exception:
                            continue
                        if delta:
                            buffer += delta
                            while any(punct in buffer for punct in [". ", "! ", "? ", "\n"]):
                                indices = [buffer.find(p) for p in [". ", "! ", "? ", "\n"] if buffer.find(p) != -1]
                                if not indices:
                                    break
                                min_idx = min(indices)
                                chunk_to_yield = buffer[: min_idx + 1].strip()
                                buffer = buffer[min_idx + 1 :]
                                if chunk_to_yield:
                                    yield chunk_to_yield
            if buffer.strip():
                yield buffer.strip()
        except Exception as exc:
            raise AIProviderError(f"Streaming error: {exc}") from exc

    def generate_structured(
        self,
        prompt: str,
        response_schema: type[BaseModel],
        *,
        model_override: str | None = None,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
        timeout_sec: float | None = None,
    ) -> str:
        cleaned = (prompt or "").strip()
        if not cleaned:
            raise AIProviderError("Prompt cannot be empty.")

        target_model = (model_override or "").strip() or self._model_name
        effective_timeout = float(timeout_sec) if timeout_sec is not None else self._timeout_sec
        self._last_used_model = target_model

        schema = response_schema.model_json_schema()
        payload: dict[str, Any] = {
            "model": target_model,
            "messages": [
                {"role": "system", "content": f"Output valid JSON conforming to: {json.dumps(schema)}"},
                {"role": "user", "content": cleaned},
            ],
            "response_format": {"type": "json_object"},
            "stream": False,
        }
        if temperature is not None:
            payload["temperature"] = float(temperature)
        if max_output_tokens is not None:
            payload["max_tokens"] = int(max_output_tokens)

        try:
            with httpx.Client(timeout=effective_timeout) as client:
                res = client.post(f"{self._base_url}/chat/completions", headers=self._get_headers(), json=payload)
                if res.status_code != 200:
                    raise AIProviderError(f"Structured error ({res.status_code}): {res.text}")
                data = res.json()
        except Exception as exc:
            raise AIProviderError(f"Structured call error: {exc}") from exc

        choices = data.get("choices") or []
        if not choices:
            raise AIProviderError("No choices returned.")
        return choices[0].get("message", {}).get("content", "").strip()
