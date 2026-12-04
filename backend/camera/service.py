"""Camera service managing lifecycle, hardware access, permissions, and privacy modes.

Enforces Rule 11/12/14:
- Camera is OFF by default.
- Explicit user permission required before hardware activation.
- Privacy mode BLACKOUT immediately shuts down camera and blocks access.
- In-memory frames are strictly temporary and never stored to disk automatically.
- No silent AI uploads: analysis only occurs on explicit request.
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Any, Callable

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
from backend.core.logging import get_logger
from backend.vision.analyzer import VisionAnalyzer

logger = get_logger(__name__)


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class CameraError(Exception):
    """Base exception for camera subsystem failures."""


class CameraPermissionError(CameraError):
    """Raised when camera access is attempted without explicit permission."""


class CameraPrivacyError(CameraError):
    """Raised when camera access is attempted in BLACKOUT privacy mode."""


class CameraHardwareError(CameraError):
    """Raised when camera hardware fails to initialize or capture."""


class CameraService:
    """Unified service for managing camera devices, stream lifecycle, and visual perception."""

    def __init__(
        self,
        *,
        default_device: BaseCameraDevice | None = None,
        default_device_index: int = 0,
        vision_analyzer: VisionAnalyzer | None = None,
        privacy_mode: str = "NORMAL",
    ) -> None:
        self._state: CameraState = CameraState.OFF
        self._permission: CameraPermission = CameraPermission(is_granted=False)
        self._current_device: BaseCameraDevice | None = default_device
        self._default_device_index = default_device_index
        self._vision_analyzer: VisionAnalyzer | None = vision_analyzer
        self._privacy_mode: str = privacy_mode.upper()
        self._lock = threading.RLock()

        # Continuous observation worker state
        self._continuous_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._last_observation: CameraObservation | None = None

        if self._privacy_mode == "BLACKOUT":
            self._state = CameraState.BLACKOUT

        # Subscribe to central privacy mode transitions
        try:
            from backend.security.manager import get_security_manager
            get_security_manager().subscribe_privacy_mode_change(self._on_security_privacy_mode_change)
            if get_security_manager().is_blackout:
                self._privacy_mode = "BLACKOUT"
                self._state = CameraState.BLACKOUT
        except Exception:
            pass

    @property
    def is_camera_active(self) -> bool:
        """Observable state indicating whether camera hardware is actively capturing."""
        return self.is_active

    def _on_security_privacy_mode_change(self, mode: Any) -> None:
        """Handle global privacy mode transition from SecurityManager."""
        mode_str = mode.value if hasattr(mode, "value") else str(mode)
        self.set_privacy_mode(mode_str)

    @property
    def state(self) -> CameraState:
        """Observable state of the camera subsystem."""
        with self._lock:
            return self._state

    @property
    def privacy_mode(self) -> str:
        """Active privacy mode (NORMAL, PRIVATE, BLACKOUT)."""
        return self._privacy_mode

    @property
    def current_device(self) -> BaseCameraDevice | None:
        return self._current_device

    @property
    def last_observation(self) -> CameraObservation | None:
        return self._last_observation

    @property
    def vision_analyzer(self) -> VisionAnalyzer | None:
        return self._vision_analyzer

    @vision_analyzer.setter
    def vision_analyzer(self, analyzer: VisionAnalyzer | None) -> None:
        self._vision_analyzer = analyzer

    # ------------------------------------------------------------------
    # Permission Management (Rule 12)
    # ------------------------------------------------------------------

    def has_permission(self) -> bool:
        """Check whether explicit user permission is currently granted."""
        return self._permission.is_granted

    def request_permission(self, granted_by: str = "user") -> bool:
        """Explicitly grant camera permission."""
        with self._lock:
            self._permission.is_granted = True
            self._permission.granted_at = _utcnow_iso()
            self._permission.revoked_at = None
            self._permission.granted_by = granted_by
            logger.info("Camera permission explicitly granted by '%s'.", granted_by)
            return True

    def revoke_permission(self) -> None:
        """Revoke camera permission and immediately stop hardware if running."""
        with self._lock:
            self._permission.is_granted = False
            self._permission.revoked_at = _utcnow_iso()
            logger.info("Camera permission revoked.")
            if self.is_active:
                self.stop()

    def get_permission_info(self) -> CameraPermission:
        """Return the current permission status record."""
        return self._permission

    # ------------------------------------------------------------------
    # Privacy Mode Handling (Rule 14)
    # ------------------------------------------------------------------

    def set_privacy_mode(self, mode: str) -> None:
        """Update active privacy state. BLACKOUT immediately shuts down camera."""
        clean_mode = mode.strip().upper()
        if clean_mode not in ("NORMAL", "PRIVATE", "BLACKOUT"):
            logger.warning("Unrecognized privacy mode '%s'; ignoring update.", mode)
            return

        with self._lock:
            self._privacy_mode = clean_mode
            logger.info("CameraService privacy mode set to: %s", self._privacy_mode)

            if self._privacy_mode == "BLACKOUT":
                logger.warning("BLACKOUT privacy mode activated. Shutting down camera immediately.")
                self.stop()
                self._state = CameraState.BLACKOUT
            elif self._state == CameraState.BLACKOUT:
                # Exiting BLACKOUT returns to OFF
                self._state = CameraState.OFF

    # ------------------------------------------------------------------
    # Lifecycle Management (Rule 12, Rule 14)
    # ------------------------------------------------------------------

    def list_devices(self) -> list[CameraDeviceInfo]:
        """Enumerate available physical or mock camera devices."""
        return CameraDiscovery.list_devices()

    def start(self, device_id: int | str | None = None) -> bool:
        """Activate camera hardware after validating privacy mode, permission, and verified frame capture."""
        with self._lock:
            # 1. Check BLACKOUT mode
            if self._privacy_mode == "BLACKOUT":
                self._state = CameraState.BLACKOUT
                raise CameraPrivacyError("Camera activation is strictly prohibited in BLACKOUT mode.")

            # 2. Check explicit permission
            if not self.has_permission():
                raise CameraPermissionError(
                    "Camera access requires explicit user permission. Please grant permission before activating."
                )

            # 3. If already active and on desired device, return True
            if self.is_active:
                return True

            self._state = CameraState.STARTING
            logger.info("Starting camera device (requested device_id=%s)...", device_id)

            # 4. Resolve device to open
            device_to_open: BaseCameraDevice | None = None

            # Case A: Default device explicitly set on self._current_device (e.g. mock passed to __init__)
            if self._current_device is not None and (
                device_id is None or self._current_device.device_info.device_id == device_id
            ):
                device_to_open = self._current_device

            # Case B: Mock devices registered in CameraDiscovery
            elif CameraDiscovery._mock_devices:
                device_to_open = CameraDiscovery._mock_devices[0]

            # Case C: Explicit mock requested by ID string
            elif isinstance(device_id, str) and device_id.startswith("mock"):
                device_to_open = MockCameraDevice(
                    device_info=CameraDeviceInfo(device_id=device_id, name=f"Camera {device_id}")
                )

            # Case D: Hardware device via OpenCV
            else:
                target_idx = device_id if isinstance(device_id, int) else self._default_device_index
                try:
                    from backend.core.config import get_settings
                    if device_id is None:
                        target_idx = getattr(get_settings(), "camera_index", target_idx)
                except Exception:
                    pass

                # Try primary index first
                dev = OpenCVCameraDevice(device_index=target_idx)
                if dev.open():
                    device_to_open = dev
                else:
                    dev.close()

                # If primary index failed, probe bounded candidate set [0, 1, 2] (excluding target_idx)
                if device_to_open is None:
                    candidates = [i for i in [0, 1, 2] if i != target_idx]
                    for cand_idx in candidates:
                        cand_dev = OpenCVCameraDevice(device_index=cand_idx)
                        if cand_dev.open():
                            logger.info("Found working camera on candidate index %d", cand_idx)
                            device_to_open = cand_dev
                            break
                        else:
                            cand_dev.close()

            if device_to_open is None:
                self._state = CameraState.ERROR
                raise CameraHardwareError(
                    f"Failed to initialize camera on index {device_id} or candidate indices (0-2). Device is unavailable or could not be opened."
                )

            # 5. Open connection if not already open
            if not device_to_open.is_open:
                try:
                    success = device_to_open.open()
                    if not success:
                        self._state = CameraState.ERROR
                        raise CameraHardwareError(
                            f"Failed to initialize camera device: {device_to_open.device_info.device_id}"
                        )
                except CameraHardwareError:
                    raise
                except Exception as exc:
                    self._state = CameraState.ERROR
                    raise CameraHardwareError(f"Unexpected error opening camera: {exc}") from exc

            # 6. CRITICAL RULE: ACTIVE requires verified frame capture!
            test_frame = device_to_open.capture_frame()
            if test_frame is None or not test_frame.has_content():
                device_to_open.close()
                self._state = CameraState.ERROR
                raise CameraHardwareError(
                    f"Camera device {device_to_open.device_info.device_id} opened but failed to capture a valid verification frame."
                )

            self._current_device = device_to_open
            self._state = CameraState.ACTIVE
            logger.info("Camera activated successfully (state=ACTIVE, device=%s).",
                        self._current_device.device_info.name)
            return True

    def stop(self) -> None:
        """Immediately release hardware resources and halt observation workers."""
        with self._lock:
            logger.info("Stopping camera device...")
            # Stop continuous observation worker first
            self.stop_continuous_observation()

            if self._state not in (CameraState.OFF, CameraState.STOPPED, CameraState.BLACKOUT):
                self._state = CameraState.STOPPING

            if self._current_device is not None and self._current_device.is_open:
                try:
                    self._current_device.close()
                except Exception as exc:
                    logger.warning("Error closing camera device: %s", exc)

            if self._privacy_mode == "BLACKOUT":
                self._state = CameraState.BLACKOUT
            else:
                self._state = CameraState.STOPPED

            logger.info("Camera stopped successfully (state=%s).", self._state.value)

    @property
    def is_active(self) -> bool:
        """Returns True if the camera is currently ACTIVE and hardware is open."""
        with self._lock:
            return (
                self._state == CameraState.ACTIVE
                and self._current_device is not None
                and self._current_device.is_open
            )

    # ------------------------------------------------------------------
    # Frame Capture (Rule 12: In-memory only)
    # ------------------------------------------------------------------

    def capture_frame(self) -> CameraFrame:
        """Capture a single in-memory temporary frame. Never writes to disk."""
        with self._lock:
            if self._privacy_mode == "BLACKOUT":
                raise CameraPrivacyError("Camera capture is strictly prohibited in BLACKOUT mode.")

            if not self.is_active or self._current_device is None:
                raise CameraError("Camera is not active. Call start() before capturing a frame.")

            frame = self._current_device.capture_frame()
            if frame is None or not frame.has_content():
                raise CameraHardwareError("Failed to capture valid frame from camera device.")

            return frame

    # ------------------------------------------------------------------
    # Observation and Analysis (Rule 12, Rule 16)
    # ------------------------------------------------------------------

    def observe_and_analyze(self, prompt: str | None = None) -> CameraObservation:
        """Perceive a single frame and optionally analyze it with VisionAnalyzer.

        No silent external uploads: AI analysis is only performed when explicitly requested
        or when an analyzer is actively configured.
        """
        if self._privacy_mode == "BLACKOUT":
            return CameraObservation(
                status="blackout",
                is_blackout=True,
                privacy_mode="BLACKOUT",
                error="Camera observation disabled in BLACKOUT privacy mode.",
            )

        try:
            frame = self.capture_frame()
            analysis = None
            analyzer = self._vision_analyzer
            if analyzer is None and prompt:
                try:
                    from backend.ai import get_ai_manager
                    analyzer = VisionAnalyzer(provider=get_ai_manager())
                except Exception:
                    analyzer = None

            if analyzer is not None:
                analysis = analyzer.analyze_camera_frame(frame, prompt=prompt)

            obs = CameraObservation(
                status="success",
                device_info=self._current_device.device_info if self._current_device else None,
                frame_metadata={
                    "width": frame.width,
                    "height": frame.height,
                    "format": frame.format,
                    "frame_id": frame.frame_id,
                },
                analysis=analysis,
                privacy_mode=self._privacy_mode,
            )
            with self._lock:
                self._last_observation = obs
            return obs
        except Exception as exc:
            logger.debug("observe_and_analyze failed: %s", exc)
            return CameraObservation(
                status="error",
                error=str(exc),
                privacy_mode=self._privacy_mode,
            )

    # ------------------------------------------------------------------
    # Continuous Observation
    # ------------------------------------------------------------------

    def start_continuous_observation(
        self,
        interval_sec: float = 1.0,
        callback: Callable[[CameraObservation], None] | None = None,
    ) -> None:
        """Start a background observation loop at the requested interval.

        Safe stop event ensures clean termination without orphan threads.
        """
        with self._lock:
            if self._privacy_mode == "BLACKOUT":
                raise CameraPrivacyError("Continuous observation blocked in BLACKOUT mode.")

            if not self.is_active:
                self.start()

            if self._continuous_thread is not None and self._continuous_thread.is_alive():
                return  # already running

            self._stop_event.clear()

            def _worker() -> None:
                logger.debug("Continuous camera observation worker started.")
                while not self._stop_event.is_set():
                    if self._privacy_mode == "BLACKOUT" or not self.is_active:
                        break
                    try:
                        obs = self.observe_and_analyze()
                        if callback is not None:
                            callback(obs)
                    except Exception as err:
                        logger.debug("Continuous observation error: %s", err)

                    self._stop_event.wait(max(0.1, interval_sec))
                logger.debug("Continuous camera observation worker stopped.")

            self._continuous_thread = threading.Thread(
                target=_worker,
                daemon=True,
                name="CameraContinuousWorker",
            )
            self._continuous_thread.start()

    def stop_continuous_observation(self) -> None:
        """Signal and wait for background continuous observation worker to stop."""
        self._stop_event.set()
        if self._continuous_thread is not None and self._continuous_thread.is_alive():
            self._continuous_thread.join(timeout=2.0)
            self._continuous_thread = None
