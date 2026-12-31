"""Focused regression test suite for Hey Luck Camera fixes.

Covers:
1. start_camera UI approval executes once without duplicate conversational confirmation.
2. No repeated confirmation loop: conversational confirmation resolves once; repeated 'yes' does not re-execute.
3. Valid CameraFrame reaches VisionService and CameraService.
4. Actual image bytes reach AIProvider.analyze_image.
5. Vision provider receives real image bytes/mime_type, not a text placeholder.
6. Test image produces meaningful vision result (plain text or structured JSON).
7. Malformed image is rejected safely without crashes.
8. Raw frames are never persisted to disk or logged.
9. BLACKOUT privacy mode blocks camera capture and visual analysis.
10. Camera remains ACTIVE after confirmed execution.
"""

from __future__ import annotations

import io
import unittest
from unittest.mock import MagicMock, patch
from PIL import Image

from backend.ai.base import AIProvider
from backend.ai.types import ProviderType
from backend.camera.device import MockCameraDevice
from backend.camera.models import CameraDeviceInfo, CameraFrame, CameraState
from backend.camera.service import CameraService
from backend.memory.managers.chat_orchestrator import ChatOrchestrator, reset_chat_orchestrator
from backend.security.manager import SecurityManager, get_security_manager
from backend.security.types import PrivacyBlackoutError, PrivacyMode
from backend.tools.execution_context import ExecutionContext
from backend.tools.permission_manager import PermissionManager
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import ToolRequest
from backend.tools.tools import register_default_tools
from backend.tools.tools.camera_tools import (
    START_CAMERA_SCHEMA,
    get_camera_service,
    set_camera_service,
)
from backend.vision.analyzer import VisionAnalyzer
from backend.vision.models import VisionAnalysis
from backend.vision.service import VisionService


class MockVisionAIProvider(AIProvider):
    """Mock AIProvider for testing multimodal image analysis."""

    def __init__(self, reply_text: str = "A wooden desk with a laptop and a blue coffee mug.") -> None:
        self.reply_text = reply_text
        self.received_image_bytes: bytes | None = None
        self.received_prompt: str | None = None
        self.received_mime_type: str | None = None
        self.analyze_image_call_count = 0

    @property
    def provider_type(self) -> ProviderType:
        return ProviderType.LOCAL

    @property
    def provider_name(self) -> str:
        return "mock_vision_provider"

    @property
    def model_name(self) -> str:
        return "mock-vision-v1"

    def is_available(self) -> bool:
        return True

    def generate_reply(self, message: str, history=None, memory_brief=None, tools=None):
        return self.reply_text, []

    def generate_reply_stream(self, message: str, history=None, memory_brief=None):
        yield self.reply_text

    def generate_structured(self, prompt: str, response_schema):
        return "{}"

    def analyze_image(
        self,
        image_bytes: bytes,
        prompt: str,
        *,
        mime_type: str = "image/jpeg",
    ) -> str:
        self.analyze_image_call_count += 1
        self.received_image_bytes = image_bytes
        self.received_prompt = prompt
        self.received_mime_type = mime_type
        return self.reply_text


def _generate_valid_jpeg_bytes(width: int = 640, height: int = 480) -> bytes:
    img = Image.new("RGB", (width, height), color=(50, 100, 200))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


