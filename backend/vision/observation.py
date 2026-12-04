"""Screen observation builder synthesizing window metadata, pixels, OCR, and analysis.

Produces standardized ScreenObservation envelopes for Agent planning and reasoning.
"""

from __future__ import annotations

from typing import Any

from backend.vision.models import (
    OCRResult,
    ScreenObservation,
    Screenshot,
    UIElement,
    VisionAnalysis,
    WindowMetadata,
    _utcnow_iso,
)


class ScreenObservationBuilder:
    """Assembles structured ScreenObservation objects from component analysis results."""

    @staticmethod
    def build(
        *,
        source: str = "fullscreen",
        active_window: WindowMetadata | None = None,
        screenshot: Screenshot | None = None,
        ocr_result: OCRResult | None = None,
        analysis: VisionAnalysis | None = None,
        privacy_mode: str = "NORMAL",
        error: str | None = None,
    ) -> ScreenObservation:
        """Assembles a full ScreenObservation record."""
        screenshot_meta: dict[str, Any] = {}
        if screenshot and screenshot.has_content():
            screenshot_meta = {
                "width": screenshot.width,
                "height": screenshot.height,
                "format": screenshot.format,
                "size_bytes": len(screenshot.image_bytes) if screenshot.image_bytes else 0,
                "is_temporary": screenshot.is_temporary,
            }

        elements: list[UIElement] = []
        if analysis and analysis.detected_elements:
            elements.extend(analysis.detected_elements)

        raw_text = ocr_result.text if ocr_result else ""

        # Determine status
        if privacy_mode == "BLACKOUT":
            status = "blackout"
        elif error is not None:
            status = "failed"
        elif screenshot is None or not screenshot.has_content():
            status = "degraded"
        elif ocr_result and not ocr_result.is_available:
            status = "degraded"
        else:
            status = "success"

        return ScreenObservation(
            timestamp=_utcnow_iso(),
            source=source,
            active_window=active_window,
            screenshot_metadata=screenshot_meta,
            ocr_result=ocr_result,
            analysis=analysis,
            elements=elements,
            raw_text=raw_text,
            privacy_mode=privacy_mode,
            status=status,
            error=error,
        )

    @staticmethod
    def build_blackout() -> ScreenObservation:
        """Constructs a blackout observation indicating capture was prevented by privacy policy."""
        return ScreenObservation(
            source="none",
            privacy_mode="BLACKOUT",
            status="blackout",
            error="Screen capture and vision analysis are prohibited in BLACKOUT mode.",
        )
