"""Comprehensive Phase 1 unit & integration tests for capability-based model routing."""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Any, Iterator
from unittest.mock import MagicMock, patch

import pytest
from pydantic import BaseModel, Field

from backend.ai.base import AIProvider
from backend.ai.factory import create_ai_manager
from backend.ai.manager import AIProviderManager
from backend.ai.routing import TaskRouter, build_default_profiles, select_tool_declarations
from backend.ai.providers.cloud_gemini import CloudGeminiProvider
from backend.ai.providers.local_ollama import LocalOllamaProvider
from backend.ai.types import (
    AIMode,
    ModelCapability,
    ModelProfileConfig,
    ModelProfileName,
    ProviderCapabilityError,
    ProviderMetadata,
    ProviderQuotaExceededError,
    ProviderTimeoutError,
    ProviderType,
    ProviderUnavailableError,
)
from backend.core.config import Settings
from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.memory.context.context_manager import ContextManager
from backend.memory.storage.storage import MemoryRepository
from backend.security import PrivacyBlackoutError, PrivacyMode, get_security_manager
from backend.tools.permission_manager import PermissionManager
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import PermissionLevel, ToolResult, ToolSchema
from backend.tools.tools import register_default_tools


class _SampleSchema(BaseModel):
    answer: str = Field(..., description="Structured answer")
    confidence: float = 0.95


