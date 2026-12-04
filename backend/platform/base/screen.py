"""Base abstract interface for screen capture and display perception."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any
from PIL import Image


class BaseScreenPlatform(ABC):
    """Abstract interface for screen capture and window inspection."""

    @abstractmethod
    def capture_screen(self, bbox: tuple[int, int, int, int] | None = None) -> Image.Image | None:
        """Captures the screen or specified bounding box as a PIL Image."""
        pass

    @abstractmethod
    def get_screen_size(self) -> tuple[int, int]:
        """Returns the primary screen dimensions (width, height)."""
        pass

    @abstractmethod
    def get_active_window_info(self) -> dict[str, Any]:
        """Returns details about the currently active foreground window or viewport."""
        pass

    @abstractmethod
    def list_windows(self) -> list[dict[str, Any]]:
        """Returns a list of visible application windows (desktop only, empty on mobile)."""
        pass
