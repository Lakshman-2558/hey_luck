"""Unit tests for AIProviderManager routing, fallbacks, streaming, and metadata."""

import unittest
from typing import Any, Iterator
from pydantic import BaseModel, Field

from backend.ai.base import AIProvider
from backend.ai.manager import AIProviderManager
from backend.ai.types import (
    AIMode,
    AIProviderError,
    ProviderMetadata,
    ProviderType,
    ProviderUnavailableError,
)


class MockTestSchema(BaseModel):
    decision: str = Field(..., description="Decision payload")
    confidence: float = 1.0


class MockProvider(AIProvider):
    """Configurable mock AIProvider for testing manager behavior."""

    def __init__(
        self,
        provider_type: ProviderType,
        provider_name: str,
        model_name: str,
        available: bool = True,
        fail_calls: bool = False,
    ) -> None:
        self._provider_type = provider_type
        self._provider_name = provider_name
        self._model_name = model_name
        self.available = available
        self.fail_calls = fail_calls
        self.reply_calls: list[dict[str, Any]] = []
        self.structured_calls: list[str] = []
        self.stream_calls: list[str] = []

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
        return self.available

    def generate_reply(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        memory_brief: str | None = None,
        tools: list[dict[str, Any]] | None = None,
    ) -> tuple[str | None, list[dict[str, Any]]]:
        if self.fail_calls:
            raise AIProviderError(f"Simulated failure from {self.provider_name}")
        self.reply_calls.append({"message": message, "tools": tools})
        return f"Reply from {self.provider_name} for '{message}'", []

    def generate_reply_stream(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        memory_brief: str | None = None,
    ) -> Iterator[str]:
        if self.fail_calls:
            raise AIProviderError(f"Simulated stream failure from {self.provider_name}")
        self.stream_calls.append(message)
        yield f"Chunk 1 from {self.provider_name}. "
        yield f"Chunk 2 from {self.provider_name}."

    def generate_structured(
        self,
        prompt: str,
        response_schema: type[BaseModel],
    ) -> str:
        if self.fail_calls:
            raise AIProviderError(f"Simulated structured failure from {self.provider_name}")
        self.structured_calls.append(prompt)
        return '{"decision": "mock_decision", "confidence": 0.99}'


