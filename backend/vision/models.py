"""Data models for Hey Luck Vision / Screen Understanding subsystem.

Provides structured schemas for screen regions, window metadata, UI elements,
OCR results, vision analysis, in-memory screenshots, and canonical screen observations.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ScreenRegion(BaseModel):
    """Bounding box coordinates for a rectangular screen area."""

    x: int = Field(..., ge=0, description="Left X coordinate")
    y: int = Field(..., ge=0, description="Top Y coordinate")
    width: int = Field(..., ge=1, description="Width in pixels")
    height: int = Field(..., ge=1, description="Height in pixels")

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    def to_tuple(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.width, self.height)


class WindowMetadata(BaseModel):
    """Observable properties of an active or target OS desktop window."""

    title: str = Field(default="", description="Window title bar text")
    app_name: str | None = Field(default=None, description="Executable name or bundle (e.g. code.exe)")
    is_active: bool = Field(default=False, description="Whether this window currently has foreground focus")
    bounds: ScreenRegion | None = Field(default=None, description="Window boundary coordinates on desktop")
    pid: int | None = Field(default=None, description="Process ID owning the window")


class UIElement(BaseModel):
    """A detected interactive or structural UI element on screen."""

    id: str = Field(default_factory=lambda: f"elem_{uuid.uuid4().hex[:8]}")
    element_type: str = Field(default="unknown", description="button, text_field, menu, window, icon, link, unknown")
    label: str | None = Field(default=None, description="Text label or accessible name of element")
    bounding_box: ScreenRegion | None = Field(default=None, description="Screen coordinates")
    confidence: float = Field(default=1.0, ge=0.0, le=1.0, description="Detection confidence score")
    attributes: dict[str, Any] = Field(default_factory=dict, description="Arbitrary attributes like enabled, checked")


class OCRResult(BaseModel):
    """Result of optical character recognition extracted from a screen capture."""

    text: str = Field(default="", description="Extracted plain text")
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    words: list[dict[str, Any]] = Field(default_factory=list, description="Word bounding boxes and text")
    is_available: bool = Field(default=True, description="False if OCR engine was missing/failed")
    engine_used: str = Field(default="none", description="Name of OCR backend utilized")


class VisionAnalysis(BaseModel):
    """High-level multimodal or heuristic scene description."""

    description: str = Field(default="", description="Natural language description of screen content")
    detected_elements: list[UIElement] = Field(default_factory=list)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class Screenshot(BaseModel):
    """In-memory container for captured screen pixels. Never saved to disk by default."""

    image_bytes: bytes | None = Field(default=None, description="Raw encoded bytes (PNG/JPEG)")
    width: int = Field(default=0, ge=0)
    height: int = Field(default=0, ge=0)
    format: str = Field(default="PNG")
    is_temporary: bool = Field(default=True, description="Strictly temporary in-memory buffer")

    def has_content(self) -> bool:
        return self.image_bytes is not None and len(self.image_bytes) > 0


class ScreenObservation(BaseModel):
    """Standardized observation envelope representing the desktop state at a point in time."""

    id: str = Field(default_factory=lambda: f"obs_{uuid.uuid4().hex[:12]}")
    timestamp: str = Field(default_factory=_utcnow_iso)
    source: str = Field(default="fullscreen", description="fullscreen, active_window, or region")
    active_window: WindowMetadata | None = Field(default=None)
    screenshot_metadata: dict[str, Any] = Field(default_factory=dict)
    ocr_result: OCRResult | None = Field(default=None)
    analysis: VisionAnalysis | None = Field(default=None)
    elements: list[UIElement] = Field(default_factory=list)
    raw_text: str = Field(default="")
    privacy_mode: str = Field(default="NORMAL", description="NORMAL, PRIVATE, or BLACKOUT")
    status: str = Field(default="success", description="success, degraded, blackout, or failed")
    error: str | None = Field(default=None)
