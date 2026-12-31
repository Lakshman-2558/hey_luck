"""Focused tests for visualization intent detection, generation, image support, and routes."""

from __future__ import annotations

import base64
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from backend.ai.base import AIProvider
from backend.ai.manager import AIProviderManager
from backend.ai.types import (
    AIMode,
    ModelCapability,
    ProviderQuotaExceededError,
    ProviderType,
)
from backend.main import app
from backend.security import (
    PrivacyBlackoutError,
    PrivacyMode,
    get_security_manager,
    get_token_manager,
)
from backend.services.visualization_service import (
    VisualizationService,
    _fetch_pollinations_image,
    _sanitize_mermaid,
    detect_visualization_intent,
    strip_visual_code_blocks,
)


class _DummyVisualProvider(AIProvider):
    """Minimal provider stub for VisualizationService and AIProviderManager image tests."""

    def __init__(
        self,
        *,
        provider_type: ProviderType = ProviderType.CLOUD,
        provider_name: str = "gemini",
        model_name: str = "gemini-2.5-flash",
        available: bool = True,
        supports_image_generation: bool = True,
        image_bytes: bytes = b"\x89PNG\r\n\x1a\n",
        image_mime: str = "image/png",
        image_error: Exception | None = None,
        structured_payload: str = "{}",
    ) -> None:
        self._provider_type = provider_type
        self._provider_name = provider_name
        self._model_name = model_name
        self._available = available
        self._supports_image_generation = supports_image_generation
        self._image_bytes = image_bytes
        self._image_mime = image_mime
        self._image_error = image_error
        self._structured_payload = structured_payload
        self.image_calls: list[dict[str, Any]] = []
        self.structured_calls: list[dict[str, Any]] = []

    @property
    def supports_vision(self) -> bool:
        return True

    @property
    def supports_tools(self) -> bool:
        return True

    @property
    def supports_streaming(self) -> bool:
        return True

    @property
    def supports_structured(self) -> bool:
        return True

    @property
    def supports_audio_transcription(self) -> bool:
        return False

    @property
    def supports_image_generation(self) -> bool:
        return self._supports_image_generation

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
        return "Summary prepared in Visualization Workspace.", []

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
        yield "Summary prepared."

    def generate_structured(
        self,
        prompt: str,
        schema_json: dict[str, Any] | None = None,
        *,
        model_override: str | None = None,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
        timeout_sec: float | None = None,
    ) -> str:
        self.structured_calls.append({"prompt": prompt, "schema": schema_json})
        return self._structured_payload

    def generate_image(
        self,
        prompt: str,
        *,
        aspect_ratio: str = "16:9",
        model_override: str | None = None,
        timeout_sec: float | None = None,
    ) -> tuple[bytes, str]:
        self.image_calls.append({"prompt": prompt, "aspect_ratio": aspect_ratio})
        if self._image_error is not None:
            raise self._image_error
        return self._image_bytes, self._image_mime


class TestVisualizationIntentDetection:
    def test_detects_explicit_image_requests(self) -> None:
        intent1 = detect_visualization_intent("Generate an image of a cybernetic owl")
        assert intent1.requested is True
        assert intent1.kind == "image"

        intent2 = detect_visualization_intent("Draw a futuristic neon skyline illustration")
        assert intent2.requested is True
        assert intent2.kind == "image"

        intent3 = detect_visualization_intent("generate a watch image")
        assert intent3.requested is True
        assert intent3.kind == "image"

        intent4 = detect_visualization_intent("create a sleek luxury watch logo")
        assert intent4.requested is True
        assert intent4.kind == "image"

    def test_prioritizes_diagrams_and_charts(self) -> None:
        assert detect_visualization_intent("Create a flowchart of OAuth login").kind == "flowchart"
        assert detect_visualization_intent("Show a system architecture diagram for Hey Luck").kind == "architecture"
        assert detect_visualization_intent("Draw a sequence diagram for API auth").kind == "sequence"
        assert detect_visualization_intent("Make a bar chart of monthly revenue").kind == "chart"

    def test_ignores_vision_questions_and_non_visual_actions(self) -> None:
        assert detect_visualization_intent("What is in this image?").requested is False
        assert detect_visualization_intent("Open YouTube and play a trailer").requested is False
        assert detect_visualization_intent("Show me my unread emails").requested is False


