"""Unit tests for Vision privacy boundaries (BLACKOUT mode and zero persistence)."""

import os
import unittest
from unittest.mock import MagicMock, patch
from PIL import Image

from backend.vision.capture import ScreenCaptureEngine
from backend.vision.models import ScreenRegion
from backend.vision.service import VisionService


class TestVisionPrivacy(unittest.TestCase):
    def test_blackout_mode_blocks_capture_and_ocr(self):
        mock_capture = MagicMock(spec=ScreenCaptureEngine)
        service = VisionService(capture_engine=mock_capture, privacy_mode="BLACKOUT")

        obs = service.observe_screen()
        self.assertEqual(obs.status, "blackout")
        self.assertEqual(obs.privacy_mode, "BLACKOUT")
        self.assertIn("prohibited", obs.error)

        # Verify capture engine was NEVER called
        mock_capture.capture_fullscreen.assert_not_called()
        mock_capture.capture_active_window.assert_not_called()
        mock_capture.get_active_window.assert_not_called()

    def test_switch_privacy_mode(self):
        mock_capture = MagicMock(spec=ScreenCaptureEngine)
        service = VisionService(capture_engine=mock_capture, privacy_mode="NORMAL")
        self.assertEqual(service.privacy_mode, "NORMAL")

        service.set_privacy_mode("BLACKOUT")
        self.assertEqual(service.privacy_mode, "BLACKOUT")

        obs = service.observe_screen()
        self.assertEqual(obs.status, "blackout")

        # Switch back to NORMAL
        service.set_privacy_mode("NORMAL")
        self.assertEqual(service.privacy_mode, "NORMAL")

    def test_zero_disk_persistence(self):
        # Verify that capturing screenshots does NOT write any files to the current directory or temp
        test_img = Image.new("RGB", (200, 200), color="red")
        engine = ScreenCaptureEngine()

        with patch.object(engine, "_grab_image", return_value=test_img):
            shot = engine.capture_fullscreen()
            self.assertIsNotNone(shot)
            self.assertTrue(shot.is_temporary)
            self.assertIsInstance(shot.image_bytes, bytes)
            # shot.path is None by default; no filesystem artifact created
            self.assertIsNone(getattr(shot, "path", None))


if __name__ == "__main__":
    unittest.main()