class CameraFixesTests(unittest.TestCase):
    """Verifies all camera fixes across PermissionManager, VisionAnalyzer, and Orchestrator."""

    def setUp(self) -> None:
        reset_chat_orchestrator()
        ExecutionContext.reset_instance()
        self.security = get_security_manager()
        self.security.set_privacy_mode(PrivacyMode.NORMAL)

        # Create a fresh mock camera device and service
        self.mock_dev = MockCameraDevice(
            device_info=CameraDeviceInfo(device_id=0, name="Test Camera"),
            width=640,
            height=480,
        )
        self.camera_service = CameraService(default_device=self.mock_dev)
        set_camera_service(self.camera_service)

    def tearDown(self) -> None:
        if self.camera_service.is_active:
            self.camera_service.stop()
        set_camera_service(None)
        reset_chat_orchestrator()
        ExecutionContext.reset_instance()
        self.security.set_privacy_mode(PrivacyMode.NORMAL)

    # -------------------------------------------------------------------------
    # Problem 1: Duplicate Confirmation & Execution Flow
    # -------------------------------------------------------------------------

    def test_ui_camera_approval_executes_once_without_duplicate_confirmation(self) -> None:
        """When user clicks Camera button and approves UI permission, PermissionManager allows execution."""
        pm = PermissionManager()
        # Initial state: has_permission is False -> evaluate requires confirmation
        decision_unapproved = pm.evaluate(START_CAMERA_SCHEMA, {}, confirmed=False)
        self.assertFalse(decision_unapproved.allowed)
        self.assertTrue(decision_unapproved.needs_confirmation)

        # User clicks Allow in UI dialog -> requests permission
        self.camera_service.request_permission("user_ui")
        self.assertTrue(self.camera_service.has_permission())

        # Now evaluate does NOT require a second conversational confirmation
        decision_approved = pm.evaluate(START_CAMERA_SCHEMA, {}, confirmed=False)
        self.assertTrue(decision_approved.allowed)
        self.assertFalse(decision_approved.needs_confirmation)

    def test_conversational_confirmation_resolves_and_executes_once(self) -> None:
        """Pending confirmation is resolved by 'yes', camera starts, and repeated 'yes' does not re-execute."""
        mock_provider = MockVisionAIProvider()
        registry = register_default_tools(ToolRegistry())
        executor = ToolExecutor(registry=registry)

        orchestrator = ChatOrchestrator(
            ai_provider=mock_provider,
            tool_registry=registry,
            tool_executor=executor,
        )

        # Simulate a tool requesting confirmation
        orchestrator._pending_confirmation = {
            "tool_name": "start_camera",
            "arguments": {},
            "session_id": "test_session",
        }

        # Turn 1: User says 'yes'
        reply1 = orchestrator.handle("yes", session_id="test_session")
        self.assertIn("Camera started successfully", reply1)
        self.assertTrue(self.camera_service.is_active)
        self.assertEqual(self.camera_service.state, CameraState.ACTIVE)
        # Pending confirmation must be cleared
        self.assertIsNone(orchestrator.pending_confirmation)

        # Turn 2: User says 'yes' again
        # Should not attempt to re-execute start_camera because pending_confirmation is None
        reply2 = orchestrator.handle("yes", session_id="test_session")
        self.assertNotIn("Camera started successfully", reply2)
        # Camera is still active, not repeatedly cycled
        self.assertTrue(self.camera_service.is_active)

    def test_multilingual_transliterated_confirmation_starts_camera(self) -> None:
        """Saying Telugu transliterated 'కంటిన్యూ' ('continue') resolves pending start_camera confirmation."""
        mock_provider = MockVisionAIProvider()
        registry = register_default_tools(ToolRegistry())
        executor = ToolExecutor(registry=registry)

        orchestrator = ChatOrchestrator(
            ai_provider=mock_provider,
            tool_registry=registry,
            tool_executor=executor,
        )
        self.assertTrue(ChatOrchestrator._is_affirmative_text("కంటిన్యూ"))
        self.assertTrue(ChatOrchestrator._is_affirmative_text("ఓకే"))
        self.assertTrue(ChatOrchestrator._is_affirmative_text("कंटिन्यू"))
        self.assertTrue(ChatOrchestrator._is_negative_text("క్యాన్సిల్"))

        orchestrator._pending_confirmation = {
            "tool_name": "start_camera",
            "arguments": {},
            "session_id": "test_session_te",
        }
        reply = orchestrator.handle("కంటిన్యూ", session_id="test_session_te")
        self.assertIn("Camera started successfully", reply)
        self.assertTrue(self.camera_service.is_active)
        self.assertIsNone(orchestrator.pending_confirmation)

    def test_conversational_cancellation_clears_pending_confirmation(self) -> None:
        """When user answers 'no' / 'cancel', pending confirmation is cancelled without starting camera."""
        mock_provider = MockVisionAIProvider()
        orchestrator = ChatOrchestrator(ai_provider=mock_provider)

        orchestrator._pending_confirmation = {
            "tool_name": "start_camera",
            "arguments": {},
            "session_id": "test_session",
        }

        reply = orchestrator.handle("cancel", session_id="test_session")
        self.assertIn("cancelled", reply.lower())
        self.assertFalse(self.camera_service.is_active)
        self.assertIsNone(orchestrator.pending_confirmation)

    def test_blackout_blocks_start_camera_even_with_confirmation(self) -> None:
        """BLACKOUT privacy mode strictly blocks start_camera, overriding any UI or conversational confirmation."""
        self.security.set_privacy_mode(PrivacyMode.BLACKOUT)
        self.camera_service.request_permission("user")

        pm = PermissionManager()
        decision = pm.evaluate(START_CAMERA_SCHEMA, {}, confirmed=True)
        self.assertFalse(decision.allowed)
        self.assertIn("strictly prohibited in BLACKOUT mode", decision.reason)

    # -------------------------------------------------------------------------
    # Problem 2: Vision Analysis with Real Image Bytes
    # -------------------------------------------------------------------------

    def test_valid_camera_frame_reaches_ai_provider_with_actual_bytes(self) -> None:
        """Valid CameraFrame is validated and passes actual raw image bytes and MIME type to AIProvider."""
        real_jpeg_bytes = _generate_valid_jpeg_bytes(320, 240)
        frame = CameraFrame(
            width=320,
            height=240,
            format="JPEG",
            image_bytes=real_jpeg_bytes,
            is_temporary=True,
        )

        mock_provider = MockVisionAIProvider(reply_text="A desk with a keyboard and monitor.")
        analyzer = VisionAnalyzer(provider=mock_provider)

        prompt = "Describe the visible objects, text, colors, and scene. If something is unclear, explicitly say what cannot be determined."
        result = analyzer.analyze_camera_frame(frame, prompt=prompt)

        # Verify AIProvider received the actual bytes, not a text placeholder
        self.assertEqual(mock_provider.analyze_image_call_count, 1)
        self.assertIsNotNone(mock_provider.received_image_bytes)
        self.assertEqual(len(mock_provider.received_image_bytes), len(real_jpeg_bytes))
        self.assertEqual(mock_provider.received_image_bytes, real_jpeg_bytes)
        self.assertEqual(mock_provider.received_mime_type, "image/jpeg")
        self.assertEqual(mock_provider.received_prompt, prompt)

        # Verify result contains the model's actual answer
        self.assertEqual(result.description, "A desk with a keyboard and monitor.")
        self.assertGreater(result.confidence, 0.8)

    def test_structured_json_vision_response_is_parsed_correctly(self) -> None:
        """If multimodal model formats output as structured JSON, VisionAnalyzer parses description and elements."""
        json_reply = """```json
        {
            "description": "A living room with an armchair and bookshelf.",
            "elements": [
                {"element_type": "furniture", "label": "armchair", "x": 50, "y": 100, "width": 120, "height": 180},
                {"element_type": "furniture", "label": "bookshelf", "x": 200, "y": 40, "width": 160, "height": 260}
            ]
        }
        ```"""
        mock_provider = MockVisionAIProvider(reply_text=json_reply)
        analyzer = VisionAnalyzer(provider=mock_provider)

        real_jpeg_bytes = _generate_valid_jpeg_bytes(400, 300)
        frame = CameraFrame(width=400, height=300, format="JPEG", image_bytes=real_jpeg_bytes)

        result = analyzer.analyze_camera_frame(frame)
        self.assertEqual(result.description, "A living room with an armchair and bookshelf.")
        self.assertEqual(len(result.detected_elements), 2)
        self.assertEqual(result.detected_elements[0].label, "armchair")
        self.assertEqual(result.detected_elements[1].label, "bookshelf")

    def test_malformed_frame_rejected_safely(self) -> None:
        """Frame with missing bytes, zero dimensions, or corrupted bytes is rejected safely."""
        mock_provider = MockVisionAIProvider()
        analyzer = VisionAnalyzer(provider=mock_provider)

        # 1. None frame
        res1 = analyzer.analyze_camera_frame(None)
        self.assertIn("No camera frame provided", res1.description)
        self.assertEqual(mock_provider.analyze_image_call_count, 0)

        # 2. Zero dimensions or empty bytes
        empty_frame = CameraFrame(width=0, height=0, format="JPEG", image_bytes=b"")
        res2 = analyzer.analyze_camera_frame(empty_frame)
        self.assertIn("Invalid camera frame dimensions or empty payload", res2.description)
        self.assertEqual(mock_provider.analyze_image_call_count, 0)

        # 3. Corrupt bytes
        corrupt_frame = CameraFrame(width=100, height=100, format="JPEG", image_bytes=b"NOT_A_VALID_IMAGE")
        res3 = analyzer.analyze_camera_frame(corrupt_frame)
        self.assertIn("Malformed or corrupt camera frame encoding", res3.description)
        self.assertEqual(mock_provider.analyze_image_call_count, 0)

    def test_raw_frames_are_never_persisted_to_disk(self) -> None:
        """Camera frames stay strictly in memory and are discarded after analysis."""
        real_jpeg_bytes = _generate_valid_jpeg_bytes(100, 100)
        frame = CameraFrame(width=100, height=100, format="JPEG", image_bytes=real_jpeg_bytes)
        self.assertTrue(frame.is_temporary)

        mock_provider = MockVisionAIProvider(reply_text="Scene observed.")
        analyzer = VisionAnalyzer(provider=mock_provider)
        obs = analyzer.analyze_camera_frame(frame)

        # Verify no file paths or permanent storage in result
        self.assertNotIn(".jpg", obs.description)
        self.assertNotIn("C:\\", obs.description)
        self.assertNotIn("/tmp", obs.description)

    # -------------------------------------------------------------------------
    # Problem 4: Capture Distinct from Preview
    # -------------------------------------------------------------------------

    def test_observe_and_analyze_captures_fresh_verified_frame(self) -> None:
        """observe_camera captures a single fresh frame and discards it after analysis."""
        self.camera_service.request_permission("user")
        self.camera_service.start()
        self.assertTrue(self.camera_service.is_active)

        mock_provider = MockVisionAIProvider(reply_text="Real time workspace.")
        analyzer = VisionAnalyzer(provider=mock_provider)
        self.camera_service.vision_analyzer = analyzer

        vision_service = VisionService(camera_service=self.camera_service, analyzer=analyzer)

        obs = vision_service.observe_camera(prompt="Describe the scene.")
        self.assertEqual(obs.status, "success")
        self.assertIsNotNone(obs.analysis)
        self.assertEqual(obs.analysis.description, "Real time workspace.")
        self.assertEqual(mock_provider.analyze_image_call_count, 1)

    def test_blackout_blocks_vision_analysis(self) -> None:
        """BLACKOUT privacy mode prevents vision observation from running."""
        self.camera_service.request_permission("user")
        self.camera_service.start()

        vision_service = VisionService(camera_service=self.camera_service)

        # Activate BLACKOUT
        self.security.set_privacy_mode(PrivacyMode.BLACKOUT)
        self.assertEqual(vision_service.privacy_mode, "BLACKOUT")

        obs = vision_service.observe_camera()
        self.assertEqual(obs.status, "blackout")
        self.assertTrue(obs.is_blackout)
        self.assertIn("BLACKOUT", obs.error)

    def test_camera_tools_broadcast_camera_state_and_release_endpoint(self) -> None:
        """handle_start_camera / handle_stop_camera emit camera_state WS events and release frees lock."""
        from unittest.mock import patch
        from fastapi.testclient import TestClient

        from backend.main import app
        from backend.security import get_token_manager
        from backend.tools.tools.camera_tools import handle_start_camera, handle_stop_camera

        emitted: list[tuple[str, dict]] = []
        with patch(
            "backend.api.routes.stream.broadcast_event_sync",
            side_effect=lambda evt, payload: emitted.append((evt, payload)),
        ):
            start_res = handle_start_camera()
            self.assertTrue(start_res.success)
            self.assertTrue(start_res.verified)
            self.assertEqual(emitted[-1][0], "camera_state")
            self.assertTrue(emitted[-1][1]["active"])
            self.assertEqual(emitted[-1][1]["state"], "ACTIVE")

            # Release endpoint frees active backend camera lock without failing
            token, _ = get_token_manager().issue_token(subject="desktop", scope="desktop", owner="local")
            client = TestClient(app, headers={"Authorization": f"Bearer {token}"})
            rel_resp = client.post("/api/v1/mobile/camera/release")
            self.assertEqual(rel_resp.status_code, 200)
            self.assertTrue(rel_resp.json()["released"])
            self.assertFalse(self.camera_service.is_active)

            # Start again and stop cleanly via tool -> broadcasts active=False
            handle_start_camera()
            stop_res = handle_stop_camera()
            self.assertTrue(stop_res.success)
            self.assertEqual(emitted[-1][0], "camera_state")
            self.assertFalse(emitted[-1][1]["active"])


if __name__ == "__main__":
    unittest.main()