class _RecordingProvider(AIProvider):
    """Deterministic local/cloud test double supporting model_override & capabilities."""

    def __init__(
        self,
        *,
        provider_type: ProviderType,
        provider_name: str,
        model_name: str,
        available: bool = True,
        supports_vision: bool = False,
        supports_tools: bool = True,
        supports_streaming: bool = True,
        supports_structured: bool = True,
        supports_reasoning: bool = True,
        supports_coding: bool = True,
        supports_audio: bool = False,
        reply_error: Exception | None = None,
        stream_error: Exception | None = None,
        structured_error: Exception | None = None,
        vision_error: Exception | None = None,
        fixed_reply: str | tuple[str | None, list[dict[str, Any]]] | None = None,
        reply_sequence: list[str | tuple[str | None, list[dict[str, Any]]]] | None = None,
    ) -> None:
        self._provider_type = provider_type
        self._provider_name = provider_name
        self._model_name = model_name
        self._last_used_model = model_name
        self._available = available
        self._supports_vision = supports_vision
        self._supports_tools = supports_tools
        self._supports_streaming = supports_streaming
        self._supports_structured = supports_structured
        self._supports_reasoning = supports_reasoning
        self._supports_coding = supports_coding
        self._supports_audio = supports_audio
        self.reply_error = reply_error
        self.stream_error = stream_error
        self.structured_error = structured_error
        self.vision_error = vision_error
        self.fixed_reply = fixed_reply
        self.reply_sequence = list(reply_sequence or [])
        self.calls: list[dict[str, Any]] = []
        self.stream_calls: list[dict[str, Any]] = []
        self.structured_calls: list[dict[str, Any]] = []
        self.vision_calls: list[dict[str, Any]] = []

    @property
    def supports_vision(self) -> bool:
        return self._supports_vision

    @property
    def supports_tools(self) -> bool:
        return self._supports_tools

    @property
    def supports_streaming(self) -> bool:
        return self._supports_streaming

    @property
    def supports_structured(self) -> bool:
        return self._supports_structured

    @property
    def supports_audio_transcription(self) -> bool:
        return self._supports_audio

    @property
    def provider_type(self) -> ProviderType:
        return self._provider_type

    @property
    def provider_name(self) -> str:
        return self._provider_name

    @property
    def model_name(self) -> str:
        return self._model_name

    def is_available(self) -> bool:
        return self._available

    def supports_capability(self, capability: ModelCapability, *, model_name: str | None = None) -> bool:
        if capability == ModelCapability.VISION:
            return self._supports_vision
        if capability == ModelCapability.AUDIO:
            return self._supports_audio
        if capability == ModelCapability.TOOLS:
            return self._supports_tools
        if capability == ModelCapability.STREAMING:
            return self._supports_streaming
        if capability == ModelCapability.STRUCTURED:
            return self._supports_structured
        if capability == ModelCapability.REASONING:
            return self._supports_reasoning
        if capability == ModelCapability.CODING:
            return self._supports_coding
        return True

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
        used_model = model_override or self._model_name
        self._last_used_model = used_model
        self.calls.append(
            {
                "message": message,
                "tools": tools,
                "tool_count": len(tools or []),
                "model_override": model_override,
                "used_model": used_model,
                "temperature": temperature,
                "max_output_tokens": max_output_tokens,
                "timeout_sec": timeout_sec,
            }
        )
        if self.reply_error is not None:
            raise self.reply_error
        if self.reply_sequence:
            nxt = self.reply_sequence.pop(0)
            return nxt if isinstance(nxt, tuple) else (nxt, [])
        if self.fixed_reply is not None:
            return self.fixed_reply if isinstance(self.fixed_reply, tuple) else (self.fixed_reply, [])
        return f"[{self._provider_name}:{used_model}] reply", []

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
        used_model = model_override or self._model_name
        self._last_used_model = used_model
        self.stream_calls.append(
            {
                "message": message,
                "model_override": model_override,
                "used_model": used_model,
                "temperature": temperature,
                "max_output_tokens": max_output_tokens,
                "timeout_sec": timeout_sec,
            }
        )
        if self.stream_error is not None:
            raise self.stream_error
        yield f"chunk1({self._provider_name}:{used_model}) "
        yield "chunk2"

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
        used_model = model_override or self._model_name
        self._last_used_model = used_model
        self.structured_calls.append(
            {
                "prompt": prompt,
                "schema": response_schema.__name__,
                "used_model": used_model,
                "temperature": temperature,
            }
        )
        if self.structured_error is not None:
            raise self.structured_error
        if response_schema.__name__ == "TurnEvaluation":
            return '{"turn_status": "FINAL_ANSWER", "acknowledgment_text": "", "clarification_question": "", "reason": "done"}'
        if response_schema.__name__ == "ClassificationResult":
            return (
                '{"should_save": true, "category": "preferences", "key": "favorite_color", '
                '"content": {"pref_key": "favorite_color", "value": "blue"}, "priority": 5, "confidence": 0.9, "reason": "explicit", "source": "ai"}'
            )
        return _SampleSchema(answer=f"structured from {self._provider_name}:{used_model}").model_dump_json()

    def analyze_image(
        self,
        image_bytes: bytes,
        prompt: str,
        mime_type: str = "image/jpeg",
        *,
        model_override: str | None = None,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
        timeout_sec: float | None = None,
    ) -> str:
        used_model = model_override or self._model_name
        self._last_used_model = used_model
        self.vision_calls.append(
            {
                "prompt": prompt,
                "mime_type": mime_type,
                "used_model": used_model,
                "temperature": temperature,
            }
        )
        if not self._supports_vision:
            raise NotImplementedError("Text-only model")
        if self.vision_error is not None:
            raise self.vision_error
        return f'{{"description": "vision from {self._provider_name}:{used_model}", "elements": []}}'

    def get_metadata(self) -> ProviderMetadata:
        return ProviderMetadata(
            provider_name=self._provider_name,
            provider_type=self._provider_type.value,
            model=self._last_used_model,
        )


