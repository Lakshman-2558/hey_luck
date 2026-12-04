"""Screen and Window capture engine with in-memory buffers and graceful fallbacks.

Adheres strictly to Rule 13 (Screen/Vision Privacy):
- Captures are held in-memory as byte buffers and discarded after processing.
- No screenshots are permanently written to disk or logged.
- Sensitive regions can be redacted prior to analysis.
"""

from __future__ import annotations

import io
from typing import Sequence

from backend.core.logging import get_logger
from backend.vision.models import ScreenRegion, Screenshot, WindowMetadata

logger = get_logger(__name__)


def _safe_get_window_metadata() -> WindowMetadata | None:
    """Safely retrieves active foreground window details using pywin32 / pygetwindow."""
    try:
        import win32gui
        import win32process

        hwnd = win32gui.GetForegroundWindow()
        if not hwnd:
            return None

        title = win32gui.GetWindowText(hwnd)
        rect = win32gui.GetWindowRect(hwnd)
        x1, y1, x2, y2 = rect
        width = max(0, x2 - x1)
        height = max(0, y2 - y1)

        _, pid = win32process.GetWindowThreadProcessId(hwnd)

        bounds = ScreenRegion(x=x1, y=y1, width=width, height=height) if width > 0 and height > 0 else None

        return WindowMetadata(
            title=title,
            is_active=True,
            bounds=bounds,
            pid=pid,
        )
    except Exception as exc:
        logger.debug("Active window metadata inspection error: %s", exc)
        return None


class ScreenCaptureEngine:
    """Captures desktop pixels into in-memory byte buffers with scaling and redaction."""

    def __init__(
        self,
        *,
        max_width: int = 1920,
        max_height: int = 1080,
        output_format: str = "PNG",
    ) -> None:
        self.max_width = max_width
        self.max_height = max_height
        self.output_format = output_format.upper()

    def get_active_window(self) -> WindowMetadata | None:
        """Inspect the current active window on the desktop."""
        return _safe_get_window_metadata()

    def capture_fullscreen(
        self,
        *,
        redact_regions: Sequence[ScreenRegion] | None = None,
    ) -> Screenshot | None:
        """Capture the full primary desktop into an in-memory Screenshot container."""
        return self._capture_bbox(bbox=None, redact_regions=redact_regions)

    def capture_active_window(
        self,
        *,
        redact_regions: Sequence[ScreenRegion] | None = None,
    ) -> tuple[Screenshot | None, WindowMetadata | None]:
        """Capture the bounds of the active foreground window."""
        win_meta = self.get_active_window()
        if not win_meta or not win_meta.bounds:
            # Fallback to full screen if active window bounds are missing
            return self.capture_fullscreen(redact_regions=redact_regions), win_meta

        b = win_meta.bounds
        bbox = (b.x, b.y, b.right, b.bottom)
        screenshot = self._capture_bbox(bbox=bbox, redact_regions=redact_regions)
        return screenshot, win_meta

    def capture_region(
        self,
        region: ScreenRegion,
        *,
        redact_regions: Sequence[ScreenRegion] | None = None,
    ) -> Screenshot | None:
        """Capture an explicit rectangular screen region."""
        bbox = (region.x, region.y, region.right, region.bottom)
        return self._capture_bbox(bbox=bbox, redact_regions=redact_regions)

    def _capture_bbox(
        self,
        bbox: tuple[int, int, int, int] | None = None,
        redact_regions: Sequence[ScreenRegion] | None = None,
    ) -> Screenshot | None:
        """Internal worker capturing screen area via Pillow or GDI BitBlt."""
        img = self._grab_image(bbox)
        if img is None:
            return None

        # Redact sensitive regions if specified
        if redact_regions:
            img = self._apply_redaction(img, redact_regions, offset=bbox[:2] if bbox else (0, 0))

        # Downscale if exceeding max dimensions to bound memory & tokens
        orig_w, orig_h = img.size
        if orig_w > self.max_width or orig_h > self.max_height:
            img.thumbnail((self.max_width, self.max_height))

        # Encode image to in-memory byte buffer
        buffer = io.BytesIO()
        save_format = "JPEG" if self.output_format in ("JPEG", "JPG") else "PNG"
        img.save(buffer, format=save_format)
        image_bytes = buffer.getvalue()

        return Screenshot(
            image_bytes=image_bytes,
            width=img.width,
            height=img.height,
            format=save_format,
            is_temporary=True,
        )

    def _grab_image(self, bbox: tuple[int, int, int, int] | None = None) -> Any:
        """Attempts Pillow ImageGrab with pywin32 GDI fallback."""
        # 1. Primary: Pillow ImageGrab
        try:
            from PIL import ImageGrab
            img = ImageGrab.grab(bbox=bbox)
            if img:
                return img
        except Exception as exc:
            logger.debug("Pillow ImageGrab failed: %s", exc)

        # 2. Fallback: pywin32 GDI capture
        try:
            return self._grab_via_gdi(bbox)
        except Exception as exc:
            logger.debug("GDI capture failed: %s", exc)

        return None

    def _grab_via_gdi(self, bbox: tuple[int, int, int, int] | None = None) -> Any:
        """Fallback capturing bitmap via Windows GDI."""
        import win32con
        import win32gui
        import win32ui
        from PIL import Image

        hwnd = win32gui.GetDesktopWindow()
        l, t, r, b = bbox if bbox else win32gui.GetWindowRect(hwnd)
        w = max(1, r - l)
        h = max(1, b - t)

        hwnd_dc = win32gui.GetWindowDC(hwnd)
        mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
        save_dc = mfc_dc.CreateCompatibleDC()

        save_bitmap = win32ui.CreateBitmap()
        save_bitmap.CreateCompatibleBitmap(mfc_dc, w, h)
        save_dc.SelectObject(save_bitmap)

        save_dc.BitBlt((0, 0), (w, h), mfc_dc, (l, t), win32con.SRCCOPY)

        bmp_info = save_bitmap.GetInfo()
        bmp_str = save_bitmap.GetBitmapBits(True)
        img = Image.frombuffer("RGB", (bmp_info["bmWidth"], bmp_info["bmHeight"]), bmp_str, "raw", "BGRX", 0, 1)

        win32gui.DeleteObject(save_bitmap.GetHandle())
        save_dc.DeleteDC()
        mfc_dc.DeleteDC()
        win32gui.ReleaseDC(hwnd, hwnd_dc)

        return img

    def _apply_redaction(
        self,
        image: Any,
        regions: Sequence[ScreenRegion],
        offset: tuple[int, int] = (0, 0),
    ) -> Any:
        """Draws solid black rectangles over sensitive screen regions."""
        try:
            from PIL import ImageDraw

            draw = ImageDraw.Draw(image)
            ox, oy = offset
            for r in regions:
                # Adjust for region coordinate offset
                rx1 = r.x - ox
                ry1 = r.y - oy
                rx2 = rx1 + r.width
                ry2 = ry1 + r.height
                draw.rectangle([rx1, ry1, rx2, ry2], fill="black")
        except Exception as exc:
            logger.warning("Failed to apply redaction to screen capture: %s", exc)
        return image
