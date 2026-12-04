"""Unified Vision Service coordinating desktop capture, OCR, analysis, and privacy policies."""

from __future__ import annotations

from typing import Any, Sequence

from backend.ai.base import AIProvider
from backend.core.logging import get_logger
from backend.vision.analyzer import VisionAnalyzer
from backend.vision.capture import ScreenCaptureEngine
from backend.vision.context import VisionContextBuilder
from backend.vision.models import (
    OCRResult,
    ScreenObservation,
    ScreenRegion,
    Screenshot,
    VisionAnalysis,
    WindowMetadata,
)
from backend.vision.observation import ScreenObservationBuilder
from backend.vision.ocr import BaseOCREngine, CompositeOCREngine

logger = get_logger(__name__)


class VisionService:
    """Unified service for desktop screen perception, window metadata, OCR, and visual context."""

    def __init__(
        self,
        *,
        provider: AIProvider | None = None,
        capture_engine: ScreenCaptureEngine | None = None,
        ocr_engine: BaseOCREngine | None = None,
        analyzer: VisionAnalyzer | None = None,
        context_builder: VisionContextBuilder | None = None,
        camera_service: Any | None = None,
        privacy_mode: str = "NORMAL",
    ) -> None:
        if provider is None:
            try:
                from backend.ai import get_ai_manager
                provider = get_ai_manager()
            except Exception:
                provider = None
        self._provider = provider
        self._capture_engine = capture_engine or ScreenCaptureEngine()
        self._ocr_engine = ocr_engine or CompositeOCREngine()
        self._analyzer = analyzer or VisionAnalyzer(provider=provider)
        self._context_builder = context_builder or VisionContextBuilder()
        self._camera_service = camera_service
        self._privacy_mode = privacy_mode.upper()
        if self._camera_service is not None:
            self._camera_service.set_privacy_mode(self._privacy_mode)

        # Subscribe to central privacy mode transitions
        try:
            from backend.security.manager import get_security_manager
            get_security_manager().subscribe_privacy_mode_change(self._on_security_privacy_mode_change)
            if get_security_manager().is_blackout:
                self._privacy_mode = "BLACKOUT"
        except Exception:
            pass

    def _on_security_privacy_mode_change(self, mode: Any) -> None:
        """Handle global privacy mode transition from SecurityManager."""
        mode_str = mode.value if hasattr(mode, "value") else str(mode)
        self.set_privacy_mode(mode_str)

    @property
    def privacy_mode(self) -> str:
        return self._privacy_mode

    @property
    def camera_service(self) -> Any | None:
        return self._camera_service

    def set_privacy_mode(self, mode: str) -> None:
        """Update active privacy state (NORMAL, PRIVATE, or BLACKOUT)."""
        clean_mode = mode.strip().upper()
        if clean_mode in ("NORMAL", "PRIVATE", "BLACKOUT"):
            self._privacy_mode = clean_mode
            logger.info("VisionService privacy mode updated to: %s", self._privacy_mode)
            if self._camera_service is not None:
                self._camera_service.set_privacy_mode(clean_mode)
        else:
            logger.warning("Unrecognized privacy mode '%s'; ignoring update.", mode)

    def observe_camera(self, prompt: str | None = None) -> Any:
        """Captures a temporary frame and performs visual analysis via the CameraService."""
        if self._camera_service is None:
            from backend.camera.models import CameraObservation
            return CameraObservation(
                status="error",
                error="CameraService is not configured in VisionService.",
                privacy_mode=self._privacy_mode,
            )
        if getattr(self._camera_service, "_vision_analyzer", None) is None and self._analyzer is not None:
            self._camera_service._vision_analyzer = self._analyzer
        return self._camera_service.observe_and_analyze(prompt=prompt)


    def get_active_window_metadata(self) -> WindowMetadata | None:
        """Inspect foreground window properties without taking a screenshot."""
        from backend.security.manager import get_security_manager
        if self._privacy_mode == "BLACKOUT" or get_security_manager().is_blackout:
            return None
        return self._capture_engine.get_active_window()

    def observe_active_window(
        self,
        *,
        run_ocr: bool = True,
        run_analysis: bool = True,
        redact_regions: Sequence[ScreenRegion] | None = None,
    ) -> ScreenObservation:
        """Observe the foreground window."""
        return self.observe_screen(
            capture_active_window=True,
            run_ocr=run_ocr,
            run_analysis=run_analysis,
            redact_regions=redact_regions,
        )

    def observe_screen(
        self,
        *,
        region: ScreenRegion | None = None,
        capture_active_window: bool = False,
        run_ocr: bool = True,
        run_analysis: bool = True,
        redact_regions: Sequence[ScreenRegion] | None = None,
    ) -> ScreenObservation:
        """Main observation entrypoint: captures screen pixels, extracts text, analyzes UI, and builds observation."""
        # 1. Rule 14: Central Privacy / Security (BLACKOUT completely stops vision)
        from backend.security.manager import get_security_manager
        if self._privacy_mode == "BLACKOUT" or get_security_manager().is_blackout:
            return ScreenObservationBuilder.build_blackout()

        # 2. Capture screenshot & window metadata
        source = "fullscreen"
        screenshot: Screenshot | None = None
        active_window: WindowMetadata | None = None
        error_msg: str | None = None

        try:
            if capture_active_window:
                source = "active_window"
                screenshot, active_window = self._capture_engine.capture_active_window(
                    redact_regions=redact_regions
                )
            elif region:
                source = "region"
                screenshot = self._capture_engine.capture_region(
                    region, redact_regions=redact_regions
                )
                active_window = self._capture_engine.get_active_window()
            else:
                source = "fullscreen"
                screenshot = self._capture_engine.capture_fullscreen(
                    redact_regions=redact_regions
                )
                active_window = self._capture_engine.get_active_window()
        except Exception as exc:
            logger.debug("Screenshot capture error: %s", exc)
            error_msg = f"Screen capture failed: {exc}"

        # 3. Optical Character Recognition
        ocr_result: OCRResult | None = None
        if run_ocr and screenshot and screenshot.has_content() and self._privacy_mode != "BLACKOUT":
            try:
                ocr_result = self._ocr_engine.extract_text(screenshot.image_bytes)
            except Exception as exc:
                logger.debug("OCR extraction error: %s", exc)
                ocr_result = OCRResult(is_available=False, engine_used="error")

        # 4. Vision & UI Analysis
        analysis: VisionAnalysis | None = None
        if run_analysis and self._privacy_mode != "BLACKOUT":
            try:
                analysis = self._analyzer.analyze(
                    screenshot,
                    active_window=active_window,
                    ocr_result=ocr_result,
                )
            except Exception as exc:
                logger.debug("Vision analysis error: %s", exc)

        # 5. Assemble and return structured observation
        return ScreenObservationBuilder.build(
            source=source,
            active_window=active_window,
            screenshot=screenshot,
            ocr_result=ocr_result,
            analysis=analysis,
            privacy_mode=self._privacy_mode,
            error=error_msg,
        )

    def build_context(
        self,
        observation: ScreenObservation | None,
        *,
        custom_budget: int | None = None,
    ) -> str:
        """Format an observation into prompt-ready context string."""
        return self._context_builder.build_context(observation, custom_budget=custom_budget)