def _make_profiles() -> dict[ModelProfileName, ModelProfileConfig]:
    return {
        ModelProfileName.FAST_CHAT: ModelProfileConfig(
            name=ModelProfileName.FAST_CHAT,
            preferred_provider="auto",
            preferred_model="",
            fallback_provider="auto",
            fallback_model="",
            temperature=0.7,
            timeout_sec=20.0,
            required_capabilities=[ModelCapability.CHAT],
        ),
        ModelProfileName.REASONING: ModelProfileConfig(
            name=ModelProfileName.REASONING,
            preferred_provider="cloud",
            preferred_model="gemini-flash-latest",
            fallback_provider="auto",
            fallback_model="gemini-3.5-flash-lite",
            temperature=0.2,
            timeout_sec=45.0,
            required_capabilities=[ModelCapability.CHAT, ModelCapability.REASONING],
        ),
        ModelProfileName.CODING: ModelProfileConfig(
            name=ModelProfileName.CODING,
            preferred_provider="cloud",
            preferred_model="gemini-flash-latest",
            fallback_provider="auto",
            fallback_model="gemini-3.5-flash-lite",
            temperature=0.1,
            timeout_sec=45.0,
            required_capabilities=[ModelCapability.CHAT, ModelCapability.CODING],
        ),
        ModelProfileName.VISION: ModelProfileConfig(
            name=ModelProfileName.VISION,
            preferred_provider="cloud",
            preferred_model="gemini-3.5-flash-lite",
            fallback_provider="auto",
            fallback_model="gemini-3.5-flash-lite",
            temperature=0.2,
            timeout_sec=45.0,
            required_capabilities=[ModelCapability.VISION],
        ),
        ModelProfileName.GENERAL: ModelProfileConfig(
            name=ModelProfileName.GENERAL,
            preferred_provider="auto",
            preferred_model="",
            fallback_provider="auto",
            fallback_model="",
            temperature=0.5,
            timeout_sec=30.0,
            required_capabilities=[ModelCapability.CHAT],
        ),
    }


def _make_orchestrator(manager: AIProviderManager, tmp_dir: str, registry: ToolRegistry | None = None) -> ChatOrchestrator:
    db_path = Path(tmp_dir) / "routing_test.db"
    repo = MemoryRepository(db_path=db_path)
    ctx_mgr = MagicMock(spec=ContextManager)
    ctx_mgr.retrieve_context.return_value = {"memories": []}
    ctx_mgr.retrieve_rag_context.return_value = ""
    ctx_mgr.retrieve_graph_context.return_value = ""
    reg = registry or register_default_tools(ToolRegistry())
    exe = ToolExecutor(registry=reg, permission_manager=PermissionManager())
    return ChatOrchestrator(
        ai_provider=manager,
        memory_repository=repo,
        context_manager=ctx_mgr,
        tool_registry=reg,
        tool_executor=exe,
    )


@pytest.fixture(autouse=True)
def _reset_privacy_mode():
    sec = get_security_manager()
    sec.set_privacy_mode(PrivacyMode.NORMAL)
    yield
    sec.set_privacy_mode(PrivacyMode.NORMAL)


def test_01_simple_greeting_selects_fast_chat():
    local = _RecordingProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _RecordingProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-3.5-flash-lite", supports_vision=True)
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=_make_profiles())

    reply, calls = mgr.generate_reply("Hello!")
    assert calls == []
    assert "ollama" in reply
    assert len(local.calls) == 1
    assert len(cloud.calls) == 0
    meta = mgr.get_metadata()
    assert meta.profile == "fast_chat"
    assert mgr.last_routing_decision is not None
    assert mgr.last_routing_decision.profile == "fast_chat"
    assert local.calls[0]["temperature"] == 0.7


def test_02_simple_general_question_does_not_automatically_select_cloud():
    local = _RecordingProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _RecordingProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-3.5-flash-lite", supports_vision=True)
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=_make_profiles())

    mgr.generate_reply("What is Python?")
    assert len(local.calls) == 1
    assert len(cloud.calls) == 0
    assert mgr.get_metadata().profile == "fast_chat"


def test_03_complex_reasoning_selects_reasoning():
    local = _RecordingProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _RecordingProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-3.5-flash-lite", supports_vision=True)
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=_make_profiles())

    mgr.generate_reply("Analyze this problem, compare approaches and recommend the best solution.")
    assert len(cloud.calls) == 1
    assert len(local.calls) == 0
    assert cloud.calls[0]["used_model"] == "gemini-flash-latest"
    assert cloud.calls[0]["temperature"] == 0.2
    assert mgr.get_metadata().profile == "reasoning"


def test_04_coding_task_selects_coding():
    local = _RecordingProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _RecordingProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-3.5-flash-lite", supports_vision=True)
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=_make_profiles())

    mgr.generate_reply("Inspect my Python project, identify a bug, fix it and run tests.")
    assert len(cloud.calls) == 1
    assert cloud.calls[0]["used_model"] == "gemini-flash-latest"
    assert cloud.calls[0]["temperature"] == 0.1
    assert mgr.get_metadata().profile == "coding"


