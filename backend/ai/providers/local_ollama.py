"""Local Ollama provider implementation behind the generic AIProvider interface."""

from __future__ import annotations

import json
from typing import Any, Iterator
import httpx
from pydantic import BaseModel

from backend.ai.base import AIProvider
from backend.ai.types import (
    AIProviderError,
    ProviderTimeoutError,
    ProviderType,
    ProviderUnavailableError,
)
from backend.core.logging import get_logger

logger = get_logger(__name__)


class LocalOllamaProvider(AIProvider):
    """Local LLM provider connecting to Ollama via HTTP REST."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        model_name: str = "llama3.2:latest",
        assistant_name: str = "Hey Luck",
        timeout_sec: float = 30.0,
    ) -> None:
        self._base_url = (base_url or "http://127.0.0.1:11434").rstrip("/")
        self._model_name = model_name or "llama3.2:latest"
        self._assistant_name = assistant_name
        self._timeout_sec = float(timeout_sec)
        self._system_instruction = self._build_system_prompt()

    @property
    def provider_type(self) -> ProviderType:
        return ProviderType.LOCAL

    @property
    def provider_name(self) -> str:
        return "ollama"

    @property
    def model_name(self) -> str:
        return self._model_name

    def is_available(self) -> bool:
        """Check if local Ollama daemon is active and responding."""
        try:
            with httpx.Client(timeout=1.5) as client:
                res = client.get(f"{self._base_url}/api/tags")
                return res.status_code == 200
        except Exception:
            return False

    def _build_system_prompt(self) -> str:
        name = self._assistant_name
        return (
            f"You are {name}, a multilingual AI voice assistant running locally. "
            "ALWAYS reply in the same language the user just used. "
            "If they write/speak Telugu, reply in Telugu script (తెలుగు లిపి). "
            "If they use Hindi, reply in Devanagari. "
            "If they use English, reply in clear English. "
            "Keep replies short for voice (1–3 sentences) unless they ask for detail. "
            "Be warm, concise, and direct."
        )

    def _build_messages(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        memory_brief: str | None = None,
    ) -> list[dict[str, str]]:
        messages = [{"role": "system", "content": self._compose_system_prompt(memory_brief)}]
        for turn in history or []:
            role = turn.get("role", "user")
            content = turn.get("content", "")
            if content:
                messages.append({"role": "user" if role == "user" else "assistant", "content": content})
        messages.append({"role": "user", "content": message})
        return messages

    def _compose_system_prompt(self, memory_brief: str | None) -> str:
        if not memory_brief or not memory_brief.strip():
            return self._system_instruction
        return (
            f"{self._system_instruction}\n\n"
            f"User Context:\n{memory_brief.strip()}"
        )

    def generate_reply(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        memory_brief: str | None = None,
        tools: list[dict[str, Any]] | None = None,
    ) -> tuple[str | None, list[dict[str, Any]]]:
        cleaned = (message or "").strip()
        if not cleaned:
            raise AIProviderError("Message cannot be empty.")

        messages = self._build_messages(cleaned, history, memory_brief)
        payload: dict[str, Any] = {
            "model": self._model_name,
            "messages": messages,
            "stream": False,
        }

        # If tools provided and supported
        if tools:
            payload["tools"] = tools

        try:
            with httpx.Client(timeout=self._timeout_sec) as client:
                res = client.post(f"{self._base_url}/api/chat", json=payload)
                if res.status_code != 200:
                    raise AIProviderError(f"Ollama error ({res.status_code}): {res.text}")
                data = res.json()
        except httpx.ConnectError as exc:
            raise ProviderUnavailableError(f"Cannot connect to local Ollama at {self._base_url}: {exc}") from exc
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(f"Local Ollama timed out after {self._timeout_sec}s") from exc
        except Exception as exc:
            raise AIProviderError(f"Local Ollama generation error: {exc}") from exc

        msg_obj = data.get("message") or {}
        text = (msg_obj.get("content") or "").strip()
        tool_calls_raw = msg_obj.get("tool_calls") or []

        function_calls: list[dict[str, Any]] = []
        for tc in tool_calls_raw:
            fn = tc.get("function") or {}
            function_calls.append({
                "name": fn.get("name", ""),
                "args": fn.get("arguments", {}),
            })

        if not text and not function_calls:
            raise AIProviderError("Local Ollama returned an empty reply.")

        return (text if text else None, function_calls)

    def generate_reply_stream(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        memory_brief: str | None = None,
    ) -> Iterator[str]:
        cleaned = (message or "").strip()
        if not cleaned:
            raise AIProviderError("Message cannot be empty.")

        messages = self._build_messages(cleaned, history, memory_brief)
        payload: dict[str, Any] = {
            "model": self._model_name,
            "messages": messages,
            "stream": True,
        }

        buffer = ""
        try:
            with httpx.Client(timeout=self._timeout_sec) as client:
                with client.stream("POST", f"{self._base_url}/api/chat", json=payload) as response:
                    if response.status_code != 200:
                        raise AIProviderError(f"Ollama stream error ({response.status_code})")
                    for line in response.iter_lines():
                        if not line:
                            continue
                        try:
                            chunk_data = json.loads(line)
                            delta = chunk_data.get("message", {}).get("content", "")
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
        except httpx.ConnectError as exc:
            raise ProviderUnavailableError(f"Cannot connect to local Ollama at {self._base_url}: {exc}") from exc
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(f"Local Ollama streaming timed out: {exc}") from exc
        except Exception as exc:
            raise AIProviderError(f"Local Ollama streaming error: {exc}") from exc

    def generate_structured(
        self,
        prompt: str,
        response_schema: type[BaseModel],
    ) -> str:
        cleaned = (prompt or "").strip()
        if not cleaned:
            raise AIProviderError("Prompt cannot be empty.")

        schema_dict = response_schema.model_json_schema()
        payload = {
            "model": self._model_name,
            "messages": [
                {
                    "role": "system",
                    "content": f"You are a strict JSON extractor. Conform exactly to this JSON schema: {json.dumps(schema_dict)}",
                },
                {"role": "user", "content": cleaned},
            ],
            "format": "json",
            "stream": False,
        }

        try:
            with httpx.Client(timeout=self._timeout_sec) as client:
                res = client.post(f"{self._base_url}/api/chat", json=payload)
                if res.status_code != 200:
                    raise AIProviderError(f"Ollama structured error ({res.status_code}): {res.text}")
                data = res.json()
        except httpx.ConnectError as exc:
            raise ProviderUnavailableError(f"Cannot connect to local Ollama at {self._base_url}: {exc}") from exc
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(f"Local Ollama structured timed out: {exc}") from exc
        except Exception as exc:
            raise AIProviderError(f"Local Ollama structured call failed: {exc}") from exc

        content = data.get("message", {}).get("content", "").strip()
        if not content:
            raise AIProviderError("Ollama returned empty structured output.")
        return content

    def analyze_image(
        self,
        image_bytes: bytes,
        prompt: str,
        *,
        mime_type: str = "image/jpeg",
    ) -> str:
        """Analyze image locally using Ollama multimodal vision models (e.g. llava, llama3.2-vision)."""
        import base64

        cleaned_prompt = (prompt or "").strip()
        if not cleaned_prompt:
            cleaned_prompt = "Describe the visible objects, text, colors, and scene. If something is unclear, explicitly say what cannot be determined."

        b64_image = base64.b64encode(image_bytes).decode("utf-8")
        payload = {
            "model": self._model_name,
            "prompt": cleaned_prompt,
            "images": [b64_image],
            "stream": False,
        }

        try:
            with httpx.Client(timeout=self._timeout_sec) as client:
                res = client.post(f"{self._base_url}/api/generate", json=payload)
                if res.status_code != 200:
                    raise AIProviderError(f"Ollama vision error ({res.status_code}): {res.text}")
                data = res.json()
        except httpx.ConnectError as exc:
            raise ProviderUnavailableError(f"Cannot connect to local Ollama at {self._base_url}: {exc}") from exc
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(f"Local Ollama vision timed out: {exc}") from exc
        except Exception as exc:
            raise AIProviderError(f"Local Ollama vision call failed: {exc}") from exc

        content = data.get("response", "").strip()
        if not content:
            raise AIProviderError("Ollama returned empty vision output.")
        return content
