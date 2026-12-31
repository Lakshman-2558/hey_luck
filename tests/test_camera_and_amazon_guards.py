"""Focused tests for camera vision awareness/auto-capture, ambiguous Amazon search guard, and + New session reset."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from backend.ai.providers.cloud_gemini import CloudGeminiProvider
from backend.browser.models import BrowserTaskState, BrowserTaskStatus
from backend.browser.session_manager import get_browser_session_manager
from backend.main import app
from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.security import get_token_manager
from backend.tools.execution_context import ExecutionContext


@pytest.fixture(autouse=True)
def _clean_camera_ctx():
    ExecutionContext.get_instance().clear_camera_frame()
    yield
    ExecutionContext.get_instance().clear_camera_frame()


class TestSystemPromptAwareness:
    def test_system_prompt_declares_camera_vision_and_amazon_ambiguity_rules(self) -> None:
        provider = CloudGeminiProvider(api_key="dummy-key-for-prompt-check")
        prompt = provider._build_system_prompt()
        assert "analyze_camera_frame" in prompt
        assert "CURRENT IN-MEMORY CAMERA IMAGE OBSERVATION" in prompt
        assert "What would you like me to search for on Amazon?" in prompt
        assert "search_amazon" in prompt


class TestCameraAutoCaptureAndAmbiguousAmazonGuard:
    def test_visual_question_auto_captures_active_camera_before_llm(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_obs = SimpleNamespace(
            status="success",
            analysis=SimpleNamespace(description="A black ceramic coffee mug", ocr_text="HEY LUCK"),
        )
        fake_cam = MagicMock()
        fake_cam.is_active = True
        fake_cam.has_permission.return_value = True
        fake_cam.observe_and_analyze.return_value = fake_obs
        monkeypatch.setattr(
            "backend.tools.tools.camera_tools.get_camera_service",
            lambda: fake_cam,
        )

        captured_briefs: list[str] = []
        fake_provider = MagicMock()
        fake_provider.tool_schema_format = "gemini"

        def _fake_reply(msg, history=None, memory_brief=None, tools=None, **kwargs):
            captured_briefs.append(memory_brief or "")
            return "You are holding a black ceramic coffee mug.", []

        fake_provider.generate_reply.side_effect = _fake_reply

        orch = ChatOrchestrator(ai_provider=fake_provider)
        reply = orch.handle("What am I holding?", session_id="cam_auto_1")

        fake_cam.observe_and_analyze.assert_called_once()
        assert "coffee mug" in reply.lower()
        assert any("CURRENT IN-MEMORY CAMERA IMAGE OBSERVATION" in b for b in captured_briefs)
        assert any("A black ceramic coffee mug" in b for b in captured_briefs)
        assert ExecutionContext.for_session("cam_auto_1").get_last_camera_description() == "A black ceramic coffee mug"

    def test_visual_question_when_camera_off_and_unpermitted_does_not_silently_start(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_cam = MagicMock()
        fake_cam.is_active = False
        fake_cam.has_permission.return_value = False
        monkeypatch.setattr(
            "backend.tools.tools.camera_tools.get_camera_service",
            lambda: fake_cam,
        )

        captured_briefs: list[str] = []
        fake_provider = MagicMock()
        fake_provider.tool_schema_format = "gemini"

        def _fake_reply(msg, history=None, memory_brief=None, tools=None, **kwargs):
            captured_briefs.append(memory_brief or "")
            return "My camera is currently off—would you like me to turn it on?", []

        fake_provider.generate_reply.side_effect = _fake_reply

        orch = ChatOrchestrator(ai_provider=fake_provider)
        orch.handle("Can you see me?", session_id="cam_off_1")

        fake_cam.start.assert_not_called()
        assert any("CAMERA STATUS" in b and "start_camera" in b for b in captured_briefs)

    def test_ambiguous_amazon_search_asks_clarifying_question_without_calling_llm(self) -> None:
        fake_provider = MagicMock()
        fake_provider.tool_schema_format = "gemini"

        orch = ChatOrchestrator(ai_provider=fake_provider)
        reply = orch.handle("search it in Amazon", session_id="amz_vague_1", history=[])

        assert reply == "What would you like me to search for on Amazon?"
        fake_provider.generate_reply.assert_not_called()

    def test_ambiguous_amazon_search_proceeds_when_camera_frame_exists(self) -> None:
        ExecutionContext.for_session("amz_cam_1").set_camera_frame(
            None,
            "Wireless mechanical keyboard",
            "",
            ocr_success=False,
        )
        fake_provider = MagicMock()
        fake_provider.tool_schema_format = "gemini"
        fake_provider.generate_reply.return_value = ("Searching Amazon for wireless mechanical keyboard.", [])

        orch = ChatOrchestrator(ai_provider=fake_provider)
        orch.handle("search it on Amazon", session_id="amz_cam_1", history=[])

        fake_provider.generate_reply.assert_called_once()
        ExecutionContext.for_session("amz_cam_1").clear_camera_frame()

    def test_new_session_endpoint_clears_cached_browser_goal_and_camera_frame(self) -> None:
        prev_sid = "old_amz_session_test"
        mgr = get_browser_session_manager()
        entry = mgr.get_or_create_entry(session_id=prev_sid, owner_id="local")
        entry.state.original_goal = "Search headset under 2000"
        entry.state.last_search_query = "headset under 2000"
        entry.state.requested_items = ["headset"]
        entry.state.status = BrowserTaskStatus.EXECUTING
        ExecutionContext.for_session(prev_sid).set_camera_frame(None, "old frame", "", ocr_success=False)

        token, _ = get_token_manager().issue_token(subject="desktop", scope="desktop", owner="local")
        client = TestClient(app, headers={"Authorization": f"Bearer {token}"})
        resp = client.post(
            "/api/v1/sessions",
            json={
                "title": "Fresh Desktop Session",
                "previous_session_id": prev_sid,
                "reset_browser_state": True,
            },
        )
        assert resp.status_code == 201

        assert entry.state.original_goal == ""
        assert entry.state.last_search_query == ""
        assert entry.state.requested_items == []
        assert entry.state.status == BrowserTaskStatus.IDLE
        assert ExecutionContext.for_session(prev_sid).get_last_camera_description() is None

    def test_analyze_camera_frame_pulls_live_ui_frame_without_opencv(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import base64
        import io
        import threading
        from PIL import Image

        from backend.tools.tools import camera_tools

        # Create a tiny valid JPEG entirely in memory
        buf = io.BytesIO()
        Image.new("RGB", (32, 32), color=(40, 120, 200)).save(buf, format="JPEG")
        jpeg_bytes = buf.getvalue()
        b64_url = "data:image/jpeg;base64," + base64.b64encode(jpeg_bytes).decode("ascii")

        fake_cam = MagicMock()
        fake_cam.is_active = False
        fake_cam.privacy_mode = "NORMAL"
        fake_analyzer = MagicMock()
        fake_analyzer.analyze_camera_frame.return_value = SimpleNamespace(
            description="Logitech wireless mechanical keyboard",
            ocr_text="LOGI MX",
        )
        fake_cam.vision_analyzer = fake_analyzer
        monkeypatch.setattr(camera_tools, "get_camera_service", lambda: fake_cam)

        # Simulate a connected WebSocket queue receiving camera_capture_request and replying via /camera/frame
        import backend.api.routes.stream as stream_mod

        fake_queue = MagicMock()
        token, _ = get_token_manager().issue_token(subject="desktop", scope="desktop", owner="local")
        client = TestClient(app, headers={"Authorization": f"Bearer {token}"})

        def _fake_broadcast(event_type, payload=None, **kwargs):
            if event_type == "camera_capture_request" and payload:
                req_id = payload["request_id"]
                threading.Thread(
                    target=lambda: client.post(
                        "/api/v1/mobile/camera/frame",
                        json={"request_id": req_id, "frame": b64_url},
                    ),
                    daemon=True,
                ).start()

        monkeypatch.setattr(stream_mod, "ACTIVE_QUEUES", {(MagicMock(), fake_queue)})
        monkeypatch.setattr(stream_mod, "broadcast_event_sync", _fake_broadcast)

        res = camera_tools.handle_analyze_camera_frame("Identify this product")
        assert res.success is True
        assert res.verified is True
        # Ensure live frame passed real decoded dimensions (width > 0, height > 0) to VisionAnalyzer
        passed_frame = fake_analyzer.analyze_camera_frame.call_args.args[0]
        assert passed_frame.width == 32
        assert passed_frame.height == 32
        assert "keyboard" in res.result["analysis"]["description"].lower()
        assert (
            ExecutionContext.get_instance().get_last_camera_description()
            == "Logitech wireless mechanical keyboard"
        )

    def test_telugu_product_search_phrase_triggers_visual_capture(self) -> None:
        assert ChatOrchestrator._is_visual_camera_question("సెర్చ్ దిస్ ప్రోడక్ట్ ఆన్ amazon") is True
        assert ChatOrchestrator._is_visual_camera_question("search this product on amazon") is True
        assert ChatOrchestrator._is_visual_camera_question("buy the item in my hand") is True

    def test_circuit_breaker_stops_repeating_failed_analyze_camera_frame(self) -> None:
        fake_provider = MagicMock()
        fake_provider.tool_schema_format = "gemini"
        # First follow-up call tries the exact same failing analyze_camera_frame again;
        # second returns final text so we verify it stopped early instead of looping 20 times.
        fake_provider.generate_reply.side_effect = [
            ("", [{"name": "analyze_camera_frame", "args": {}}]),
            ("I could not access a camera frame right now.", []),
        ]
        fake_executor = MagicMock()
        fake_executor.execute.return_value = SimpleNamespace(
            success=False,
            tool_name="analyze_camera_frame",
            result=None,
            error="Camera is not active.",
            verified=False,
            metadata={},
        )

        orch = ChatOrchestrator(ai_provider=fake_provider, tool_executor=fake_executor)
        orch.handle("search this product on amazon", session_id="cb_cam_1")
        # Even though the LLM requested analyze_camera_frame twice, executor must only be hit once!
        assert fake_executor.execute.call_count == 1

    def test_stt_typo_in_and_triggers_visual_and_blocks_generic_product_query(self) -> None:
        from backend.tools.tools.browser_tools import search_amazon_handler

        assert ChatOrchestrator._is_visual_camera_question("product in and on Amazon") is True
        assert ChatOrchestrator._is_visual_camera_question("search the product in my and") is True
        assert ChatOrchestrator._is_generic_product_query("product") is True
        assert ChatOrchestrator._is_generic_product_query("wireless keyboard") is False

        res = search_amazon_handler("product")
        assert res.success is False
        assert "placeholder" in (res.error or "").lower()

        fake_provider = MagicMock()
        fake_provider.tool_schema_format = "gemini"
        fake_provider.generate_reply.return_value = (
            "",
            [{"name": "search_amazon", "args": {"query": "product"}}],
        )
        fake_executor = MagicMock()
        orch = ChatOrchestrator(ai_provider=fake_provider, tool_executor=fake_executor)
        reply = orch.handle("product in and on Amazon", session_id="amz_generic_1")
        assert reply == "What would you like me to search for on Amazon?"
        fake_executor.execute.assert_not_called()