def test_05_image_input_selects_vision_capable_model():
    local = _RecordingProvider(
        provider_type=ProviderType.LOCAL,
        provider_name="ollama",
        model_name="llama3.2:latest",
        supports_vision=False,
    )
    cloud = _RecordingProvider(
        provider_type=ProviderType.CLOUD,
        provider_name="gemini",
        model_name="gemini-3.5-flash-lite",
        supports_vision=True,
    )
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=_make_profiles())

    out = mgr.analyze_image(b"fake-jpg", "Analyze this screenshot and explain what is happening.")
    assert "vision from gemini:gemini-3.5-flash-lite" in out
    assert len(cloud.vision_calls) == 1
    assert len(local.vision_calls) == 0
    assert mgr.get_metadata().profile == "vision"


def test_06_tool_availability_alone_does_not_mark_request_complex_or_send_85_tools():
    local = _RecordingProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _RecordingProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-3.5-flash-lite", supports_vision=True)
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=_make_profiles())

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
        orch = _make_orchestrator(mgr, tmp_dir)
        registered_count = len(orch._tool_registry.list_schemas())
        assert registered_count >= 50

        reply = orch.handle("What is artificial intelligence?")
        assert "ollama" in reply
        # Crucial Phase 1 fix: simple general knowledge routed to local FAST_CHAT with 0 tool declarations
        assert len(local.calls) == 1
        assert len(cloud.calls) == 0
        assert local.calls[0]["tool_count"] == 0
        assert mgr.get_metadata().profile == "fast_chat"

        # Passing 85 tools directly to manager without tools_required=True also must NOT mark request complex
        fake_85_tools = [{"name": f"tool_{i}", "description": "d", "parameters": {}} for i in range(85)]
        mgr.generate_reply("Good morning!", tools=fake_85_tools)
        assert len(local.calls) == 2
        assert mgr.get_metadata().profile == "fast_chat"


def test_07_actual_tool_execution_continues_to_work():
    local = _RecordingProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _RecordingProvider(
        provider_type=ProviderType.CLOUD,
        provider_name="gemini",
        model_name="gemini-3.5-flash-lite",
        supports_vision=True,
    )
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=_make_profiles())

    reg = register_default_tools(ToolRegistry())
    seen: list[str] = []
    reg.register(
        ToolSchema(
            name="custom_status_ping",
            description="Ping custom status tool.",
            parameters=[],
            permission_level=PermissionLevel.READ_ONLY,
        ),
        handler=lambda: (seen.append("pong") or ToolResult(success=True, tool_name="custom_status_ping", output="pong")),
    )

    cloud.reply_sequence = [
        (None, [{"name": "custom_status_ping", "args": {}}]),
        ("Custom status ping returned pong.", []),
    ]

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
        orch = _make_orchestrator(mgr, tmp_dir, registry=reg)
        reply = orch.handle("Run custom check and tell me the result")
        assert reply == "Custom status ping returned pong."
        assert seen == ["pong"]
        # First call had tool declarations (custom tool included)
        assert cloud.calls[0]["tool_count"] > 0
        tool_names = {t["name"] for t in (cloud.calls[0]["tools"] or [])}
        assert "custom_status_ping" in tool_names

        # Domain scoping check: desktop request sends only desktop + system (+ custom) subset, not all 85+ tools
        classification = TaskRouter.classify("Open Notepad")
        assert classification.tools_required is True
        scoped = select_tool_declarations(reg, classification, schema_format="gemini")
        assert 0 < len(scoped) < len(reg.list_schemas())
        scoped_names = {t["name"] for t in scoped}
        assert "open_application" in scoped_names


def test_08_structured_json_generation_works():
    local = _RecordingProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _RecordingProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-3.5-flash-lite", supports_vision=True)
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=_make_profiles())

    raw = mgr.generate_structured("Compare architectural options", _SampleSchema, profile=ModelProfileName.REASONING)
    parsed = _SampleSchema.model_validate_json(raw)
    assert "gemini:gemini-flash-latest" in parsed.answer
    assert mgr.get_metadata().profile == "reasoning"


