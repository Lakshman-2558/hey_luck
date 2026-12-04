"""Data models for Hey Luck Camera subsystem.

Provides structured schemas for camera state, device specifications,
temporary in-memory frames, camera observations, and explicit permissions.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class CameraState(str, Enum):
    """Observable states of a camera device."""

    OFF = "OFF"
    STARTING = "STARTING"
    ACTIVE = "ACTIVE"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    ERROR = "ERROR"
    BLACKOUT = "BLACKOUT"


class CameraDeviceInfo(BaseModel):
    """Metadata and capabilities of a physical or mock camera device."""

    device_id: int | str = Field(..., description="Unique device identifier or device index")
    name: str = Field(default="Standard Camera", description="Friendly device name")
    is_default: bool = Field(default=False, description="Whether this is the default system camera")
    resolutions: list[str] = Field(default_factory=list, description="Supported resolutions (e.g. ['640x480', '1280x720'])")
    fps: float = Field(default=30.0, ge=1.0, description="Framerate capacity")


class CameraFrame(BaseModel):
    """Strictly temporary in-memory container for a single captured camera frame.

    Rule 12: Camera frames are NEVER saved to disk or permanently recorded by default.
    """

    frame_id: str = Field(default_factory=lambda: f"frame_{uuid.uuid4().hex[:8]}")
    timestamp: str = Field(default_factory=_utcnow_iso)
    width: int = Field(default=640, ge=0)
    height: int = Field(default=480, ge=0)
    format: str = Field(default="JPEG", description="Encoding format: JPEG or PNG")
    image_bytes: bytes | None = Field(default=None, description="Raw in-memory encoded image bytes")
    is_temporary: bool = Field(default=True, description="Strictly temporary in-memory buffer flag")

    def has_content(self) -> bool:
        """Returns True if the frame has non-empty image payload."""
        return self.image_bytes is not None and len(self.image_bytes) > 0

    @property
    def image(self) -> Any | None:
        """Lazily decode in-memory bytes into a PIL Image without writing to disk."""
        if self.image_bytes:
            import io
            from PIL import Image
            try:
                return Image.open(io.BytesIO(self.image_bytes))
            except Exception:
                return None
        return None


class CameraPermission(BaseModel):
    """Tracks explicit user permission grant for camera hardware access.

    Rule 12: Explicit permission required before activating camera.
    """

    is_granted: bool = Field(default=False, description="Whether permission is currently granted")
    granted_at: str | None = Field(default=None, description="ISO timestamp when permission was granted")
    revoked_at: str | None = Field(default=None, description="ISO timestamp when permission was revoked")
    granted_by: str = Field(default="user", description="Identity or source granting permission")


class CameraObservation(BaseModel):
    """Standardized observation envelope representing visual camera perception at a point in time."""

    observation_id: str = Field(default_factory=lambda: f"cam_obs_{uuid.uuid4().hex[:12]}")
    timestamp: str = Field(default_factory=_utcnow_iso)
    device_info: CameraDeviceInfo | None = Field(default=None)
    frame_metadata: dict[str, Any] = Field(default_factory=dict)
    analysis: Any | None = Field(default=None, description="VisionAnalysis result if analysis was requested")
    privacy_mode: str = Field(default="NORMAL", description="NORMAL, PRIVATE, or BLACKOUT")
    is_blackout: bool = Field(default=False, description="True if captured under blackout privacy condition")
    status: str = Field(default="success", description="success, blackout, error, or unanalyzed")
    error: str | None = Field(default=None)
