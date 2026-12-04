"""Mobile bridge adapters for streaming audio, camera frames, and client notifications over API/WebSocket."""

from __future__ import annotations

import io
import threading
from typing import Any, Callable
from PIL import Image

from backend.core.logging import get_logger
from backend.platform.base.audio import BaseAudioPlatform
from backend.platform.base.camera import BaseCameraPlatform
from backend.platform.base.notification import BaseNotificationPlatform
from backend.security import PrivacyMode, get_security_manager

logger = get_logger(__name__)


class MobileClientBridge(BaseAudioPlatform, BaseCameraPlatform, BaseNotificationPlatform):
    """Bridges remote mobile client streams (audio, camera frames, notifications) to backend."""

    # Security limits
    MAX_AUDIO_CHUNK_BYTES = 256 * 1024       # 256 KB max per audio chunk
    MAX_CAMERA_FRAME_BYTES = 2 * 1024 * 1024  # 2 MB max per camera frame

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._is_recording = False
        self._audio_chunk_callback: Callable[[bytes], None] | None = None
        self._last_frame_bytes: bytes | None = None
        self._last_frame_image: Image.Image | None = None
        self._camera_active = False
        self._notification_sink: Callable[[str, str], None] | None = None
        self._outbound_audio_sink: Callable[[bytes, str], None] | None = None

    # --- Audio Platform ---
    def start_recording(self, on_chunk: Callable[[bytes], None]) -> None:
        with self._lock:
            self._is_recording = True
            self._audio_chunk_callback = on_chunk

    def stop_recording(self) -> None:
        with self._lock:
            self._is_recording = False
            self._audio_chunk_callback = None

    def is_recording(self) -> bool:
        with self._lock:
            return self._is_recording

    def play_audio(self, audio_data: bytes, format: str = "wav") -> None:
        """Sends audio data to connected mobile client for playback."""
        with self._lock:
            sink = self._outbound_audio_sink
        if sink:
            try:
                sink(audio_data, format)
            except Exception as exc:
                logger.warning("Failed streaming audio to mobile client: %s", exc)

    def stop_playback(self) -> None:
        pass

    def ingest_audio_chunk(self, chunk: bytes) -> bool:
        """Called when a mobile client pushes an audio chunk over WebSocket."""
        # 1. Check SecurityManager privacy mode
        sec = get_security_manager()
        if sec.privacy_mode == PrivacyMode.BLACKOUT:
            logger.debug("Mobile audio dropped: BLACKOUT active")
            return False

        # 2. Check payload limit
        if len(chunk) > self.MAX_AUDIO_CHUNK_BYTES:
            logger.warning("Mobile audio chunk exceeded size limit (%d bytes)", len(chunk))
            return False

        with self._lock:
            cb = self._audio_chunk_callback
            active = self._is_recording

        if active and cb:
            try:
                cb(chunk)
                return True
            except Exception as exc:
                logger.warning("Error in mobile audio callback: %s", exc)
        return False

    # --- Camera Platform ---
    def start(self) -> bool:
        with self._lock:
            self._camera_active = True
        return True

    def stop(self) -> None:
        with self._lock:
            self._camera_active = False
            self._last_frame_bytes = None
            self._last_frame_image = None

    def is_active(self) -> bool:
        with self._lock:
            return self._camera_active

    def capture_frame(self) -> Image.Image | None:
        # Enforce BLACKOUT mode
        sec = get_security_manager()
        if sec.privacy_mode == PrivacyMode.BLACKOUT:
            return None
        with self._lock:
            return self._last_frame_image

    def capture_jpeg_bytes(self, quality: int = 80) -> bytes | None:
        sec = get_security_manager()
        if sec.privacy_mode == PrivacyMode.BLACKOUT:
            return None
        with self._lock:
            return self._last_frame_bytes

    def list_cameras(self) -> list[dict[str, Any]]:
        return [
            {"id": "mobile_front", "name": "Mobile Front Camera", "is_mobile": True},
            {"id": "mobile_back", "name": "Mobile Back Camera", "is_mobile": True},
        ]

    def ingest_camera_frame(self, frame_bytes: bytes) -> bool:
        """Called when mobile client uploads/streams a JPEG frame."""
        # 1. Enforce BLACKOUT mode
        sec = get_security_manager()
        if sec.privacy_mode == PrivacyMode.BLACKOUT:
            logger.debug("Mobile camera frame dropped: BLACKOUT active")
            return False

        # 2. Enforce size limit
        if len(frame_bytes) > self.MAX_CAMERA_FRAME_BYTES:
            logger.warning("Mobile camera frame exceeded size limit (%d bytes)", len(frame_bytes))
            return False

        try:
            img = Image.open(io.BytesIO(frame_bytes))
            img.verify()
            # Re-open for actual raster image after verify
            img = Image.open(io.BytesIO(frame_bytes))
            img.load()
            with self._lock:
                self._last_frame_bytes = frame_bytes
                self._last_frame_image = img
            return True
        except Exception as exc:
            logger.warning("Invalid mobile camera frame received: %s", exc)
            return False

    # --- Notification Platform ---
    def set_notification_sink(self, sink: Callable[[str, str], None] | None) -> None:
        with self._lock:
            self._notification_sink = sink

    def set_audio_playback_sink(self, sink: Callable[[bytes, str], None] | None) -> None:
        with self._lock:
            self._outbound_audio_sink = sink

    def show_notification(self, title: str, message: str, sound: bool = True) -> bool:
        """Dispatches notification event to connected mobile client."""
        with self._lock:
            sink = self._notification_sink
        if sink:
            try:
                sink(title, message)
                return True
            except Exception as exc:
                logger.warning("Failed pushing notification to mobile client: %s", exc)
        return False