def test_09_streaming_responses_work():
    local = _RecordingProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _RecordingProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-3.5-flash-lite", supports_vision=True)
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=_make_profiles())

    chunks = list(mgr.generate_reply_stream("Hey there!"))
    assert chunks == ["chunk1(ollama:llama3.2:latest) ", "chunk2"]
    assert mgr.get_metadata().profile == "fast_chat"

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
        orch = _make_orchestrator(mgr, tmp_dir)
        streamed = list(orch.handle_stream("Hi Hey Luck!"))
        assert "chunk1(ollama:llama3.2:latest) " in streamed


def test_10_local_mode_semantics():
    local = _RecordingProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _RecordingProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-3.5-flash-lite", supports_vision=True)

    # LOCAL mode prefers local even for reasoning/coding, and can fall back to cloud if local fails
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.LOCAL, profiles=_make_profiles())
    mgr.generate_reply("Analyze this complex tradeoff carefully.")
    assert len(local.calls) == 1
    assert len(cloud.calls) == 0

    # LOCAL_ONLY never falls back to cloud
    local_fail = _RecordingProvider(
        provider_type=ProviderType.LOCAL,
        provider_name="ollama",
        model_name="llama3.2:latest",
        reply_error=ProviderUnavailableError("local down"),
    )
    mgr_only = AIProviderManager(local_provider=local_fail, cloud_provider=cloud, mode=AIMode.LOCAL_ONLY, profiles=_make_profiles())
    with pytest.raises(ProviderUnavailableError):
        mgr_only.generate_reply("Hello")
    assert len(cloud.calls) == 0


def test_11_cloud_mode_semantics():
    local = _RecordingProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _RecordingProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-3.5-flash-lite", supports_vision=True)

    # CLOUD mode prefers cloud even for greetings, with local fallback if cloud fails
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.CLOUD, profiles=_make_profiles())
    mgr.generate_reply("Hi!")
    assert len(cloud.calls) == 1
    assert len(local.calls) == 0

    # CLOUD_ONLY never falls back to local
    cloud_fail = _RecordingProvider(
        provider_type=ProviderType.CLOUD,
        provider_name="gemini",
        model_name="gemini-3.5-flash-lite",
        supports_vision=True,
        reply_error=ProviderUnavailableError("cloud down"),
    )
    mgr_only = AIProviderManager(local_provider=local, cloud_provider=cloud_fail, mode=AIMode.CLOUD_ONLY, profiles=_make_profiles())
    with pytest.raises(ProviderUnavailableError):
        mgr_only.generate_reply("Hi!")
    assert len(local.calls) == 0


def test_12_auto_mode_routing_rules():
    local = _RecordingProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _RecordingProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-3.5-flash-lite", supports_vision=True)
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=_make_profiles())

    mgr.generate_reply("Thanks!")
    assert mgr.get_metadata().provider_name == "ollama"
    assert mgr.get_metadata().profile == "fast_chat"

    mgr.generate_reply("Implement a binary search helper in Python with unit tests")
    assert mgr.get_metadata().provider_name == "gemini"
    assert mgr.get_metadata().profile == "coding"


def test_13_preferred_provider_unavailable_falls_back():
    # Cloud unavailable -> REASONING falls back safely to available local provider
    local = _RecordingProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _RecordingProvider(
        provider_type=ProviderType.CLOUD,
        provider_name="gemini",
        model_name="gemini-3.5-flash-lite",
        available=False,
        supports_vision=True,
    )
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=_make_profiles())

    reply, _ = mgr.generate_reply("Compare two database architectures and analyze tradeoffs.")
    assert "ollama:llama3.2:latest" in reply
    meta = mgr.get_metadata()
    assert meta.fallback_used is True
    assert meta.fallback_reason


