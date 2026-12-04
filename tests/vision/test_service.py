"""Unit tests for VisionService end-to-end orchestration."""

import unittest
from unittest.mock import MagicMock, patch
from PIL import Image

from backend.vision.capture import ScreenCaptureEngine
from backend.vision.models import (
    OCRResult,
    ScreenObservation,
    ScreenRegion,
    Screenshot,
    WindowMetadata,
)
from backend.vision.ocr import BaseOCREngine
from backend.vision.service import VisionService


class TestVisionService(unittest.TestCase):
    def setUp(self):
        self.mock_capture = MagicMock(spec=ScreenCaptureEngine)
        self.mock_ocr = MagicMock(spec=BaseOCREngine)
        self.mock_ocr.is_available.return_value = True

        self.service = VisionService(
            capture_engine=self.mock_capture,
            ocr_engine=self.mock_ocr,
            privacy_mode="NORMAL",
        )

    def test_observe_fullscreen(self):
        fake_shot = Screenshot(image_bytes=b"fake_png", width=1920, height=1080)
        fake_window = WindowMetadata(title="Terminal", app_name="cmd.exe")
        self.mock_capture.capture_fullscreen.return_value = fake_shot
        self.mock_capture.get_active_window.return_value = fake_window
        self.mock_ocr.extract_text.return_value = OCRResult(
            text="dir C:\\", confidence=0.9, is_available=True, engine_used="mock"
        )

        obs = self.service.observe_screen()
        self.assertIsInstance(obs, ScreenObservation)
        self.assertEqual(obs.status, "success")
        self.assertEqual(obs.source, "fullscreen")
        self.assertEqual(obs.active_window.title, "Terminal")
        self.assertEqual(obs.raw_text, "dir C:\\")

    def test_observe_active_window(self):
        fake_shot = Screenshot(image_bytes=b"fake_png", width=800, height=600)
        fake_window = WindowMetadata(title="Browser", app_name="chrome.exe")
        self.mock_capture.capture_active_window.return_value = (fake_shot, fake_window)
        self.mock_ocr.extract_text.return_value = OCRResult(text="Google Search", is_available=True)

        obs = self.service.observe_active_window()
        self.assertEqual(obs.source, "active_window")
        self.assertEqual(obs.active_window.title, "Browser")

    def test_build_context_from_service(self):
        fake_shot = Screenshot(image_bytes=b"fake_png", width=800, height=600)
        self.mock_capture.capture_fullscreen.return_value = fake_shot
        self.mock_capture.get_active_window.return_value = WindowMetadata(title="App")
        self.mock_ocr.extract_text.return_value = OCRResult(text="Submit Form", is_available=True)

        obs = self.service.observe_screen()
        context_str = self.service.build_context(obs)
        self.assertIn("Desktop Screen Observation", context_str)
        self.assertIn("App", context_str)
        self.assertIn("Submit Form", context_str)


if __name__ == "__main__":
    unittest.main()
