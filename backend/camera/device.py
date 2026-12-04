"""Camera device abstraction, mock device for headless/tests, and OpenCV hardware wrapper."""

from __future__ import annotations

import io
from abc import ABC, abstractmethod
from typing import Any

from backend.camera.models import CameraDeviceInfo, CameraFrame
from backend.core.logging import get_logger

logger = get_logger(__name__)


class BaseCameraDevice(ABC):
    """Abstract hardware/mock camera device interface."""

    def __init__(self, device_info: CameraDeviceInfo) -> None:
        self._device_info = device_info
        self._is_open = False

    @property
    def device_info(self) -> CameraDeviceInfo:
        return self._device_info

    @property
    def is_open(self) -> bool:
        return self._is_open

    @abstractmethod
    def open(self) -> bool:
        """Opens connection to camera hardware. Returns True on success."""
        ...

    @abstractmethod
    def close(self) -> None:
        """Immediately closes hardware connection and releases all resources."""
        ...

    @abstractmethod
    def capture_frame(self) -> CameraFrame | None:
        """Captures a single in-memory temporary frame. Returns None if device not open or capture failed."""
        ...


class MockCameraDevice(BaseCameraDevice):
    """High-fidelity mock camera device for unit testing and headless environments."""

    def __init__(
        self,
        device_info: CameraDeviceInfo | None = None,
        *,
        width: int = 640,
        height: int = 480,
        should_fail_open: bool = False,
        should_fail_capture: bool = False,
    ) -> None:
        info = device_info or CameraDeviceInfo(
            device_id="mock_camera_0",
            name="Mock Virtual Camera",
            is_default=True,
            resolutions=["640x480", "1280x720"],
            fps=30.0,
        )
        super().__init__(info)
        self.width = width
        self.height = height
        self.should_fail_open = should_fail_open
        self.should_fail_capture = should_fail_capture
        self.frame_count = 0
        self.close_called_count = 0

    def open(self) -> bool:
        if self.should_fail_open:
            self._is_open = False
            return False
        self._is_open = True
        return True

    def close(self) -> None:
        self._is_open = False
        self.close_called_count += 1

    def capture_frame(self) -> CameraFrame | None:
        if not self._is_open or self.should_fail_capture:
            return None

        self.frame_count += 1
        raw_bytes = self._generate_synthetic_image_bytes()
        return CameraFrame(
            width=self.width,
            height=self.height,
            format="JPEG",
            image_bytes=raw_bytes,
            is_temporary=True,
        )

    def _generate_synthetic_image_bytes(self) -> bytes:
        """Generates a valid JPEG image buffer in memory without writing to disk."""
        try:
            from PIL import Image, ImageDraw

            # Create a simple synthetic pattern (gradient or colored rectangle)
            img = Image.new("RGB", (self.width, self.height), color=(30, 80, 150))
            draw = ImageDraw.Draw(img)
            draw.rectangle(
                [20, 20, self.width - 20, self.height - 20],
                outline=(255, 255, 255),
                width=3,
            )
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=85)
            return buf.getvalue()
        except Exception:
            # Fallback 1x1 minimal valid JPEG byte stream if PIL is unavailable
            return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x01\x00H\x00H\x00\x00\xff\xdb\x00C\x00\x08\x06\x06\x07\x06\x05\x08\x07\x07\x07\t\t\x08\n\x0c\x14\r\x0c\x0b\x0b\x0c\x19\x12\x13\x0f\x14\x1d\x1a\x1f\x1e\x1d\x1a\x1c\x1c $.' \",#\x1c\x1c(7),01444\x1f'9=82<.342\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x01\x01\x11\x00\xff\xc4\x00\x1f\x00\x00\x01\x05\x01\x01\x01\x01\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x01\x02\x03\x04\x05\x06\x07\x08\t\n\x0b\xff\xda\x00\x08\x01\x01\x00\x00?\x00\xbf\x00\xff\xd9"


