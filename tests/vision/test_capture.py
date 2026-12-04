"""Unit tests for ScreenCaptureEngine (scaling, region capture, redaction, and fallback)."""

import io
import unittest
from unittest.mock import MagicMock, patch
from PIL import Image

from backend.vision.capture import ScreenCaptureEngine
from backend.vision.models import ScreenRegion, WindowMetadata


class TestScreenCapture(unittest.TestCase):
    def setUp(self):
        self.engine = ScreenCaptureEngine(max_width=800, max_height=600, output_format="PNG")

    def test_capture_scaling(self):
        # Create a large test image (1600x1200)
        large_img = Image.new("RGB", (1600, 1200), color="blue")
        with patch.object(self.engine, "_grab_image", return_value=large_img):
            shot = self.engine.capture_fullscreen()
            self.assertIsNotNone(shot)
            self.assertTrue(shot.has_content())
            # Scaled down to max 800x600
            self.assertLessEqual(shot.width, 800)
            self.assertLessEqual(shot.height, 600)
            self.assertTrue(shot.is_temporary)

    def test_capture_region_and_redaction(self):
        test_img = Image.new("RGB", (400, 400), color="white")
        redact = ScreenRegion(x=10, y=10, width=50, height=50)

        with patch.object(self.engine, "_grab_image", return_value=test_img):
            shot = self.engine.capture_region(
                ScreenRegion(x=0, y=0, width=400, height=400),
                redact_regions=[redact],
            )
            self.assertIsNotNone(shot)
            # Verify the resulting image is valid PNG bytes
            parsed = Image.open(io.BytesIO(shot.image_bytes))
            self.assertEqual(parsed.size, (400, 400))
            # Pixel in redacted area should now be black (0, 0, 0)
            pixel = parsed.getpixel((20, 20))
            self.assertEqual(pixel[:3], (0, 0, 0))

    def test_active_window_fallback(self):
        fake_window = WindowMetadata(
            title="Notepad",
            is_active=True,
            bounds=ScreenRegion(x=100, y=100, width=500, height=400),
        )
        test_img = Image.new("RGB", (500, 400), color="gray")

        with patch.object(self.engine, "get_active_window", return_value=fake_window):
            with patch.object(self.engine, "_grab_image", return_value=test_img):
                shot, win_meta = self.engine.capture_active_window()
                self.assertIsNotNone(shot)
                self.assertEqual(win_meta.title, "Notepad")
                self.assertEqual(shot.width, 500)

    def test_capture_failure_graceful_handling(self):
        # When OS screen grab fails (e.g. headless/non-interactive session), should return None safely
        with patch.object(self.engine, "_grab_image", return_value=None):
            shot = self.engine.capture_fullscreen()
            self.assertIsNone(shot)


if __name__ == "__main__":
    unittest.main()
