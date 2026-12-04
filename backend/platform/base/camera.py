"""Base abstract interface for camera video and frame capture."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any
from PIL import Image


class BaseCameraPlatform(ABC):
    """Abstract interface for camera capture across platforms."""

    @abstractmethod
    def start(self) -> bool:
        """Initializes and opens the camera stream."""
        pass

    @abstractmethod
    def stop(self) -> None:
        """Stops the camera stream and releases hardware/network resources."""
        pass

    @abstractmethod
    def is_active(self) -> bool:
        """Returns True if the camera is currently active and streaming."""
        pass

    @abstractmethod
    def capture_frame(self) -> Image.Image | None:
        """Captures and returns the latest video frame as a PIL Image."""
        pass

    @abstractmethod
    def capture_jpeg_bytes(self, quality: int = 80) -> bytes | None:
        """Returns the latest video frame compressed as JPEG bytes."""
        pass

    @abstractmethod
    def list_cameras(self) -> list[dict[str, Any]]:
        """Returns a list of available cameras and descriptors."""
        pass
