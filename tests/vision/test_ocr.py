"""Unit tests for OCR engines and fallback cascade."""

import unittest
from unittest.mock import MagicMock
from PIL import Image

from backend.vision.ocr import (
    BaseOCREngine,
    CompositeOCREngine,
    FallbackOCREngine,
    TesseractOCREngine,
    WindowsMediaOCREngine,
)
from backend.vision.models import OCRResult


class TestOCREngines(unittest.TestCase):
    def test_fallback_engine(self):
        engine = FallbackOCREngine()
        self.assertTrue(engine.is_available())
        img = Image.new("RGB", (100, 100), color="white")
        res = engine.extract_text(img)
        self.assertEqual(res.text, "")
        self.assertFalse(res.is_available)
        self.assertEqual(res.engine_used, "none")

    def test_composite_engine_fallback(self):
        # When neither Tesseract nor WinOCR is installed, composite cascades to FallbackOCREngine
        composite = CompositeOCREngine()
        img = Image.new("RGB", (100, 100), color="white")
        res = composite.extract_text(img)
        # Should return a safe OCRResult without throwing
        self.assertIsInstance(res, OCRResult)

    def test_composite_engine_with_mock(self):
        mock_engine = MagicMock(spec=BaseOCREngine)
        mock_engine.name = "mock_ocr"
        mock_engine.is_available.return_value = True
        mock_engine.extract_text.return_value = OCRResult(
            text="Mock Extracted Text",
            confidence=0.95,
            is_available=True,
            engine_used="mock_ocr",
        )

        composite = CompositeOCREngine(engines=[mock_engine, FallbackOCREngine()])
        img = Image.new("RGB", (100, 100), color="white")
        res = composite.extract_text(img)
        self.assertEqual(res.text, "Mock Extracted Text")
        self.assertTrue(res.is_available)
        self.assertEqual(res.engine_used, "mock_ocr")


if __name__ == "__main__":
    unittest.main()
