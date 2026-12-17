"""Optical Character Recognition (OCR) pipeline with composite cascading and fallback.

Extracts text and word bounding coordinates from screenshots when engines are available,
with graceful degradation when OCR tools are missing or fail.
"""

from __future__ import annotations

import io
from abc import ABC, abstractmethod
from typing import Any

from backend.ai import ModelProfileName, build_routing_kwargs
from backend.core.logging import get_logger
from backend.vision.models import OCRResult

logger = get_logger(__name__)


class BaseOCREngine(ABC):
    """Abstract interface for screen OCR engines."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Name of the OCR backend."""
        ...

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if dependencies and binaries are operational."""
        ...

    @abstractmethod
    def extract_text(self, image: Any) -> OCRResult:
        """Extract text and word metadata from PIL Image or byte stream."""
        ...


class TesseractOCREngine(BaseOCREngine):
    """OCR engine using Google Tesseract via pytesseract."""

    @property
    def name(self) -> str:
        return "tesseract"

    def is_available(self) -> bool:
        try:
            import pytesseract
            # Test getting version without crashing
            pytesseract.get_tesseract_version()
            return True
        except Exception:
            return False

    def extract_text(self, image: Any) -> OCRResult:
        try:
            import pytesseract
            from PIL import Image

            if isinstance(image, bytes):
                image = Image.open(io.BytesIO(image))

            data = pytesseract.image_to_data(image, output_type=pytesseract.Output.DICT)
            text_lines: list[str] = []
            words: list[dict[str, Any]] = []

            for i in range(len(data.get("text", []))):
                w_text = data["text"][i].strip()
                conf = float(data["conf"][i])
                if w_text and conf > 0:
                    text_lines.append(w_text)
                    words.append({
                        "text": w_text,
                        "confidence": conf / 100.0,
                        "x": data["left"][i],
                        "y": data["top"][i],
                        "width": data["width"][i],
                        "height": data["height"][i],
                    })

            full_text = " ".join(text_lines)
            avg_conf = sum(w["confidence"] for w in words) / len(words) if words else 0.0

            return OCRResult(
                text=full_text,
                confidence=avg_conf,
                words=words,
                is_available=True,
                engine_used=self.name,
            )
        except Exception as exc:
            logger.debug("Tesseract extraction error: %s", exc)
            return OCRResult(
                text="",
                confidence=0.0,
                is_available=False,
                engine_used=self.name,
            )


class WindowsMediaOCREngine(BaseOCREngine):
    """OCR engine using Windows 10/11 built-in Windows.Media.Ocr if winocr is installed."""

    @property
    def name(self) -> str:
        return "windows_media_ocr"

    def is_available(self) -> bool:
        try:
            import winocr
            return True
        except Exception:
            return False

    def extract_text(self, image: Any) -> OCRResult:
        try:
            import winocr
            from PIL import Image

            if isinstance(image, bytes):
                image = Image.open(io.BytesIO(image))

            result = winocr.recognize_pil(image)
            text = result.get("text", "")
            words = result.get("lines", [])
            return OCRResult(
                text=text,
                confidence=0.9,
                words=words,
                is_available=True,
                engine_used=self.name,
            )
        except Exception as exc:
            logger.debug("WindowsMediaOCR extraction error: %s", exc)
            return OCRResult(
                text="",
                confidence=0.0,
                is_available=False,
                engine_used=self.name,
            )


class AIProviderOCREngine(BaseOCREngine):
    """OCR engine utilizing provider-agnostic AIProvider for verbatim visual text extraction."""

    def __init__(self, provider: Any | None = None) -> None:
        if provider is None:
            try:
                from backend.ai import get_ai_manager
                provider = get_ai_manager()
            except Exception:
                provider = None
        self._provider = provider

    @property
    def name(self) -> str:
        return "ai_provider"

    def is_available(self) -> bool:
        return bool(
            self._provider is not None
            and hasattr(self._provider, "is_available")
            and self._provider.is_available()
            and hasattr(self._provider, "analyze_image")
        )

    def extract_text(self, image: Any) -> OCRResult:
        if not self.is_available():
            return OCRResult(text="", confidence=0.0, is_available=False, engine_used=self.name)

        try:
            from PIL import Image

            if isinstance(image, bytes):
                image_bytes = image
            elif hasattr(image, "save"):
                buf = io.BytesIO()
                image.save(buf, format="JPEG")
                image_bytes = buf.getvalue()
            else:
                return OCRResult(text="", confidence=0.0, is_available=False, engine_used=self.name)

            prompt = (
                "Extract ALL visible text, characters, digits, numbers, and symbols from this image verbatim.\n"
                "Preserve exact formatting, line breaks, matrix layout, brackets, and punctuation.\n"
                "CRITICAL: Output ONLY the raw extracted text. Do NOT include explanations, conversational filler, markdown code fences, or quotes.\n"
                "If no text is visible or readable, output NOTHING."
            )

            raw_text = (
                self._provider.analyze_image(
                    image_bytes,
                    prompt,
                    mime_type="image/jpeg",
                    **build_routing_kwargs(
                        self._provider,
                        profile=ModelProfileName.VISION,
                        task_category="ocr",
                    ),
                )
                or ""
            )
            cleaned = raw_text.strip()
            if cleaned.startswith("```"):
                lines = cleaned.splitlines()
                if lines and lines[0].startswith("```"):
                    lines = lines[1:]
                if lines and lines[-1].startswith("```"):
                    lines = lines[:-1]
                cleaned = "\n".join(lines).strip()

            lower_clean = cleaned.lower()
            if any(p in lower_clean for p in ["cannot read", "no text visible", "unable to read", "i can't read", "no readable text"]):
                return OCRResult(text="", confidence=0.0, is_available=False, engine_used=self.name)

            if cleaned:
                words = []
                for line in cleaned.splitlines():
                    for w in line.split():
                        words.append({"text": w, "confidence": 0.95})
                return OCRResult(
                    text=cleaned,
                    confidence=0.95,
                    words=words,
                    is_available=True,
                    engine_used=self.name,
                )

            return OCRResult(text="", confidence=0.0, is_available=False, engine_used=self.name)
        except Exception as exc:
            logger.debug("AIProviderOCREngine extraction error: %s", exc)
            return OCRResult(text="", confidence=0.0, is_available=False, engine_used=self.name)


class FallbackOCREngine(BaseOCREngine):
    """Graceful no-op fallback when no external OCR tools are available."""

    @property
    def name(self) -> str:
        return "none"

    def is_available(self) -> bool:
        return True

    def extract_text(self, image: Any) -> OCRResult:
        return OCRResult(
            text="",
            confidence=0.0,
            words=[],
            is_available=False,
            engine_used=self.name,
        )


class CompositeOCREngine(BaseOCREngine):
    """Chains multiple OCR engines and falls back to FallbackOCREngine seamlessly."""

    def __init__(self, engines: list[BaseOCREngine] | None = None) -> None:
        self.engines = engines or [
            TesseractOCREngine(),
            WindowsMediaOCREngine(),
            AIProviderOCREngine(),
            FallbackOCREngine(),
        ]

    @property
    def name(self) -> str:
        return "composite"

    def is_available(self) -> bool:
        return any(e.is_available() for e in self.engines)

    def extract_text(self, image: Any) -> OCRResult:
        for engine in self.engines:
            if engine.is_available():
                try:
                    res = engine.extract_text(image)
                    if res.is_available and res.text.strip():
                        return res
                except Exception as exc:
                    logger.debug("Engine %s failed, cascading: %s", engine.name, exc)

        return FallbackOCREngine().extract_text(image)
