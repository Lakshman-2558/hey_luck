"""Desktop camera platform adapter wrapping local OpenCV CameraDevice and CameraService."""

from __future__ import annotations

import io
from typing import Any
from PIL import Image

from backend.camera.service import CameraService
from backend.core.logging import get_logger
from backend.platform.base.camera import BaseCameraPlatform

logger = get_logger(__name__)


class DesktopCameraPlatform(BaseCameraPlatform):
    """Desktop implementation using local OpenCV camera device via CameraService."""

    def __init__(
        self,
        camera_service: CameraService | None = None,
        camera_index: int | None = None,
    ) -> None:
        if camera_index is None:
            try:
                from backend.core.config import get_settings
                self._camera_index = getattr(get_settings(), "camera_index", 0)
            except Exception:
                self._camera_index = 0
        else:
            self._camera_index = camera_index

        self._service = camera_service or CameraService(default_device_index=self._camera_index)

    def start(self, device_id: int | str | None = None) -> bool:
        """Starts the underlying camera service, targeting configured or requested camera index."""
        target_device = device_id if device_id is not None else self._camera_index
        try:
            return self._service.start(device_id=target_device)
        except Exception as exc:
            logger.warning("DesktopCameraPlatform start failed: %s", exc)
            return False

    def stop(self) -> None:
        """Stops the underlying camera service."""
        try:
            self._service.stop()
        except Exception as exc:
            logger.warning("DesktopCameraPlatform stop failed: %s", exc)

    @property
    def service(self) -> CameraService:
        """Access underlying CameraService instance."""
        return self._service

    def is_active(self) -> bool:
        """Returns True if the camera service is actively running."""
        try:
            return self._service.is_active
        except Exception:
            return False

    def capture_frame(self) -> Image.Image | None:
        """Captures a PIL Image frame using CameraService."""
        try:
            frame_obj = self._service.capture_frame()
            if frame_obj is not None:
                if getattr(frame_obj, "image", None) is not None:
                    return frame_obj.image
                if frame_obj.image_bytes:
                    return Image.open(io.BytesIO(frame_obj.image_bytes))
        except Exception as exc:
            logger.warning("DesktopCameraPlatform capture_frame failed: %s", exc)
        return None

    def capture_jpeg_bytes(self, quality: int = 80) -> bytes | None:
        """Returns the latest captured frame encoded as JPEG bytes."""
        img = self.capture_frame()
        if img is None:
            return None
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        return buf.getvalue()

    def list_cameras(self) -> list[dict[str, Any]]:
        """Queries CameraService for available local camera devices."""
        try:
            return [cam.model_dump() for cam in self._service.list_devices()]
        except Exception as exc:
            logger.debug("DesktopCameraPlatform list_cameras failed: %s", exc)
            return []