def test_14_rate_limit_handling_and_model_fallback():
    # Manager-level 429/quota fallback from cloud -> local without infinite loops
    local = _RecordingProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _RecordingProvider(
        provider_type=ProviderType.CLOUD,
        provider_name="gemini",
        model_name="gemini-3.5-flash-lite",
        supports_vision=True,
        reply_error=ProviderQuotaExceededError("429 Resource Exhausted"),
    )
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=_make_profiles())

    reply, _ = mgr.generate_reply("Debug this Python traceback in my service")
    assert "ollama:llama3.2:latest" in reply
    assert len(cloud.calls) == 1
    assert len(local.calls) == 1
    meta = mgr.get_metadata()
    assert meta.fallback_used is True
    assert "rate limit" in (meta.fallback_reason or "").lower() or "429" in (meta.fallback_reason or "").lower()

    # Provider-level 429 fallback in CloudGeminiProvider updates actual model
    provider = CloudGeminiProvider(api_key="test-key", model_name="gemini-3.5-flash-lite")
    mock_client = MagicMock()
    mock_ok = MagicMock()
    mock_ok.text = "ok from fallback"
    mock_ok.candidates = []
    mock_client.models.generate_content.side_effect = [
        Exception("429 RESOURCE_EXHAUSTED"),
        mock_ok,
    ]
    provider._client = mock_client
    text, _ = provider.generate_reply("hello", model_override="gemini-flash-latest")
    assert text == "ok from fallback"
    assert provider.get_metadata().model == "gemini-3.5-flash-lite"


def test_15_timeout_and_fallback_behavior():
    local = _RecordingProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _RecordingProvider(
        provider_type=ProviderType.CLOUD,
        provider_name="gemini",
        model_name="gemini-3.5-flash-lite",
        supports_vision=True,
        reply_error=ProviderTimeoutError("Upstream deadline exceeded"),
    )
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=_make_profiles())

    reply, _ = mgr.generate_reply("Analyze the root cause and design a strategy")
    assert "ollama:llama3.2:latest" in reply
    assert len(cloud.calls) == 1
    assert len(local.calls) == 1
    assert mgr.get_metadata().fallback_used is True


def test_16_unsupported_capability_handling():
    local_ollama = LocalOllamaProvider(model_name="llama3.2:latest")
    assert local_ollama.supports_capability(ModelCapability.CHAT) is True
    assert local_ollama.supports_capability(ModelCapability.VISION) is False
    assert local_ollama.supports_capability(ModelCapability.AUDIO) is False

    # Vision request in LOCAL_ONLY mode must NOT silently go to text-only llama3.2:latest
    cloud = _RecordingProvider(
        provider_type=ProviderType.CLOUD,
        provider_name="gemini",
        model_name="gemini-3.5-flash-lite",
        supports_vision=True,
    )
    local_text_only = _RecordingProvider(
        provider_type=ProviderType.LOCAL,
        provider_name="ollama",
        model_name="llama3.2:latest",
        supports_vision=False,
    )
    mgr_local_only = AIProviderManager(
        local_provider=local_text_only,
        cloud_provider=cloud,
        mode=AIMode.LOCAL_ONLY,
        profiles=_make_profiles(),
    )
    with pytest.raises(ProviderCapabilityError):
        mgr_local_only.analyze_image(b"img", "Describe this screenshot")
    assert len(local_text_only.vision_calls) == 0
    assert len(cloud.vision_calls) == 0


def test_17_voice_conversation_regression():
    from backend.voice.audio_queue import AudioPlaybackQueue
    from backend.voice.streaming_tts import ElevenLabsStreamingTTS
    from backend.voice.voice_engine import RealTimeVoiceEngine

    local = _RecordingProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _RecordingProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-3.5-flash-lite", supports_vision=True)
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=_make_profiles())

    received_audio: list[bytes] = []
    mock_tts = MagicMock(spec=ElevenLabsStreamingTTS)
    mock_tts.stream_text.return_value = iter([b"audio_1"])
    audio_q = AudioPlaybackQueue(output_sink=lambda chunk: received_audio.append(chunk))

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
        orch = _make_orchestrator(mgr, tmp_dir)
        engine = RealTimeVoiceEngine(
            orchestrator=orch,
            streaming_tts=mock_tts,
            audio_queue=audio_q,
        )
        res = engine.process_turn("Hey Luck, good morning!")
        assert res["status"] == "success"
        assert "ollama" in res["response_text"]
        assert res["audio_chunks_sent"] == 1
        assert mgr.get_metadata().profile == "fast_chat"