class OpenCVCameraDevice(BaseCameraDevice):
    """Real hardware camera device connected via OpenCV (cv2.VideoCapture)."""

    def __init__(self, device_index: int = 0, name: str = "Webcam") -> None:
        info = CameraDeviceInfo(
            device_id=device_index,
            name=f"{name} {device_index}",
            is_default=(device_index == 0),
            resolutions=["640x480", "1280x720", "1920x1080"],
            fps=30.0,
        )
        super().__init__(info)
        self._index = device_index
        self._cap: Any = None

    def open(self) -> bool:
        """Opens hardware camera, testing cv2.CAP_DSHOW on Windows and verifying immediate frame read."""
        try:
            import cv2
            import sys

            if self._cap is not None:
                try:
                    self._cap.release()
                except Exception:
                    pass
                self._cap = None

            # On Windows, try DirectShow (cv2.CAP_DSHOW) first to prevent delays/hangs
            if sys.platform.startswith("win"):
                self._cap = cv2.VideoCapture(self._index, cv2.CAP_DSHOW)
                if self._cap is None or not self._cap.isOpened():
                    if self._cap is not None:
                        self._cap.release()
                    self._cap = cv2.VideoCapture(self._index)
            else:
                self._cap = cv2.VideoCapture(self._index)

            if self._cap is not None and self._cap.isOpened():
                # Verify hardware by immediately reading a test frame
                ret, test_frame = self._cap.read()
                if ret and test_frame is not None and test_frame.size > 0:
                    self._is_open = True
                    logger.info(
                        "OpenCV camera opened successfully on index %d (resolution=%dx%d)",
                        self._index,
                        test_frame.shape[1],
                        test_frame.shape[0],
                    )
                    return True
                else:
                    logger.warning("OpenCV camera opened on index %d but initial frame read failed", self._index)
                    self._cap.release()
                    self._cap = None
                    self._is_open = False
                    return False

            self._is_open = False
            return False
        except Exception as exc:
            logger.warning("OpenCV device open error for index %d: %s", self._index, exc)
            if self._cap is not None:
                try:
                    self._cap.release()
                except Exception:
                    pass
                self._cap = None
            self._is_open = False
            return False

    def close(self) -> None:
        """Immediately release the hardware capture handle."""
        try:
            if self._cap is not None:
                self._cap.release()
                self._cap = None
        except Exception as exc:
            logger.debug("OpenCV device close error: %s", exc)
        finally:
            self._is_open = False

    def capture_frame(self) -> CameraFrame | None:
        """Capture a real current frame from the camera device."""
        if not self._is_open or self._cap is None:
            return None

        try:
            import cv2

            # Discard any older buffered frame to guarantee freshest verified hardware frame
            self._cap.grab()
            ret, frame = self._cap.read()
            if not ret or frame is None or frame.size == 0:
                return None

            h, w = frame.shape[:2]
            if h <= 0 or w <= 0:
                return None

            # Encode frame to JPEG buffer in-memory
            success, encoded_buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
            if not success:
                return None

            return CameraFrame(
                width=w,
                height=h,
                format="JPEG",
                image_bytes=encoded_buf.tobytes(),
                is_temporary=True,
            )
        except Exception as exc:
            logger.warning("OpenCV frame capture error: %s", exc)
            return None


class CameraDiscovery:
    """Discovers available cameras on the host platform."""

    _mock_devices: list[BaseCameraDevice] = []

    @classmethod
    def register_mock_device(cls, device: BaseCameraDevice) -> None:
        cls._mock_devices.append(device)

    @classmethod
    def clear_mock_devices(cls) -> None:
        cls._mock_devices.clear()

    @classmethod
    def list_devices(cls) -> list[CameraDeviceInfo]:
        """Lists available camera devices, using mock registrations or scanning OpenCV."""
        # 1. Check registered mock devices
        if cls._mock_devices:
            return [dev.device_info for dev in cls._mock_devices]

        # 2. Check real devices via OpenCV if installed
        devices: list[CameraDeviceInfo] = []
        try:
            import cv2
            import sys

            backend = cv2.CAP_DSHOW if sys.platform.startswith("win") else cv2.CAP_ANY
            # Probe index 0 to 2
            for idx in range(3):
                cap = cv2.VideoCapture(idx, backend)
                if cap is None or not cap.isOpened():
                    if cap is not None:
                        cap.release()
                    cap = cv2.VideoCapture(idx)

                if cap is not None and cap.isOpened():
                    ret, test_frame = cap.read()
                    if ret and test_frame is not None and test_frame.size > 0:
                        devices.append(
                            CameraDeviceInfo(
                                device_id=idx,
                                name=f"Camera {idx}",
                                is_default=(idx == 0),
                                resolutions=[f"{test_frame.shape[1]}x{test_frame.shape[0]}"],
                                fps=30.0,
                            )
                        )
                    cap.release()
        except Exception as exc:
            logger.debug("CameraDiscovery error: %s", exc)

        # 3. If no physical devices found or OpenCV missing, return standard mock device
        if not devices:
            devices.append(
                CameraDeviceInfo(
                    device_id="mock_default",
                    name="Default Virtual Camera",
                    is_default=True,
                    resolutions=["640x480", "1280x720"],
                    fps=30.0,
                )
            )

        return devices