class TestVisualizationGeneration:
    def test_generates_raster_image_spec_when_provider_succeeds(self) -> None:
        png_bytes = b"\x89PNG\r\n\x1a\nfake_png_payload"
        provider = _DummyVisualProvider(image_bytes=png_bytes, image_mime="image/png")
        svc = VisualizationService(ai_provider=provider)

        spec = svc.generate("Generate an image of a cybernetic owl")

        assert spec.type == "image"
        assert spec.kind == "image"
        expected_b64 = base64.b64encode(png_bytes).decode("ascii")
        assert spec.image_url == f"data:image/png;base64,{expected_b64}"
        assert len(provider.image_calls) == 1

    def test_falls_back_to_pollinations_before_svg_when_provider_fails(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        jpeg_bytes = b"\xff\xd8\xff\xe0\x00\x10JFIFfake_jpeg"
        captured: list[str] = []

        def _fake_pollinations(prompt: str, **kwargs: Any) -> tuple[bytes, str]:
            captured.append(prompt)
            return jpeg_bytes, "image/jpeg"

        monkeypatch.setattr(
            "backend.services.visualization_service._fetch_pollinations_image",
            _fake_pollinations,
        )
        provider = _DummyVisualProvider(
            image_error=ProviderQuotaExceededError("429 RESOURCE_EXHAUSTED"),
        )
        svc = VisualizationService(ai_provider=provider)

        spec = svc.generate("Generate an image of a cybernetic owl")

        assert spec.type == "image"
        assert spec.kind == "image"
        assert spec.source == "pollinations"
        expected_b64 = base64.b64encode(jpeg_bytes).decode("ascii")
        assert spec.image_url == f"data:image/jpeg;base64,{expected_b64}"
        assert captured == ["Generate an image of a cybernetic owl"]
        assert len(provider.structured_calls) == 0

    def test_fetch_pollinations_uses_authenticated_gateway_then_public_url(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[tuple[str, dict[str, str], float]] = []
        jpeg_bytes = b"\xff\xd8\xff\xe0\x00\x10JFIFmock"

        class _FakeResp:
            def __init__(self, status_code: int, content: bytes, content_type: str) -> None:
                self.status_code = status_code
                self.content = content
                self.headers = {"content-type": content_type}

        def _fake_get(url: str, headers: dict[str, str], timeout: float, follow_redirects: bool) -> _FakeResp:
            calls.append((url, headers, timeout))
            if "gen.pollinations.ai" in url:
                return _FakeResp(503, b"unavailable", "text/plain")
            return _FakeResp(200, jpeg_bytes, "image/jpeg")

        monkeypatch.setattr("backend.services.visualization_service.httpx.get", _fake_get)
        body, mime = _fetch_pollinations_image(
            "a futuristic watch", timeout_sec=20.0, api_key="sk_test_dummy"
        )
        assert body == jpeg_bytes
        assert mime == "image/jpeg"
        assert len(calls) == 2
        assert calls[0][0].startswith("https://gen.pollinations.ai/image/a%20futuristic%20watch?width=1024&height=1024&nologo=true")
        assert calls[0][1] == {"Authorization": "Bearer sk_test_dummy"}
        assert calls[0][2] == 20.0
        assert calls[1][0] == "https://image.pollinations.ai/prompt/a%20futuristic%20watch?width=1024&height=1024&nologo=true"
        assert calls[1][1] == {}

    def test_falls_back_to_svg_when_image_model_and_pollinations_unavailable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _fail_pollinations(*_args: Any, **_kwargs: Any) -> tuple[bytes, str]:
            raise RuntimeError("Pollinations unreachable")

        monkeypatch.setattr(
            "backend.services.visualization_service._fetch_pollinations_image",
            _fail_pollinations,
        )
        svg_payload = """
        {
          "title": "Cybernetic Owl",
          "subtitle": "Fallback vector art",
          "render_type": "svg",
          "kind": "visual_explanation",
          "svg_markup": "<svg xmlns='http://www.w3.org/2000/svg'><circle cx='400' cy='240' r='80' fill='#38bdf8'/><script>alert(1)</script></svg>",
          "summary": "Vector fallback rendered safely."
        }
        """
        provider = _DummyVisualProvider(
            image_error=ProviderQuotaExceededError("429 RESOURCE_EXHAUSTED"),
            structured_payload=svg_payload,
        )
        svc = VisualizationService(ai_provider=provider)

        spec = svc.generate("Generate an image of a cybernetic owl")

        assert spec.type == "svg"
        assert spec.kind == "visual_explanation"
        assert "Vector illustration" in spec.subtitle
        assert spec.svg_markup is not None
        assert "viewBox=" in spec.svg_markup
        assert "<script" not in spec.svg_markup.lower()
        assert len(provider.image_calls) == 1
        assert len(provider.structured_calls) == 1

    def test_strip_visual_code_blocks_removes_svg_and_mermaid_fences(self) -> None:
        raw = (
            "Here is your diagram:\n\n"
            "```mermaid\nflowchart TD\nA --> B\n```\n\n"
            "And a vector sketch:\n"
            "```svg\n<svg viewBox='0 0 10 10'><circle r='5'/></svg>\n```\n\n"
            "Let me know if you want changes."
        )
        cleaned = strip_visual_code_blocks(raw)
        assert "```mermaid" not in cleaned
        assert "```svg" not in cleaned
        assert "<svg" not in cleaned
        assert "Here is your diagram:" in cleaned
        assert "Let me know if you want changes." in cleaned

    def test_blackout_blocks_generation_instead_of_falling_back(self) -> None:
        sec = get_security_manager()
        prev_mode = sec.privacy_mode
        try:
            sec.set_privacy_mode(PrivacyMode.BLACKOUT)
            provider = _DummyVisualProvider(image_error=PrivacyBlackoutError("Blocked in BLACKOUT"))
            svc = VisualizationService(ai_provider=provider)

            with pytest.raises(PrivacyBlackoutError):
                svc.generate("Generate an image of a sunset")
        finally:
            sec.set_privacy_mode(prev_mode)

    def test_sanitizes_mermaid_and_chart_output(self) -> None:
        raw_mermaid = "```mermaid\nflowchart TD\nA[Auth Service (v1)] --> B[Token Store: SQLite]\n```"
        cleaned = _sanitize_mermaid(raw_mermaid)
        assert not cleaned.startswith("```")
        assert 'A["Auth Service (v1)"]' in cleaned
        assert 'B["Token Store: SQLite"]' in cleaned

        mermaid_json = """
        {
          "title": "Auth Flow",
          "subtitle": "Mermaid flowchart",
          "render_type": "mermaid",
          "kind": "flowchart",
          "mermaid_code": "```mermaid\\nflowchart TD\\nA[Client (Web)] --> B[FastAPI: Auth]\\n```",
          "summary": "Request enters FastAPI auth."
        }
        """
        provider = _DummyVisualProvider(structured_payload=mermaid_json)
        svc = VisualizationService(ai_provider=provider)
        spec = svc.generate("Create a flowchart for auth")

        assert spec.type == "mermaid"
        assert spec.mermaid_code is not None
        assert 'A["Client (Web)"]' in spec.mermaid_code
        assert "```" not in spec.mermaid_code


class TestAIProviderManagerImageRouting:
    def test_manager_enforces_blackout_and_routes_to_image_capable_provider(self) -> None:
        local_stub = _DummyVisualProvider(
            provider_type=ProviderType.LOCAL,
            provider_name="ollama",
            model_name="qwen",
            supports_image_generation=False,
        )
        cloud_stub = _DummyVisualProvider(
            provider_type=ProviderType.CLOUD,
            provider_name="gemini",
            model_name="gemini-2.5-flash",
            supports_image_generation=True,
            image_bytes=b"PNG_DATA",
            image_mime="image/png",
        )
        manager = AIProviderManager(mode=AIMode.AUTO, local_provider=local_stub, cloud_provider=cloud_stub)

        raw_bytes, mime = manager.generate_image("A geometric prism")
        assert raw_bytes == b"PNG_DATA"
        assert mime == "image/png"
        assert len(cloud_stub.image_calls) == 1
        assert len(local_stub.image_calls) == 0

        sec = get_security_manager()
        prev_mode = sec.privacy_mode
        try:
            sec.set_privacy_mode(PrivacyMode.BLACKOUT)
            with pytest.raises(PrivacyBlackoutError):
                manager.generate_image("A geometric prism")
        finally:
            sec.set_privacy_mode(prev_mode)


class TestVisualizationRoutes:
    def test_detect_and_generate_routes_enforce_auth_and_return_image_spec(self, monkeypatch: pytest.MonkeyPatch) -> None:
        token, _ = get_token_manager().issue_token(subject="desktop")
        client = TestClient(app, headers={"Authorization": f"Bearer {token}"})

        detect_resp = client.post(
            "/api/v1/visualizations/detect",
            json={"message": "Generate an image of a solar eclipse"},
        )
        assert detect_resp.status_code == 200
        assert detect_resp.json()["requested"] is True
        assert detect_resp.json()["kind"] == "image"

        dummy_provider = _DummyVisualProvider(image_bytes=b"JPEG_BYTES", image_mime="image/jpeg")
        monkeypatch.setattr(
            "backend.services.visualization_service.get_ai_manager",
            lambda: dummy_provider,
        )

        gen_resp = client.post(
            "/api/v1/visualizations/generate",
            json={"message": "Generate an image of a solar eclipse"},
        )
        assert gen_resp.status_code == 200
        body = gen_resp.json()
        assert body["type"] == "image"
        assert body["kind"] == "image"
        assert body["image_url"].startswith("data:image/jpeg;base64,")
