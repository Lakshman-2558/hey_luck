"""Desktop screen perception adapter wrapping win32 / ImageGrab screen capture."""

from __future__ import annotations

import io
from typing import Any
from PIL import Image

from backend.core.logging import get_logger
from backend.platform.base.screen import BaseScreenPlatform
from backend.vision.capture import ScreenCaptureEngine, _safe_get_window_metadata

logger = get_logger(__name__)


class DesktopScreenPlatform(BaseScreenPlatform):
    """Desktop implementation using OS display APIs and ScreenCaptureEngine."""

    def __init__(self, capture_engine: ScreenCaptureEngine | None = None) -> None:
        self._engine = capture_engine or ScreenCaptureEngine()

    def capture_screen(self, bbox: tuple[int, int, int, int] | None = None) -> Image.Image | None:
        """Captures the desktop screen or bounding box."""
        try:
            screenshot = self._engine._capture_bbox(bbox=bbox) if bbox else self._engine.capture_fullscreen()
            if screenshot and screenshot.image_bytes:
                return Image.open(io.BytesIO(screenshot.image_bytes))
        except Exception as exc:
            logger.warning("DesktopScreenPlatform capture_screen error: %s", exc)
        return None

    def get_screen_size(self) -> tuple[int, int]:
        """Returns desktop screen width and height."""
        try:
            import pyautogui
            w, h = pyautogui.size()
            return int(w), int(h)
        except Exception:
            try:
                import ctypes
                user32 = ctypes.windll.user32
                return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
            except Exception:
                return 1920, 1080

    def get_active_window_info(self) -> dict[str, Any]:
        """Retrieves title and coordinates of active foreground window."""
        try:
            details = _safe_get_window_metadata()
            if details:
                bounds_list = [details.bounds.x, details.bounds.y, details.bounds.width, details.bounds.height] if details.bounds else [0, 0, 0, 0]
                return {
                    "title": details.title,
                    "process_id": details.pid,
                    "bounds": bounds_list,
                    "is_active": details.is_active,
                }
        except Exception as exc:
            logger.debug("DesktopScreenPlatform get_active_window_info failed: %s", exc)
        return {"title": "Unknown", "process_id": 0, "bounds": [0, 0, 0, 0], "is_active": False}

    def list_windows(self) -> list[dict[str, Any]]:
        """Enumerates visible application windows on the desktop."""
        results = []
        try:
            import pygetwindow as gw
            windows = gw.getAllWindows()
            for win in windows:
                if win.title and win.title.strip():
                    results.append({
                        "title": win.title,
                        "is_active": win.isActive,
                        "is_visible": getattr(win, "visible", True),
                        "bounds": [win.left, win.top, win.width, win.height],
                    })
        except Exception as exc:
            logger.debug("DesktopScreenPlatform list_windows failed: %s", exc)
        return results
