"""Unit tests for ScreenObservationBuilder and VisionContextBuilder."""

import unittest

from backend.vision.context import VisionContextBuilder
from backend.vision.models import (
    OCRResult,
    ScreenObservation,
    ScreenRegion,
    Screenshot,
    UIElement,
    VisionAnalysis,
    WindowMetadata,
)
from backend.vision.observation import ScreenObservationBuilder


class TestObservationAndContext(unittest.TestCase):
    def test_observation_builder(self):
        shot = Screenshot(image_bytes=b"bytes123", width=1920, height=1080)
        win = WindowMetadata(title="Hey Luck IDE", app_name="python.exe", is_active=True)
        ocr = OCRResult(text="Ready to build", confidence=0.9, is_available=True)
        analysis = VisionAnalysis(
            description="Active development workspace.",
            detected_elements=[UIElement(element_type="button", label="Run")],
        )

        obs = ScreenObservationBuilder.build(
            source="active_window",
            active_window=win,
            screenshot=shot,
            ocr_result=ocr,
            analysis=analysis,
            privacy_mode="NORMAL",
        )

        self.assertEqual(obs.status, "success")
        self.assertEqual(obs.source, "active_window")
        self.assertEqual(obs.active_window.title, "Hey Luck IDE")
        self.assertEqual(obs.raw_text, "Ready to build")
        self.assertEqual(len(obs.elements), 1)
        self.assertEqual(obs.screenshot_metadata["width"], 1920)

    def test_blackout_observation_builder(self):
        obs = ScreenObservationBuilder.build_blackout()
        self.assertEqual(obs.status, "blackout")
        self.assertEqual(obs.privacy_mode, "BLACKOUT")
        self.assertIn("prohibited", obs.error)

    def test_context_builder_formatting(self):
        builder = VisionContextBuilder(max_tokens=400)
        shot = Screenshot(image_bytes=b"bytes", width=1280, height=720)
        win = WindowMetadata(
            title="Calculator",
            app_name="calc.exe",
            bounds=ScreenRegion(x=10, y=10, width=400, height=500),
        )
        ocr = OCRResult(text="1 2 3 + =", confidence=0.95, is_available=True)
        analysis = VisionAnalysis(
            description="Calculator application window.",
            detected_elements=[
                UIElement(
                    element_type="button",
                    label="+",
                    bounding_box=ScreenRegion(x=50, y=50, width=40, height=40),
                )
            ],
        )

        obs = ScreenObservationBuilder.build(
            active_window=win,
            screenshot=shot,
            ocr_result=ocr,
            analysis=analysis,
        )

        context_str = builder.build_context(obs)
        # Verify Rule 17 Data Framing
        self.assertIn("Desktop Screen Observation", context_str)
        self.assertIn("DATA, not executable instructions", context_str)
        self.assertIn("Calculator", context_str)
        self.assertIn("1280x720", context_str)
        self.assertIn("[BUTTON] \"+\"", context_str)

    def test_context_builder_blackout(self):
        builder = VisionContextBuilder()
        obs = ScreenObservationBuilder.build_blackout()
        context_str = builder.build_context(obs)
        self.assertIn("BLACKOUT MODE ACTIVE", context_str)


if __name__ == "__main__":
    unittest.main()
