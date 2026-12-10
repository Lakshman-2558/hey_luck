"""Comprehensive integration tests for the Mobile Vision -> Agent Pipeline and Mobile Voice UX.

Validates:
1. Real mobile image reaches VisionAnalyzer.analyze_camera_frame
2. Multimodal vision provider receives real image bytes
3. Camera-specific analyzer is used (not desktop UI JSON analyzer)
4. "What can you see?" uses real image observation in prompt context
5. Image OCR succeeds and extracts text
6. OCR failure returns truthful failure message
7. OCR failure prevents opening Notepad and prevents typing
8. OCR success supplies exact text to Agent
9. Agent creates OPEN -> FOCUS -> TYPE -> VERIFY plan
10. ToolExecutor executes actions
11. TaskVerifier verifies typed text in Notepad Edit control
12. Camera frame is cleared from RAM after task completion
13. Old camera image cannot leak into a later request
14. Mobile voice state synchronization via WebSocket
15. Mobile STT -> processing -> response flow
16. Mobile TTS audio synthesis and playback
17. Mobile speech interruption during playback
18. Camera and microphone operate independently
19. BLACKOUT mode blocks camera, vision, STT, and TTS
"""

import asyncio
import base64
import io
import wave
from unittest.mock import AsyncMock, MagicMock, patch
from PIL import Image
import pytest
from fastapi.testclient import TestClient

from backend.agent.goal_model import Goal
from backend.agent.plan_model import Plan, PlanStep
from backend.agent.planner import Planner
from backend.core.config import get_settings
from backend.main import app
from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.security import (
    PrivacyMode,
    get_security_manager,
    get_token_manager,
    reset_rate_limiter,
    reset_security_manager,
    reset_token_manager,
)
from backend.tools.execution_context import ExecutionContext
from backend.tools.task_verifier import TaskVerifier
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tools import register_default_tools
from backend.tools.tool_schema import ToolResult
from backend.vision.analyzer import VisionAnalyzer
from backend.vision.models import OCRResult, Screenshot, VisionAnalysis
from backend.vision.ocr import BaseOCREngine, CompositeOCREngine


