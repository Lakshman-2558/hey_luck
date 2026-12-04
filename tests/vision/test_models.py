"""Unit tests for Vision data models."""

import unittest

from backend.vision.models import (
    OCRResult,
    ScreenObservation,
    ScreenRegion,
    Screenshot,
    UIElement,
    VisionAnalysis,
    WindowMetadata,
)


class TestVisionModels(unittest.TestCase):
    def test_screen_region(self):
        region = ScreenRegion(x=100, y=200, width=800, height=600)
        self.assertEqual(region.right, 900)
        self.assertEqual(region.bottom, 800)
        self.assertEqual(region.to_tuple(), (100, 200, 800, 600))

    def test_window_metadata(self):
        win = WindowMetadata(
            title="Google Chrome - Search",
            app_name="chrome.exe",
            is_active=True,
            bounds=ScreenRegion(x=0, y=0, width=1920, height=1080),
            pid=1234,
        )
        self.assertEqual(win.title, "Google Chrome - Search")
        self.assertTrue(win.is_active)
        self.assertEqual(win.pid, 1234)

    def test_ui_element(self):
        elem = UIElement(
            element_type="button",
            label="Save File",
            bounding_box=ScreenRegion(x=50, y=50, width=80, height=30),
            confidence=0.95,
        )
        self.assertTrue(elem.id.startswith("elem_"))
        self.assertEqual(elem.element_type, "button")
        self.assertEqual(elem.label, "Save File")

    def test_ocr_result(self):
        res = OCRResult(
            text="Hello World",
            confidence=0.88,
            words=[{"text": "Hello", "confidence": 0.9}, {"text": "World", "confidence": 0.86}],
            is_available=True,
            engine_used="tesseract",
        )
        self.assertEqual(res.text, "Hello World")
        self.assertTrue(res.is_available)
        self.assertEqual(len(res.words), 2)

    def test_screenshot_in_memory_only(self):
        fake_bytes = b"\x89PNG\r\n\x1a\nfake_image_bytes"
        shot = Screenshot(image_bytes=fake_bytes, width=1920, height=1080)
        self.assertTrue(shot.has_content())
        self.assertTrue(shot.is_temporary)
        self.assertEqual(shot.width, 1920)

    def test_screen_observation(self):
        obs = ScreenObservation(
            source="active_window",
            privacy_mode="NORMAL",
            status="success",
        )
        self.assertTrue(obs.id.startswith("obs_"))
        self.assertIsNotNone(obs.timestamp)
        self.assertEqual(obs.status, "success")


if __name__ == "__main__":
    unittest.main()
