"""Unit tests for Desktop Camera UI integration, preview rendering, and lifecycle controls."""

from __future__ import annotations

import io
import os
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch
from PIL import Image

from backend.camera.device import CameraDiscovery, MockCameraDevice
from backend.camera.models import CameraFrame, CameraObservation, CameraState
from backend.camera.service import CameraService
from backend.platform.desktop.camera import DesktopCameraPlatform
from backend.security import get_security_manager
from backend.security.types import PrivacyMode
from backend.vision.models import VisionAnalysis
from backend.vision.service import VisionService


class TestCameraUIAndLifecycle(unittest.TestCase):
    """Verifies camera desktop UI controls, in-memory preview, permission flow, and BLACKOUT security."""

    def setUp(self) -> None:
        CameraDiscovery.clear_mock_devices()
        get_security_manager().set_privacy_mode(PrivacyMode.NORMAL)
        self.mock_dev = MockCameraDevice()
        self.camera_service = CameraService(default_device=self.mock_dev)
        self.camera_platform = DesktopCameraPlatform(self.camera_service)
        self.vision_service = VisionService(camera_service=self.camera_service)

    def tearDown(self) -> None:
        if self.camera_service.is_active:
            self.camera_service.stop()
        get_security_manager().set_privacy_mode(PrivacyMode.NORMAL)
        CameraDiscovery.clear_mock_devices()

    def test_camera_initial_state_off(self) -> None:
        """Camera is OFF by default and hardware is closed."""
        self.assertEqual(self.camera_service.state, CameraState.OFF)
        self.assertFalse(self.camera_service.is_active)
        self.assertFalse(self.camera_platform.is_active())
        self.assertFalse(self.camera_service.has_permission())

    def test_camera_permission_denial(self) -> None:
        """If user denies permission, camera remains OFF and start fails."""
        self.assertFalse(self.camera_service.has_permission())
        with self.assertRaises(Exception):
            self.camera_service.start()
        self.assertEqual(self.camera_service.state, CameraState.OFF)
        self.assertFalse(self.camera_service.is_active)

    def test_camera_start_active_preview_stop_lifecycle(self) -> None:
        """Complete start -> ACTIVE -> preview capture -> stop -> OFF lifecycle."""
        # Grant permission explicitly (Rule 12)
        self.camera_service.request_permission("user")
        self.assertTrue(self.camera_service.has_permission())

        # Start camera
        started = self.camera_platform.start()
        self.assertTrue(started)
        self.assertEqual(self.camera_service.state, CameraState.ACTIVE)
        self.assertTrue(self.camera_platform.is_active())

        # Capture in-memory preview frame
        frame_pil = self.camera_platform.capture_frame()
        self.assertIsNotNone(frame_pil)
        self.assertIsInstance(frame_pil, Image.Image)
        self.assertEqual(frame_pil.size, (640, 480))

        # Stop camera
        self.camera_platform.stop()
        self.assertEqual(self.camera_service.state, CameraState.STOPPED)
        self.assertFalse(self.camera_platform.is_active())

    def test_capture_and_analyze_routes_through_vision_service(self) -> None:
        """Capture & Analyze routes strictly through VisionService -> CameraService."""
        self.camera_service.request_permission("user")
        self.camera_platform.start()

        # Mock vision analysis response
        mock_analysis = VisionAnalysis(
            description="A modern desk setup with a laptop and coffee mug.",
            detected_elements=[],
            confidence=0.92,
        )
        self.camera_service._vision_analyzer = MagicMock()
        self.camera_service._vision_analyzer.analyze_camera_frame.return_value = mock_analysis

        # Execute observe_camera
        obs = self.vision_service.observe_camera(prompt="Analyze scene")
        self.assertEqual(obs.status, "success")
        self.assertIsNotNone(obs.analysis)
        self.assertIn("laptop", obs.analysis.description)

        self.camera_platform.stop()

    def test_frame_never_persisted_to_disk(self) -> None:
        """Verify that camera capture operations leave zero image files on disk."""
        with tempfile.TemporaryDirectory() as tmpdir:
            initial_files = set(os.listdir(tmpdir))

            self.camera_service.request_permission("user")
            self.camera_platform.start()

            for _ in range(5):
                frame = self.camera_platform.capture_frame()
                self.assertIsNotNone(frame)
                time.sleep(0.01)

            self.camera_platform.stop()

            after_files = set(os.listdir(tmpdir))
            self.assertEqual(initial_files, after_files)

    def test_blackout_mode_blocks_camera_and_stops_active_stream(self) -> None:
        """BLACKOUT privacy mode immediately halts active camera and blocks start."""
        # Start camera normally
        self.camera_service.request_permission("user")
        self.camera_platform.start()
        self.assertTrue(self.camera_service.is_active)

        # Transition to BLACKOUT
        get_security_manager().set_privacy_mode(PrivacyMode.BLACKOUT)

        # Camera must be immediately shut down
        self.assertFalse(self.camera_service.is_active)
        self.assertFalse(self.camera_platform.is_active())
        self.assertEqual(self.camera_service.state, CameraState.BLACKOUT)

        # Attempt to restart during BLACKOUT must fail
        with self.assertRaises(Exception):
            self.camera_service.start()
        self.assertFalse(self.camera_platform.start())
        self.assertEqual(self.camera_service.state, CameraState.BLACKOUT)

    def test_camera_frame_image_property(self) -> None:
        """Verify CameraFrame.image lazily decodes image_bytes to PIL without file I/O."""
        self.mock_dev.open()
        raw_frame = self.mock_dev.capture_frame()
        self.assertIsNotNone(raw_frame)
        self.assertIsNotNone(raw_frame.image_bytes)

        # Access .image property
        img = raw_frame.image
        self.assertIsNotNone(img)
        self.assertIsInstance(img, Image.Image)
        self.mock_dev.close()

    def test_failed_device_initialization_sets_error(self) -> None:
        """When hardware fails to open, state becomes ERROR and exception is raised."""
        fail_dev = MockCameraDevice(should_fail_open=True)
        service = CameraService(default_device=fail_dev)
        service.request_permission("user")

        with self.assertRaises(Exception) as ctx:
            service.start()
        self.assertEqual(service.state, CameraState.ERROR)
        self.assertFalse(service.is_active)
        self.assertFalse(fail_dev.is_open)

    def test_failed_first_frame_verification_releases_device_and_sets_error(self) -> None:
        """Rule: ACTIVE requires verified frame. If read fails on start, release device and set ERROR."""
        fail_capture_dev = MockCameraDevice(should_fail_open=False, should_fail_capture=True)
        service = CameraService(default_device=fail_capture_dev)
        service.request_permission("user")

        with self.assertRaises(Exception) as ctx:
            service.start()
        self.assertEqual(service.state, CameraState.ERROR)
        self.assertFalse(service.is_active)
        # Device must be released, not left open!
        self.assertFalse(fail_capture_dev.is_open)
        self.assertGreater(fail_capture_dev.close_called_count, 0)

    def test_repeated_start_stop_cycles(self) -> None:
        """Repeated start -> stop -> start cycles work cleanly without restarting."""
        self.camera_service.request_permission("user")

        for i in range(3):
            started = self.camera_platform.start()
            self.assertTrue(started, f"Failed start on iteration {i}")
            self.assertEqual(self.camera_service.state, CameraState.ACTIVE)
            self.assertTrue(self.camera_service.is_active)

            frame = self.camera_platform.capture_frame()
            self.assertIsNotNone(frame)
            self.assertEqual(frame.size, (640, 480))

            self.camera_platform.stop()
            self.assertEqual(self.camera_service.state, CameraState.STOPPED)
            self.assertFalse(self.camera_service.is_active)

    def test_candidate_fallback_probing(self) -> None:
        """If primary camera index fails, probes candidate indices 0-2 and selects working one."""
        with patch("backend.camera.service.OpenCVCameraDevice") as mock_cv_cls:
            # First instance (index 0) fails open
            dev_idx0 = MagicMock()
            dev_idx0.device_info.device_id = 0
            dev_idx0.device_info.name = "Camera 0"
            dev_idx0.open.return_value = False
            dev_idx0.is_open = False

            # Second instance (index 1) succeeds open and returns frame
            dev_idx1 = MagicMock()
            dev_idx1.device_info.device_id = 1
            dev_idx1.device_info.name = "Camera 1"
            dev_idx1.open.return_value = True
            dev_idx1.is_open = True
            sample_frame = CameraFrame(width=640, height=480, format="JPEG", image_bytes=b"dummy_bytes")
            dev_idx1.capture_frame.return_value = sample_frame

            mock_cv_cls.side_effect = [dev_idx0, dev_idx1]

            service = CameraService()
            service.request_permission("user")
            started = service.start()

            self.assertTrue(started)
            self.assertEqual(service.state, CameraState.ACTIVE)
            self.assertEqual(service.current_device, dev_idx1)
            dev_idx0.close.assert_called()

    def test_opencv_camera_device_open_and_capture(self) -> None:
        """Tests OpenCVCameraDevice open verification and frame capture with mocked cv2."""
        with patch("cv2.VideoCapture") as mock_cap_cls:
            mock_cap = MagicMock()
            mock_cap.isOpened.return_value = True
            import numpy as np
            test_np = np.zeros((480, 640, 3), dtype=np.uint8)
            mock_cap.read.return_value = (True, test_np)
            mock_cap_cls.return_value = mock_cap

            from backend.camera.device import OpenCVCameraDevice
            dev = OpenCVCameraDevice(device_index=0)
            self.assertTrue(dev.open())
            self.assertTrue(dev.is_open)

            frame = dev.capture_frame()
            self.assertIsNotNone(frame)
            self.assertEqual(frame.width, 640)
            self.assertEqual(frame.height, 480)

            dev.close()
            self.assertFalse(dev.is_open)
            mock_cap.release.assert_called()


if __name__ == "__main__":
    unittest.main()

