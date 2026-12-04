"""Tests verifying immediate BLACKOUT cutoffs across microphone, camera, vision, cloud AI, and reminders.

Phase 9: Centralized Privacy, Blackout and Voice Security.
"""

import time
import unittest
from unittest.mock import MagicMock, patch

from backend.ai.base import AIProvider
from backend.ai.manager import AIProviderManager
from backend.ai.types import AIMode, ProviderMetadata, ProviderType
from backend.camera.device import MockCameraDevice
from backend.camera.models import CameraState
from backend.camera.service import CameraPrivacyError, CameraService
from backend.security import (
    PrivacyBlackoutError,
    PrivacyMode,
    SecurityManager,
    get_security_manager,
    reset_security_manager,
    set_security_manager,
)
from backend.services.reminder_service import Reminder, ReminderService
from backend.tools.permission_manager import PermissionManager
from backend.tools.tool_schema import PermissionLevel, ToolSchema
from backend.vision.capture import ScreenCaptureEngine
from backend.vision.service import VisionService
from backend.voice.audio_input import AudioInput


class TestBlackoutCutoffs(unittest.TestCase):
    """Proves that BLACKOUT mode immediately and deterministically disables all prohibited operations."""

    def setUp(self) -> None:
        reset_security_manager()
        self.sec_mgr = SecurityManager(privacy_mode=PrivacyMode.NORMAL)
        set_security_manager(self.sec_mgr)

    def tearDown(self) -> None:
        reset_security_manager()

    # -------------------------------------------------------------------------
    # 1. Microphone & AudioInput Cutoff
    # -------------------------------------------------------------------------

    def test_blackout_prevents_microphone_start(self) -> None:
        """AudioInput.start_listening() must raise PrivacyBlackoutError in BLACKOUT mode."""
        self.sec_mgr.set_privacy_mode(PrivacyMode.BLACKOUT)
        audio_in = AudioInput()

        with self.assertRaises(PrivacyBlackoutError):
            audio_in.start_listening()

        self.assertFalse(audio_in.is_listening)
        self.assertFalse(audio_in.is_microphone_active)

    def test_blackout_immediately_stops_active_microphone_and_purges_queue(self) -> None:
        """Transitioning to BLACKOUT while AudioInput is active stops capture and clears frames."""
        audio_in = AudioInput()
        with patch.object(audio_in, "_capture_loop"):
            audio_in._is_listening = True
            # Enqueue some dummy PCM frames
            audio_in._audio_queue.put(b"raw_audio_frame_1")
            audio_in._audio_queue.put(b"raw_audio_frame_2")
            self.assertEqual(audio_in._audio_queue.qsize(), 2)

            # Trigger BLACKOUT
            self.sec_mgr.set_privacy_mode(PrivacyMode.BLACKOUT)

            # Verification: capture stopped and queue purged
            self.assertFalse(audio_in.is_listening)
            self.assertFalse(audio_in.is_microphone_active)
            self.assertEqual(audio_in._audio_queue.qsize(), 0)

    # -------------------------------------------------------------------------
    # 2. Camera Subsystem Cutoff
    # -------------------------------------------------------------------------

    def test_blackout_immediately_stops_camera_and_blocks_capture(self) -> None:
        """CameraService must transition to CameraState.BLACKOUT and raise errors on capture."""
        mock_dev = MockCameraDevice()
        camera = CameraService(default_device=mock_dev, privacy_mode="NORMAL")
        camera.request_permission(granted_by="user")
        camera.start()
        self.assertTrue(camera.is_active)
        self.assertEqual(camera.state, CameraState.ACTIVE)

        # Trigger BLACKOUT via central SecurityManager
        self.sec_mgr.set_privacy_mode(PrivacyMode.BLACKOUT)

        # Verification: hardware closed and state is BLACKOUT
        self.assertEqual(camera.state, CameraState.BLACKOUT)
        self.assertFalse(camera.is_active)
        self.assertFalse(camera.is_camera_active)

        # Subsequent operations strictly blocked
        with self.assertRaises(CameraPrivacyError):
            camera.start()

        with self.assertRaises(CameraPrivacyError):
            camera.capture_frame()

    # -------------------------------------------------------------------------
    # 3. Vision & Screen Capture Cutoff
    # -------------------------------------------------------------------------

    def test_blackout_blocks_screen_capture_and_active_window(self) -> None:
        """VisionService must return blackout observation tokens and never touch the screen."""
        mock_capture = MagicMock(spec=ScreenCaptureEngine)
        vision = VisionService(capture_engine=mock_capture, privacy_mode="NORMAL")

        self.sec_mgr.set_privacy_mode(PrivacyMode.BLACKOUT)

        obs = vision.observe_screen()
        self.assertEqual(obs.status, "blackout")
        self.assertEqual(obs.privacy_mode, "BLACKOUT")
        self.assertIn("prohibited", obs.error.lower())

        # Assert no screenshot or window capture was performed
        mock_capture.capture_fullscreen.assert_not_called()
        mock_capture.capture_active_window.assert_not_called()

        # Active window metadata returns None in blackout
        self.assertIsNone(vision.get_active_window_metadata())

    # -------------------------------------------------------------------------
    # 4. Cloud AI Request Cutoff
    # -------------------------------------------------------------------------

    def test_blackout_blocks_cloud_ai_requests(self) -> None:
        """AIProviderManager must never call cloud providers when in BLACKOUT mode."""
        mock_cloud = MagicMock(spec=AIProvider)
        mock_cloud.is_available.return_value = True
        mock_cloud.provider_name = "cloud_gemini"

        ai_manager = AIProviderManager(
            local_provider=None,
            cloud_provider=mock_cloud,
            mode=AIMode.CLOUD_ONLY,
        )

        # Cloud available in NORMAL mode
        self.assertTrue(ai_manager.is_available())

        # Switch to BLACKOUT
        self.sec_mgr.set_privacy_mode(PrivacyMode.BLACKOUT)

        # Cloud is immediately unavailable in BLACKOUT
        self.assertFalse(ai_manager.is_available())

        # Attempting generate_reply raises PrivacyBlackoutError
        with self.assertRaises(PrivacyBlackoutError):
            ai_manager.generate_reply("Test query")

        # Verify cloud provider was NEVER called
        mock_cloud.generate_reply.assert_not_called()

    def test_blackout_routes_to_local_ai_if_available(self) -> None:
        """In AUTO mode during BLACKOUT, local AI is used and cloud AI is untouched."""
        mock_local = MagicMock(spec=AIProvider)
        mock_local.is_available.return_value = True
        mock_local.provider_name = "local_ollama"
        mock_local.provider_type = ProviderType.LOCAL
        mock_local.generate_reply.return_value = ("Local offline answer", [])
        mock_local.get_metadata.return_value = ProviderMetadata(
            provider_type=ProviderType.LOCAL.value,
            provider_name="local_ollama",
            model="llama3.2",
            latency=0.1,
            fallback_used=False,
            success=True,
        )

        mock_cloud = MagicMock(spec=AIProvider)
        mock_cloud.is_available.return_value = True
        mock_cloud.provider_name = "cloud_gemini"

        ai_manager = AIProviderManager(
            local_provider=mock_local,
            cloud_provider=mock_cloud,
            mode=AIMode.AUTO,
        )

        self.sec_mgr.set_privacy_mode(PrivacyMode.BLACKOUT)

        reply = ai_manager.generate_reply("Private local query")
        self.assertEqual(reply, ("Local offline answer", []))

        # Cloud was NEVER touched
        mock_cloud.generate_reply.assert_not_called()

    # -------------------------------------------------------------------------
    # 5. Notification Suppression & Tool Blocking
    # -------------------------------------------------------------------------

    def test_blackout_suppresses_reminder_notifications(self) -> None:
        """ReminderService must suppress desktop notifications when in BLACKOUT mode."""
        notified = []

        def callback(text: str, r: Reminder) -> None:
            notified.append(text)

        service = ReminderService.get_instance()
        service.set_notify_callback(callback)

        dummy_reminder = Reminder(
            id=999,
            message="Sensitive Meeting",
            trigger_time="2026-09-10T12:00:00",
            original_time="2026-09-10T12:00:00",
            recurrence=None,
            status="PENDING",
            missed_notified=False,
            snooze_count=0,
            created_at="2026-09-10T12:00:00",
            updated_at="2026-09-10T12:00:00",
        )

        # Trigger notification under BLACKOUT
        self.sec_mgr.set_privacy_mode(PrivacyMode.BLACKOUT)
        service._dispatch_notification("Reminder: Secret Meeting", reminder=dummy_reminder)

        # Notification suppressed!
        self.assertEqual(len(notified), 0)

    def test_blackout_overrides_permissions_for_prohibited_tools(self) -> None:
        """Prohibited tools like take_screenshot or start_camera must be denied in BLACKOUT even if confirmed."""
        perm_mgr = PermissionManager(security_manager=self.sec_mgr)

        schema = ToolSchema(
            name="take_screenshot",
            description="Captures screen",
            parameters=[],
            permission_level=PermissionLevel.LOW_RISK,
        )

        # Normal mode -> allowed
        decision_normal = perm_mgr.evaluate(schema, {}, confirmed=True)
        self.assertTrue(decision_normal.allowed)

        # Blackout mode -> denied even with confirmed=True
        self.sec_mgr.set_privacy_mode(PrivacyMode.BLACKOUT)
        decision_blackout = perm_mgr.evaluate(schema, {}, confirmed=True)
        self.assertFalse(decision_blackout.allowed)
        self.assertIn("strictly prohibited in BLACKOUT mode", decision_blackout.reason)


if __name__ == "__main__":
    unittest.main()