class TestAIProviderManager(unittest.TestCase):
    def setUp(self):
        self.local = MockProvider(
            provider_type=ProviderType.LOCAL,
            provider_name="test_ollama",
            model_name="llama3.2",
            available=True,
        )
        self.cloud = MockProvider(
            provider_type=ProviderType.CLOUD,
            provider_name="test_gemini",
            model_name="gemini-3.5-flash-lite",
            available=True,
        )
        self.manager = AIProviderManager(
            local_provider=self.local,
            cloud_provider=self.cloud,
            mode=AIMode.AUTO,
        )

    def test_local_mode_routes_to_local(self):
        """LOCAL mode routes directly to the local provider."""
        self.manager.mode = AIMode.LOCAL
        reply, tools = self.manager.generate_reply("Hello")
        self.assertIn("test_ollama", reply)
        self.assertEqual(len(self.local.reply_calls), 1)
        self.assertEqual(len(self.cloud.reply_calls), 0)
        self.assertEqual(self.manager.last_metadata.provider_type, "LOCAL")
        self.assertFalse(self.manager.last_metadata.fallback_used)

    def test_cloud_mode_routes_to_cloud(self):
        """CLOUD mode routes directly to the cloud provider."""
        self.manager.mode = AIMode.CLOUD
        reply, tools = self.manager.generate_reply("Hello")
        self.assertIn("test_gemini", reply)
        self.assertEqual(len(self.cloud.reply_calls), 1)
        self.assertEqual(len(self.local.reply_calls), 0)
        self.assertEqual(self.manager.last_metadata.provider_type, "CLOUD")
        self.assertFalse(self.manager.last_metadata.fallback_used)

    def test_auto_mode_simple_chat_routes_to_local(self):
        """AUTO mode routes simple chat to LOCAL when healthy."""
        self.manager.mode = AIMode.AUTO
        reply, tools = self.manager.generate_reply("Simple greeting")
        self.assertIn("test_ollama", reply)
        self.assertEqual(len(self.local.reply_calls), 1)

    def test_auto_mode_complex_tools_routes_to_cloud(self):
        """AUTO mode routes complex tool calling to CLOUD when available."""
        self.manager.mode = AIMode.AUTO
        sample_tools = [{"name": "open_app", "description": "opens app"}]
        reply, tools = self.manager.generate_reply("Open PowerPoint", tools=sample_tools)
        self.assertIn("test_gemini", reply)
        self.assertEqual(len(self.cloud.reply_calls), 1)
        self.assertEqual(len(self.local.reply_calls), 0)

    def test_local_failure_falls_back_to_cloud(self):
        """When local fails in LOCAL or AUTO mode, it falls back to cloud with fallback_used=True."""
        self.manager.mode = AIMode.LOCAL
        self.local.fail_calls = True

        reply, tools = self.manager.generate_reply("Calculate something")
        self.assertIn("test_gemini", reply)
        self.assertEqual(len(self.cloud.reply_calls), 1)
        self.assertTrue(self.manager.last_metadata.fallback_used)
        self.assertEqual(self.manager.last_metadata.provider_name, "test_gemini")

    def test_cloud_failure_falls_back_to_local(self):
        """When cloud fails in CLOUD mode, it falls back to local if supported."""
        self.manager.mode = AIMode.CLOUD
        self.cloud.fail_calls = True

        reply, tools = self.manager.generate_reply("What is the time?")
        self.assertIn("test_ollama", reply)
        self.assertEqual(len(self.local.reply_calls), 1)
        self.assertTrue(self.manager.last_metadata.fallback_used)

    def test_local_only_never_calls_cloud_even_on_failure(self):
        """LOCAL_ONLY must NEVER invoke cloud, even if local provider fails."""
        self.manager.mode = AIMode.LOCAL_ONLY
        self.local.fail_calls = True

        with self.assertRaises(AIProviderError):
            self.manager.generate_reply("Hello")

        self.assertEqual(len(self.cloud.reply_calls), 0)

    def test_cloud_only_never_calls_local_even_on_failure(self):
        """CLOUD_ONLY must NEVER invoke local, even if cloud provider fails."""
        self.manager.mode = AIMode.CLOUD_ONLY
        self.cloud.fail_calls = True

        with self.assertRaises(AIProviderError):
            self.manager.generate_reply("Hello")

        self.assertEqual(len(self.local.reply_calls), 0)

    def test_local_only_without_cloud_credentials(self):
        """Manager initialized with cloud_provider=None functions perfectly in LOCAL_ONLY."""
        local_only_mgr = AIProviderManager(
            local_provider=self.local,
            cloud_provider=None,
            mode=AIMode.LOCAL_ONLY,
        )
        reply, tools = local_only_mgr.generate_reply("Offline test")
        self.assertIn("test_ollama", reply)

    def test_streaming_generation(self):
        """Streaming delivers chunks sequentially with metadata recorded."""
        chunks = list(self.manager.generate_reply_stream("Stream prompt"))
        self.assertEqual(len(chunks), 2)
        self.assertIn("Chunk 1", chunks[0])
        self.assertIsNotNone(self.manager.last_metadata)
        self.assertTrue(self.manager.last_metadata.success)

    def test_structured_generation(self):
        """generate_structured returns valid JSON string conforming to schema."""
        raw_json = self.manager.generate_structured("Extract data", MockTestSchema)
        self.assertIn("mock_decision", raw_json)
        self.assertTrue(self.manager.last_metadata.success)

    def test_degraded_mode_when_neither_available(self):
        """When neither local nor cloud is available, returns graceful degraded message."""
        self.local.available = False
        self.cloud.available = False

        reply, tools = self.manager.generate_reply("Test query")
        self.assertIn("degraded", reply.lower())
        self.assertEqual(self.manager.last_metadata.provider_name, "degraded")
        self.assertFalse(self.manager.last_metadata.success)


if __name__ == "__main__":
    unittest.main()