def test_18_blackout_security_and_privacy_safe_routing_logs(caplog):
    local = _RecordingProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _RecordingProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-3.5-flash-lite", supports_vision=True)
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=_make_profiles())

    sec = get_security_manager()
    sec.set_privacy_mode(PrivacyMode.BLACKOUT)

    # Vision (cloud-only) under BLACKOUT raises PrivacyBlackoutError cleanly
    with pytest.raises(PrivacyBlackoutError):
        mgr.analyze_image(b"img", "Analyze this secret image")
    assert len(cloud.vision_calls) == 0

    # Normal text under BLACKOUT only runs locally (never touches cloud), even for coding/reasoning
    with caplog.at_level(logging.INFO, logger="backend.ai.manager"):
        secret_prompt = "Analyze this bug with api_key=AIzaSyDummySecretValue12345"
        reply, _ = mgr.generate_reply(secret_prompt)

    assert "ollama" in reply
    assert len(cloud.calls) == 0
    assert "AIzaSyDummySecretValue12345" not in caplog.text
    assert any("[AI-ROUTER]" in rec.message for rec in caplog.records)


def test_centralized_config_builds_five_profiles():
    cfg = Settings(
        fast_chat_provider="local",
        fast_chat_model="llama3.2:latest",
        reasoning_provider="cloud",
        reasoning_model="gemini-flash-latest",
        coding_provider="cloud",
        coding_model="gemini-flash-latest",
        vision_provider="cloud",
        vision_model="gemini-3.5-flash-lite",
        general_provider="auto",
        general_model="",
    )
    profiles = build_default_profiles(cfg)
    assert set(profiles.keys()) == {
        ModelProfileName.FAST_CHAT,
        ModelProfileName.REASONING,
        ModelProfileName.CODING,
        ModelProfileName.VISION,
        ModelProfileName.GENERAL,
    }
    assert profiles[ModelProfileName.CODING].preferred_model == "gemini-flash-latest"
    assert profiles[ModelProfileName.VISION].required_capabilities == [ModelCapability.VISION]

    with patch("backend.ai.factory.get_settings", return_value=cfg):
        mgr = create_ai_manager(cfg)
        assert mgr.get_profile(ModelProfileName.REASONING).preferred_model == "gemini-flash-latest"


def test_callers_propagate_specialized_profiles():
    from backend.agent.goal_model import Goal
    from backend.agent.planner import Planner
    from backend.memory.extraction.memory_extractor import MemoryExtractor
    from backend.vision.analyzer import VisionAnalyzer
    from backend.vision.models import Screenshot

    local = _RecordingProvider(provider_type=ProviderType.LOCAL, provider_name="ollama", model_name="llama3.2:latest")
    cloud = _RecordingProvider(provider_type=ProviderType.CLOUD, provider_name="gemini", model_name="gemini-3.5-flash-lite", supports_vision=True)
    mgr = AIProviderManager(local_provider=local, cloud_provider=cloud, mode=AIMode.AUTO, profiles=_make_profiles())

    # VisionAnalyzer -> VISION profile on cloud
    cloud.fixed_reply = None
    analyzer = VisionAnalyzer(provider=mgr)
    res = analyzer.analyze(Screenshot(image_bytes=b"fake-bytes", width=10, height=10))
    assert mgr.get_metadata().profile == "vision"
    assert len(cloud.vision_calls) == 1
    assert "vision from gemini" in res.description

    # Planner -> REASONING profile
    planner = Planner(ai_provider=mgr, tool_registry=register_default_tools(ToolRegistry()))
    cloud.structured_error = RuntimeError("force deterministic fallback after routing check")
    local.structured_error = RuntimeError("stop")
    try:
        planner.create_plan(Goal(description="Open Notepad and type hello"))
    except Exception:
        pass
    assert any("gemini-flash-latest" == c["used_model"] for c in cloud.structured_calls)

    # MemoryExtractor -> FAST_CHAT profile on local
    cloud.structured_error = None
    local.structured_error = None
    extractor = MemoryExtractor(ai_provider=mgr)
    cls_res = extractor.extract("My favorite color is blue")
    assert cls_res.should_save is True
    assert mgr.get_metadata().profile == "fast_chat"
