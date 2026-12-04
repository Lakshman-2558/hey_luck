"""Camera subsystem for Hey Luck.

Provides provider-agnostic and hardware-agnostic camera control,
strict user permissions, BLACKOUT privacy enforcement, and in-memory frame processing.
"""

from backend.camera.device import (
    BaseCameraDevice,
    CameraDiscovery,
    MockCameraDevice,
    OpenCVCameraDevice,
)
from backend.camera.models import (
    CameraDeviceInfo,
    CameraFrame,
    CameraObservation,
    CameraPermission,
    CameraState,
)
from backend.camera.service import (
    CameraError,
    CameraHardwareError,
    CameraPermissionError,
    CameraPrivacyError,
    CameraService,
)

__all__ = [
    "BaseCameraDevice",
    "CameraDeviceInfo",
    "CameraDiscovery",
    "CameraError",
    "CameraFrame",
    "CameraHardwareError",
    "CameraObservation",
    "CameraPermission",
    "CameraPermissionError",
    "CameraPrivacyError",
    "CameraService",
    "CameraState",
    "MockCameraDevice",
    "OpenCVCameraDevice",
]
