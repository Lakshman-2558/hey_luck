"""Unit tests for VisionAnalyzer (AI vision and deterministic heuristic fallback)."""

import json
import unittest
from unittest.mock import MagicMock

from backend.ai.base import AIProvider
from backend.vision.analyzer import VisionAnalyzer
from backend.vision.models import (
    OCRResult,
    ScreenRegion,
    Screenshot,
    WindowMetadata,
)


class TestVisionAnalyzer(unittest.TestCase):
    def test_multimodal_ai_analysis_success(self):
        mock_provider = MagicMock(spec=AIProvider)
        mock_provider.is_available.return_value = True

        fake_ai_output = json.dumps({
            "description": "Desktop with Chrome browser open.",
            "elements": [
                {"element_type": "button", "label": "Search", "x": 100, "y": 50, "width": 60, "height": 30},
                {"element_type": "text_field", "label": "Address Bar", "x": 180, "y": 50, "width": 300, "height": 30},
            ],
        })
        mock_provider.analyze_image.return_value = fake_ai_output

        analyzer = VisionAnalyzer(provider=mock_provider)
        shot = Screenshot(image_bytes=b"fake_pixels", width=800, height=600)
        analysis = analyzer.analyze(shot)

        self.assertIn("Chrome browser", analysis.description)
        self.assertEqual(len(analysis.detected_elements), 2)
        btn = analysis.detected_elements[0]
        self.assertEqual(btn.element_type, "button")
        self.assertEqual(btn.label, "Search")
        self.assertEqual(btn.bounding_box.width, 60)

    def test_ai_failure_heuristic_fallback(self):
        mock_provider = MagicMock(spec=AIProvider)
        mock_provider.is_available.return_value = True
        mock_provider.analyze_image.side_effect = RuntimeError("Vision model quota exhausted")

        analyzer = VisionAnalyzer(provider=mock_provider)
        shot = Screenshot(image_bytes=b"fake_pixels", width=800, height=600)
        win = WindowMetadata(title="Code Editor", app_name="code.exe")
        ocr = OCRResult(
            text="File Edit Save",
            confidence=0.8,
            words=[
                {"text": "File", "x": 10, "y": 10, "width": 30, "height": 15, "confidence": 0.9},
                {"text": "Save", "x": 50, "y": 10, "width": 35, "height": 15, "confidence": 0.9},
            ],
            is_available=True,
            engine_used="mock",
        )

        # Should NOT raise RuntimeError; should fall back to heuristic detection
        analysis = analyzer.analyze(shot, active_window=win, ocr_result=ocr)

        self.assertIn("Code Editor", analysis.description)
        self.assertGreaterEqual(len(analysis.detected_elements), 1)
        # Should detect "Save" as a button heuristic
        labels = [e.label for e in analysis.detected_elements]
        self.assertIn("Save", labels)

    def test_empty_screenshot_handling(self):
        analyzer = VisionAnalyzer()
        win = WindowMetadata(title="Desktop")
        analysis = analyzer.analyze(None, active_window=win)
        self.assertIn("Desktop", analysis.description)


if __name__ == "__main__":
    unittest.main()
