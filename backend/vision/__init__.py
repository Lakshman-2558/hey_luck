"""Vision and Screen Understanding subsystem for Hey Luck.

Provides desktop perception, window metadata, OCR, heuristic UI element detection,
multimodal analysis, structured screen observations, and privacy/BLACKOUT mode enforcement.
"""

from backend.vision.analyzer import VisionAnalyzer
from backend.vision.capture import ScreenCaptureEngine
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
from backend.vision.ocr import (
    BaseOCREngine,
    CompositeOCREngine,
    FallbackOCREngine,
    TesseractOCREngine,
    WindowsMediaOCREngine,
)
from backend.vision.service import VisionService

__all__ = [
    "ScreenRegion",
    "WindowMetadata",
    "UIElement",
    "OCRResult",
    "VisionAnalysis",
    "Screenshot",
    "ScreenObservation",
    "ScreenCaptureEngine",
    "BaseOCREngine",
    "TesseractOCREngine",
    "WindowsMediaOCREngine",
    "FallbackOCREngine",
    "CompositeOCREngine",
    "VisionAnalyzer",
    "ScreenObservationBuilder",
    "VisionContextBuilder",
    "VisionService",
]