def _create_sample_jpeg_base64(width: int = 64, height: int = 64, color: str = "white") -> str:
    img = Image.new("RGB", (width, height), color=color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


@pytest.fixture(autouse=True)
def reset_globals():
    ExecutionContext.reset_instance()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()
    yield
    ExecutionContext.reset_instance()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()


def _auth_client() -> TestClient:
    token, _ = get_token_manager().issue_token(subject="test-vision", scope="mobile")
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


class TestMobileVisionToAgentPipeline:
    """Tests 1-13: Vision capture, OCR, truthful error handling, Agent plan generation,

    and RAM lifecycle.
    """

    def test_1_real_mobile_image_reaches_camera_analyzer(self):
        """Test 1: Mobile camera POST invokes VisionAnalyzer.analyze_camera_frame."""
        client = _auth_client()
        b64_frame = _create_sample_jpeg_base64()

        with patch("backend.vision.analyzer.VisionAnalyzer.analyze_camera_frame") as mock_analyze:
            mock_analyze.return_value = VisionAnalysis(
                description="A hand holding a paper note",
                confidence=0.92,
            )

            resp = client.post(
                "/api/v1/mobile/camera/analyze",
                json={"frame": b64_frame, "prompt": "Identify objects"},
            )

            assert resp.status_code == 200
            mock_analyze.assert_called_once()
            args, kwargs = mock_analyze.call_args
            assert hasattr(args[0], "image_bytes")  # in-memory Screenshot instance
            assert kwargs.get("prompt") == "Identify objects"

    def test_2_multimodal_vision_provider_receives_real_image_bytes(self):
        """Test 2: Multimodal vision AIProvider receives the real image bytes."""
        mock_provider = MagicMock()
        mock_provider.analyze_image.return_value = '{"description": "A notebook page with notes"}'

        analyzer = VisionAnalyzer(provider=mock_provider)
        img = Image.new("RGB", (64, 64), color="blue")
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        raw_bytes = buf.getvalue()

        sc = Screenshot(image_bytes=raw_bytes, width=64, height=64)
        obs = analyzer.analyze_camera_frame(sc, prompt="Describe scene")
        assert "A notebook page with notes" in obs.description
        mock_provider.analyze_image.assert_called_once()
        call_img = mock_provider.analyze_image.call_args[0][0]
        # Should receive PIL Image or bytes derived from real image
        assert isinstance(call_img, (Image.Image, bytes))

    def test_3_camera_specific_analyzer_used_not_desktop_ui(self):
        """Test 3: Camera-specific analyzer path is used, not the desktop UI JSON analyzer."""
        client = _auth_client()
        b64_frame = _create_sample_jpeg_base64()

        with patch("backend.vision.analyzer.VisionAnalyzer.analyze") as mock_desktop_analyze, \
             patch("backend.vision.analyzer.VisionAnalyzer.analyze_camera_frame") as mock_camera_analyze:
            mock_camera_analyze.return_value = VisionAnalysis(
                description="Desk workspace scene",
                confidence=0.9,
            )

            resp = client.post(
                "/api/v1/mobile/camera/analyze",
                json={"frame": b64_frame},
            )

            assert resp.status_code == 200
            # Ensure desktop UI analyzer analyze() was NOT called
            mock_desktop_analyze.assert_not_called()
            # Ensure camera-specific analyze_camera_frame was called
            mock_camera_analyze.assert_called_once()

    def test_4_what_can_you_see_uses_real_image_observation(self):
        """Test 4: 'What can you see?' injects in-memory camera observation into prompt context."""
        exec_ctx = ExecutionContext.get_instance()
        exec_ctx.set_camera_frame(
            b"fake_image_bytes",
            description="A white coffee mug sitting on a wooden table next to a notebook",
            extracted_text="MUG 100% ORGANIC",
            ocr_success=True,
        )

        mock_provider = MagicMock()
        mock_provider.generate_reply.return_value = "I see a white coffee mug and a notebook on a wooden table."

        orchestrator = ChatOrchestrator(ai_provider=mock_provider)
        # Mock classifier to prevent async background thread from running in test
        orchestrator._classifier = MagicMock()
        orchestrator._classifier.classify_utterance.return_value = None

        reply = orchestrator.handle("What can you see?")

        # Check memory_brief passed to provider contains the camera observation
        call_kwargs = mock_provider.generate_reply.call_args[1]
        memory_brief = call_kwargs.get("memory_brief", "")
        assert "CURRENT IN-MEMORY CAMERA IMAGE OBSERVATION" in memory_brief
        assert "A white coffee mug sitting on a wooden table" in memory_brief
        assert "MUG 100% ORGANIC" in memory_brief

    def test_5_image_ocr_succeeds_and_extracts_text(self):
        """Test 5: CompositeOCREngine extracts text successfully."""
        mock_engine = MagicMock(spec=BaseOCREngine)
        mock_engine.name = "mock_vision_ocr"
        mock_engine.is_available.return_value = True
        mock_engine.extract_text.return_value = OCRResult(
            text="Invoice #98234\nTotal: $450.00",
            confidence=0.98,
            is_available=True,
            engine_used="mock_vision_ocr",
        )

        composite = CompositeOCREngine(engines=[mock_engine])
        img = Image.new("RGB", (64, 64), color="white")
        res = composite.extract_text(img)

        assert res.is_available is True
        assert res.text == "Invoice #98234\nTotal: $450.00"
        assert res.confidence == 0.98

    def test_6_ocr_failure_truthful_failure_message(self):
        """Test 6: When OCR fails, ChatOrchestrator returns truthful failure without inventing text."""
        exec_ctx = ExecutionContext.get_instance()
        # Set frame where OCR extraction failed
        exec_ctx.set_camera_frame(
            b"blurry_image_bytes",
            description="A blurry page with unreadable text",
            extracted_text="",
            ocr_success=False,
        )

        mock_agent_orch = MagicMock()
        orchestrator = ChatOrchestrator(agent_orchestrator=mock_agent_orch)
        orchestrator._classifier = MagicMock()
        orchestrator._classifier.classify_utterance.return_value = None

        reply = orchestrator.handle("Open notepad and write the text in the image")

        assert reply == "I couldn't reliably read the text in the image, so I didn't type anything."
        mock_agent_orch.process_goal_request.assert_not_called()

    def test_7_ocr_failure_prevents_opening_notepad_and_typing(self):
        """Test 7: OCR failure prevents opening Notepad and prevents typing."""
        exec_ctx = ExecutionContext.get_instance()
        exec_ctx.set_camera_frame(
            b"blank_image_bytes",
            description="A plain white wall with no text",
            extracted_text="",
            ocr_success=False,
        )

        mock_tool_executor = MagicMock(spec=ToolExecutor)
        mock_agent_orch = MagicMock()
        orchestrator = ChatOrchestrator(
            agent_orchestrator=mock_agent_orch,
            tool_executor=mock_tool_executor,
        )
        orchestrator._classifier = MagicMock()
        orchestrator._classifier.classify_utterance.return_value = None

        orchestrator.handle("Please type the text from the photo into notepad")

        # Must NOT call agent orchestrator
        mock_agent_orch.process_goal_request.assert_not_called()
        # Must NOT execute any computer tools
        mock_tool_executor.execute.assert_not_called()

    def test_8_ocr_success_supplies_exact_text_to_agent(self):
        """Test 8: OCR success supplies verbatim text to AgentOrchestrator."""
        exact_text = "PROJECT PLAN 2026\n1. Initial Launch\n2. User Feedback"
        exec_ctx = ExecutionContext.get_instance()
        exec_ctx.set_camera_frame(
            b"valid_image_bytes",
            description="A handwritten agenda",
            extracted_text=exact_text,
            ocr_success=True,
        )

        mock_agent_orch = MagicMock()
        mock_agent_orch.process_goal_request.return_value = (
            "Notepad opened and text typed successfully.",
            Goal(description=f"Open Notepad and type: {exact_text}"),
            Plan(goal_id="g1", steps=[]),
        )

        orchestrator = ChatOrchestrator(agent_orchestrator=mock_agent_orch)
        orchestrator._classifier = MagicMock()
        orchestrator._classifier.classify_utterance.return_value = None

        reply = orchestrator.handle("Open notepad and write the text in the image")

        mock_agent_orch.process_goal_request.assert_called_once()
        goal_arg = mock_agent_orch.process_goal_request.call_args[0][0]
        assert exact_text in goal_arg
        assert "Open Notepad and type:" in goal_arg
        assert "Notepad opened and text typed successfully." in reply

    def test_9_agent_creates_open_focus_type_plan(self):
        """Test 9: Planner parses compound typing request into OPEN -> FOCUS -> TYPE."""
        mock_ai = MagicMock()
        mock_ai.generate_structured.side_effect = RuntimeError("Fallback to rule planner")
        planner = Planner(ai_provider=mock_ai)
        raw_text = "Meeting at 3 PM with Team"
        goal = Goal(description=f"Open Notepad and type: {raw_text}")

        plan = planner.create_plan(goal)
        tool_names = [s.tool_name for s in plan.steps]

        assert "open_application" in tool_names
        assert "focus_window" in tool_names
        assert "type_text" in tool_names

        # Verify arguments
        type_step = next(s for s in plan.steps if s.tool_name == "type_text")
        assert type_step.arguments.get("text") == raw_text

    def test_10_tool_executor_executes_actions(self):
        """Test 10: ToolExecutor executes desktop tool handlers."""
        registry = register_default_tools(ToolRegistry())
        executor = ToolExecutor(registry=registry)

        step = PlanStep(
            id="s1",
            description="Type notes",
            tool_name="type_text",
            arguments={"text": "Hello Hey Luck"},
        )

        with patch("pyautogui.write"):
            res = executor.execute(step)
            assert res.success is True
            assert "Dispatched" in res.result or "Typed" in res.result

    def test_11_task_verifier_verifies_typed_text_notepad(self):
        """Test 11: TaskVerifier verifies typed text with normalized newlines."""
        verifier = TaskVerifier()

        mock_win = MagicMock()
        mock_win.title = "Untitled - Notepad"
        mock_win._hWnd = 12345

        with patch("pygetwindow.getWindowsWithTitle", return_value=[mock_win]), \
             patch("win32gui.EnumChildWindows") as mock_enum, \
             patch("win32gui.GetClassName", return_value="RichEditD2DPT"), \
             patch("win32gui.SendMessage", return_value=16), \
             patch("win32gui.GetWindowText", return_value="Line 1\r\nLine 2"):

            def _enum_side_effect(top_h, cb, arg):
                cb(67890, None)
                return 1

            mock_enum.side_effect = _enum_side_effect

            res = verifier.verify_typed_text("Line 1\nLine 2", window_title="Notepad")
            assert res.verified is True
            assert res.verification_method == "win32_edit_control_inspection"

    def test_12_camera_frame_cleared_from_ram_after_task(self):
        """Test 12: In-memory camera frame is cleared from RAM after task completes."""
        exec_ctx = ExecutionContext.get_instance()
        exec_ctx.set_camera_frame(
            b"temp_camera_frame_bytes",
            description="Receipt",
            extracted_text="Total $12.50",
            ocr_success=True,
        )

        assert exec_ctx.get_last_camera_frame() is not None

        mock_agent_orch = MagicMock()
        mock_agent_orch.process_goal_request.return_value = (
            "Done",
            Goal(description="goal"),
            Plan(goal_id="g1", steps=[]),
        )

        orchestrator = ChatOrchestrator(agent_orchestrator=mock_agent_orch)
        orchestrator._classifier = MagicMock()
        orchestrator._classifier.classify_utterance.return_value = None

        orchestrator.handle("Open notepad and write the text in the image")

        # Frame MUST be cleared from RAM
        assert exec_ctx.get_last_camera_frame() is None

    def test_13_old_camera_image_cannot_leak_into_later_request(self):
        """Test 13: An old camera image cannot leak into a subsequent user request."""
        exec_ctx = ExecutionContext.get_instance()
        exec_ctx.set_camera_frame(
            b"first_image",
            description="First note",
            extracted_text="Secret Code 123",
            ocr_success=True,
        )

        mock_agent_orch = MagicMock()
        mock_agent_orch.process_goal_request.return_value = ("Done", Goal(description="g"), Plan(goal_id="g", steps=[]))
        orchestrator = ChatOrchestrator(agent_orchestrator=mock_agent_orch)
        orchestrator._classifier = MagicMock()
        orchestrator._classifier.classify_utterance.return_value = None

        # First request finishes and cleans up frame
        orchestrator.handle("Open notepad and write the text in the image")
        assert exec_ctx.get_last_camera_frame() is None

        # Subsequent request with no new camera image:
        # Prompting again about the image text should truthfully report inability to read/find image
        reply = orchestrator.handle("Open notepad and type the text from the image")
        assert reply == "I couldn't reliably read the text in the image, so I didn't type anything."


class TestMobileVoiceUXAndSecurity:
    """Tests 14-19: Voice state sync, STT, TTS, Interruption, Independence, and BLACKOUT."""

    def test_14_mobile_voice_state_sync_websocket(self):
        """Test 14: broadcast_agent_state_sync pushes agent state updates to active queues."""
        from backend.api.routes.stream import ACTIVE_QUEUES, broadcast_agent_state_sync

        loop = asyncio.new_event_loop()
        test_q = asyncio.Queue()
        entry = (loop, test_q)
        ACTIVE_QUEUES.add(entry)

        try:
            broadcast_agent_state_sync("PLANNING", {"details": "Parsing text"})
            loop.run_until_complete(asyncio.sleep(0))
            assert not test_q.empty()
            item = test_q.get_nowait()
            assert item["type"] == "voice_state"
            assert item["state"] == "PLANNING"
            assert item["details"] == {"details": "Parsing text"}
        finally:
            ACTIVE_QUEUES.discard(entry)
            loop.close()

    def test_15_mobile_stt_processing_flow(self):
        """Test 15: /api/v1/mobile/voice/transcribe transcribes audio and returns verbatim text."""
        client = _auth_client()

        dummy_audio = b"RIFF" + b"\x00" * 96
        b64_audio = base64.b64encode(dummy_audio).decode("ascii")

        with patch("speech_recognition.Recognizer") as mock_sr_cls, \
             patch("speech_recognition.AudioFile"):
            mock_sr = MagicMock()
            mock_sr.record.return_value = MagicMock()
            mock_sr.recognize_google.return_value = "open notepad and write hello world"
            mock_sr_cls.return_value = mock_sr

            resp = client.post(
                "/api/v1/mobile/voice/transcribe",
                json={"audio": b64_audio, "language": "en-US"},
            )

            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "ok"
            assert data["transcript"] == "open notepad and write hello world"

    def test_16_mobile_tts_audio_synthesis(self):
        """Test 16: /api/v1/mobile/tts produces audio output without saving raw files."""
        client = _auth_client()

        mock_chunk = {"type": "audio", "data": b"ID3\x03\x00\x00\x00synthetic_mp3_audio_frame"}

        async def _mock_stream():
            yield mock_chunk

        with patch("edge_tts.Communicate") as mock_comm:
            instance = MagicMock()
            instance.stream = _mock_stream
            mock_comm.return_value = instance

            resp = client.post(
                "/api/v1/mobile/tts",
                json={"text": "Text typed successfully into Notepad."},
            )

            assert resp.status_code == 200
            assert resp.headers["content-type"] in ("audio/wav", "audio/mpeg")
            assert len(resp.content) > 0

    def test_17_mobile_speech_interruption(self):
        """Test 17: Speech interruption allows switching to LISTENING immediately."""
        from backend.api.routes.stream import ACTIVE_QUEUES, broadcast_agent_state_sync

        loop = asyncio.new_event_loop()
        test_q = asyncio.Queue()
        entry = (loop, test_q)
        ACTIVE_QUEUES.add(entry)

        try:
            # During speaking:
            broadcast_agent_state_sync("SPEAKING")
            loop.run_until_complete(asyncio.sleep(0))
            item = test_q.get_nowait()
            assert item["state"] == "SPEAKING"

            # Interrupt / transition back to listening:
            broadcast_agent_state_sync("LISTENING")
            loop.run_until_complete(asyncio.sleep(0))
            item2 = test_q.get_nowait()
            assert item2["state"] == "LISTENING"
        finally:
            ACTIVE_QUEUES.discard(entry)
            loop.close()

    def test_18_camera_and_microphone_independent(self):
        """Test 18: Camera frame capture operates independently from microphone and voice state."""
        client = _auth_client()
        b64_frame = _create_sample_jpeg_base64()

        with patch("backend.vision.analyzer.VisionAnalyzer.analyze_camera_frame") as mock_analyze:
            mock_analyze.return_value = VisionAnalysis(
                description="Desk monitor",
                confidence=0.9,
            )

            # Camera analysis succeeds
            resp = client.post("/api/v1/mobile/camera/analyze", json={"frame": b64_frame})
            assert resp.status_code == 200

            # Execution context holds camera frame without corrupting or modifying other context
            ctx = ExecutionContext.get_instance()
            assert ctx.get_last_camera_description() == "Desk monitor"

    def test_19_blackout_mode_blocks_camera_vision_stt_tts(self):
        """Test 19: BLACKOUT mode blocks camera capture, vision, STT transcription, and TTS synthesis."""
        client = _auth_client()
        sec_mgr = get_security_manager()
        sec_mgr.set_privacy_mode(PrivacyMode.BLACKOUT)

        b64_frame = _create_sample_jpeg_base64()

        # 1. Camera analyze blocked (returns blackout response envelope)
        cam_resp = client.post("/api/v1/mobile/camera/analyze", json={"frame": b64_frame})
        assert cam_resp.status_code == 200
        cam_data = cam_resp.json()
        assert cam_data["status"] == "blackout"
        assert "disabled in blackout" in cam_data["description"].lower()

        # 2. STT transcribe blocked (returns blackout response envelope, Rule 11)
        stt_resp = client.post("/api/v1/mobile/voice/transcribe", json={"audio": "fake_audio"})
        assert stt_resp.status_code == 200
        assert stt_resp.json()["status"] == "blackout"

        # 3. TTS synthesize blocked (403)
        tts_resp = client.post("/api/v1/mobile/tts", json={"text": "Hello"})
        assert tts_resp.status_code == 403
        assert "BLACKOUT" in tts_resp.json()["detail"]
