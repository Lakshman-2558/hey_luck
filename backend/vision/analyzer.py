"""Screen and UI element analyzer with multimodal AI and deterministic heuristic fallback.

Detects interactive controls, text blocks, and generates a structured VisionAnalysis
without vendor-specific locks.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field

from backend.ai import ModelProfileName, build_routing_kwargs
from backend.ai.base import AIProvider
from backend.core.logging import get_logger
from backend.vision.models import (
    OCRResult,
    ScreenRegion,
    Screenshot,
    UIElement,
    VisionAnalysis,
    WindowMetadata,
)

logger = get_logger(__name__)


class StructuredAIElement(BaseModel):
    element_type: str = Field(default="unknown")
    label: str | None = None
    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0
    confidence: float = 1.0


class StructuredAIAnalysis(BaseModel):
    description: str = ""
    elements: list[StructuredAIElement] = Field(default_factory=list)


class VisionAnalyzer:
    """Analyzes captured screenshots to detect UI elements and understand visual scene."""

    def __init__(self, provider: AIProvider | None = None) -> None:
        self._provider = provider

    def analyze(
        self,
        screenshot: Screenshot | None,
        *,
        active_window: WindowMetadata | None = None,
        ocr_result: OCRResult | None = None,
    ) -> VisionAnalysis:
        """Analyzes screenshot using AIProvider if available, otherwise falls back to heuristics."""
        if screenshot is None or not screenshot.has_content():
            return self._build_empty_or_window_only(active_window)

        # 1. Attempt Multimodal AIProvider Vision Analysis
        if self._provider is not None and self._provider.is_available():
            try:
                ai_analysis = self._analyze_with_ai(screenshot, active_window, ocr_result)
                if ai_analysis is not None:
                    return ai_analysis
            except Exception as exc:
                logger.debug("AI vision analysis failed, falling back to heuristics: %s", exc)

        # 2. Deterministic / Heuristic Fallback
        return self._analyze_heuristic(screenshot, active_window, ocr_result)

    def _analyze_with_ai(
        self,
        screenshot: Screenshot,
        active_window: WindowMetadata | None,
        ocr_result: OCRResult | None,
    ) -> VisionAnalysis | None:
        """Delegates image understanding to AIProvider.analyze_image if supported."""
        if not hasattr(self._provider, "analyze_image"):
            return None

        prompt = (
            "Analyze this desktop screenshot. Identify the active application, visual state, "
            "and all key interactive UI elements (buttons, inputs, menus, icons). "
            "Respond in JSON conforming to:\n"
            "{\"description\": \"...\", \"elements\": [{\"element_type\": \"button|text_field|menu\", \"label\": \"...\", \"x\": 0, \"y\": 0, \"width\": 0, \"height\": 0}]}"
        )

        try:
            raw_res = self._provider.analyze_image(
                screenshot.image_bytes,
                prompt,
                **build_routing_kwargs(
                    self._provider,
                    profile=ModelProfileName.VISION,
                    task_category="screen_analysis",
                ),
            )
            if not raw_res:
                return None

            # Parse response
            cleaned_json = raw_res.strip()
            if cleaned_json.startswith("```json"):
                cleaned_json = cleaned_json[7:]
            if cleaned_json.endswith("```"):
                cleaned_json = cleaned_json[:-3]
            parsed = json.loads(cleaned_json.strip())

            elements: list[UIElement] = []
            for item in parsed.get("elements", []):
                bbox = None
                if item.get("width", 0) > 0 and item.get("height", 0) > 0:
                    bbox = ScreenRegion(
                        x=item.get("x", 0),
                        y=item.get("y", 0),
                        width=item.get("width", 0),
                        height=item.get("height", 0),
                    )
                elements.append(
                    UIElement(
                        element_type=item.get("element_type", "unknown"),
                        label=item.get("label"),
                        bounding_box=bbox,
                        confidence=float(item.get("confidence", 0.9)),
                    )
                )

            return VisionAnalysis(
                description=parsed.get("description", "Screen analyzed via AI vision."),
                detected_elements=elements,
                confidence=0.9,
            )
        except Exception as exc:
            logger.debug("analyze_image error: %s", exc)
            return None

    def _analyze_heuristic(
        self,
        screenshot: Screenshot,
        active_window: WindowMetadata | None,
        ocr_result: OCRResult | None,
    ) -> VisionAnalysis:
        """Deterministic heuristic detection based on OCR words and window bounds."""
        elements: list[UIElement] = []
        desc_parts: list[str] = []

        if active_window and active_window.title:
            desc_parts.append(f"Active window: '{active_window.title}'")
            if active_window.bounds:
                elements.append(
                    UIElement(
                        element_type="window",
                        label=active_window.title,
                        bounding_box=active_window.bounds,
                        confidence=1.0,
                    )
                )

        desc_parts.append(f"Resolution: {screenshot.width}x{screenshot.height}")

        # Derive potential UI elements from OCR words
        if ocr_result and ocr_result.words:
            desc_parts.append(f"Extracted {len(ocr_result.words)} visible text tokens.")
            # Heuristic: Short capitalized or button-like words (e.g. Save, OK, Cancel, Submit, Search)
            action_keywords = {"save", "ok", "cancel", "submit", "search", "close", "open", "file", "edit", "view", "run"}
            for w in ocr_result.words[:30]:
                word_text = w.get("text", "")
                if word_text.lower() in action_keywords or (len(word_text) < 15 and word_text.istitle()):
                    bbox = ScreenRegion(
                        x=w.get("x", 0),
                        y=w.get("y", 0),
                        width=max(1, w.get("width", 10)),
                        height=max(1, w.get("height", 10)),
                    )
                    elem_type = "button" if word_text.lower() in action_keywords else "text_label"
                    elements.append(
                        UIElement(
                            element_type=elem_type,
                            label=word_text,
                            bounding_box=bbox,
                            confidence=w.get("confidence", 0.75),
                        )
                    )
        elif ocr_result and not ocr_result.is_available:
            desc_parts.append("OCR text extraction was unavailable.")

        description = " | ".join(desc_parts)

        return VisionAnalysis(
            description=description,
            detected_elements=elements,
            confidence=0.7,
        )

    def _build_empty_or_window_only(self, active_window: WindowMetadata | None) -> VisionAnalysis:
        if active_window and active_window.title:
            return VisionAnalysis(
                description=f"Active window: '{active_window.title}' (pixel capture unavailable)",
                detected_elements=[],
                confidence=0.5,
            )
        return VisionAnalysis(
            description="No screen capture or active window available.",
            detected_elements=[],
            confidence=0.0,
        )

    def analyze_camera_frame(
        self,
        frame: Any,
        prompt: str | None = None,
    ) -> VisionAnalysis:
        """Analyzes a temporary in-memory camera frame using AIProvider if available, else heuristics."""
        # 1. Verification of frame payload
        if frame is None:
            logger.warning("[VISION-DIAGNOSTIC] Frame is None.")
            return VisionAnalysis(
                description="No camera frame provided for visual analysis.",
                detected_elements=[],
                confidence=0.0,
            )

        width = getattr(frame, "width", 0)
        height = getattr(frame, "height", 0)
        raw_bytes = getattr(frame, "image_bytes", None)

        if width <= 0 or height <= 0 or not raw_bytes or len(raw_bytes) == 0:
            logger.warning(
                "[VISION-DIAGNOSTIC] Malformed frame: width=%d, height=%d, bytes=%d",
                width,
                height,
                len(raw_bytes) if raw_bytes else 0,
            )
            return VisionAnalysis(
                description="Invalid camera frame dimensions or empty payload.",
                detected_elements=[],
                confidence=0.0,
            )

        # Validate image encoding, color mode, and determine MIME type using in-memory PIL inspection
        import io
        from PIL import Image

        try:
            with Image.open(io.BytesIO(raw_bytes)) as pil_img:
                img_fmt = pil_img.format or getattr(frame, "format", "JPEG")
                img_mode = pil_img.mode
                img_w, img_h = pil_img.size

                if img_w <= 0 or img_h <= 0:
                    raise ValueError(f"Decoded dimensions invalid: {img_w}x{img_h}")
                if img_mode not in ("RGB", "RGBA", "L", "CMYK"):
                    raise ValueError(f"Unexpected image color mode: {img_mode}")

                mime_type = "image/jpeg" if img_fmt.upper() in ("JPEG", "JPG") else f"image/{img_fmt.lower()}"
        except Exception as exc:
            logger.warning("[VISION-DIAGNOSTIC] Image validation failed: %s", exc)
            return VisionAnalysis(
                description=f"Malformed or corrupt camera frame encoding: {exc}",
                detected_elements=[],
                confidence=0.0,
            )

        provider_name = getattr(self._provider, "provider_name", "none")
        model_name = getattr(self._provider, "model_name", "none")

        # Safe diagnostic log containing only metadata — NEVER log the image itself
        logger.info(
            "[VISION-DIAGNOSTIC] Validated frame: width=%d, height=%d, format=%s, color_mode=%s, bytes=%d, provider=%s, model=%s",
            img_w,
            img_h,
            img_fmt,
            img_mode,
            len(raw_bytes),
            provider_name,
            model_name,
        )

        # 2. Check provider availability & invoke AIProvider.analyze_image
        if self._provider is not None and self._provider.is_available() and hasattr(self._provider, "analyze_image"):
            default_prompt = (
                "Describe the visible objects, text, colors, and scene. "
                "If something is unclear, explicitly say what cannot be determined."
            )
            user_prompt = (prompt or "").strip() or default_prompt

            try:
                raw_res = self._provider.analyze_image(
                    raw_bytes,
                    user_prompt,
                    mime_type=mime_type,
                    **build_routing_kwargs(
                        self._provider,
                        profile=ModelProfileName.VISION,
                        task_category="image_analysis",
                    ),
                )
                if raw_res and raw_res.strip():
                    cleaned = raw_res.strip()
                    desc = cleaned
                    elements: list[UIElement] = []

                    # Attempt JSON parsing if the model formatted as structured JSON
                    json_str = cleaned
                    if json_str.startswith("```json"):
                        json_str = json_str[7:]
                    if json_str.startswith("```"):
                        json_str = json_str[3:]
                    if json_str.endswith("```"):
                        json_str = json_str[:-3]
                    json_str = json_str.strip()

                    try:
                        parsed = json.loads(json_str)
                        if isinstance(parsed, dict):
                            desc = parsed.get("description") or cleaned
                            for item in parsed.get("elements", []):
                                bbox = None
                                if item.get("width", 0) > 0 and item.get("height", 0) > 0:
                                    bbox = ScreenRegion(
                                        x=item.get("x", 0),
                                        y=item.get("y", 0),
                                        width=item.get("width", 0),
                                        height=item.get("height", 0),
                                    )
                                elements.append(
                                    UIElement(
                                        element_type=item.get("element_type", "object"),
                                        label=item.get("label"),
                                        bounding_box=bbox,
                                        confidence=float(item.get("confidence", 0.9)),
                                    )
                                )
                    except Exception:
                        # Natural language description from multimodal model
                        desc = cleaned

                    logger.info(
                        "[VISION-DIAGNOSTIC] Analysis complete: provider=%s, model=%s, success=True, desc_chars=%d",
                        provider_name,
                        model_name,
                        len(desc),
                    )
                    return VisionAnalysis(
                        description=desc,
                        detected_elements=elements,
                        confidence=0.9,
                    )
            except Exception as exc:
                logger.warning(
                    "[VISION-DIAGNOSTIC] AI camera frame analysis failed: provider=%s, model=%s, error=%s",
                    provider_name,
                    model_name,
                    exc,
                )

        # 3. Deterministic Heuristic Fallback
        return VisionAnalysis(
            description=f"Camera frame ({img_w}x{img_h}, {img_fmt}) captured. In-memory temporary visual perception.",
            detected_elements=[],
            confidence=0.6,
        )

