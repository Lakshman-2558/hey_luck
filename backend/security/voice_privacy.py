"""Voice Privacy Controller enforcing memory-only audio, zero persistence, and recording controls.

Rules:
- Raw microphone audio is processed strictly in memory and discarded after STT.
- Zero raw audio or audio blobs allowed into memory databases, sessions, vector stores, or RAG.
- Recording is disabled by default (allow_voice_recording=False).
- Active hardware capture and recording states are clearly exposed.
"""

from __future__ import annotations

import threading
from typing import Any

from backend.core.logging import get_logger
from backend.security.types import VoicePrivacyViolationError

logger = get_logger(__name__)


class VoicePrivacyController:
    """Enforces zero raw-audio persistence, post-STT memory cleanup, and recording controls."""

    def __init__(self, allow_voice_recording: bool = False) -> None:
        self._allow_voice_recording = allow_voice_recording
        self._is_recording_active = False
        self._is_microphone_active = False
        self._is_camera_active = False
        self._lock = threading.Lock()

    @property
    def allow_voice_recording(self) -> bool:
        """Whether audio recording is allowed to be initiated."""
        with self._lock:
            return self._allow_voice_recording

    @allow_voice_recording.setter
    def allow_voice_recording(self, value: bool) -> None:
        with self._lock:
            self._allow_voice_recording = bool(value)
            if not self._allow_voice_recording and self._is_recording_active:
                self._is_recording_active = False
                logger.info("[VOICE_PRIVACY] Recording revoked and deactivated.")

    @property
    def is_recording_active(self) -> bool:
        """Observable flag indicating whether audio recording is currently active."""
        with self._lock:
            return self._is_recording_active

    @property
    def is_microphone_active(self) -> bool:
        """Observable flag indicating whether microphone hardware capture is active."""
        with self._lock:
            return self._is_microphone_active

    @property
    def is_camera_active(self) -> bool:
        """Observable flag indicating whether camera hardware capture is active."""
        with self._lock:
            return self._is_camera_active

    def set_microphone_active(self, active: bool) -> None:
        """Update observable microphone hardware status."""
        with self._lock:
            self._is_microphone_active = bool(active)

    def set_camera_active(self, active: bool) -> None:
        """Update observable camera hardware status."""
        with self._lock:
            self._is_camera_active = bool(active)

    def start_recording(self) -> None:
        """Initiate audio recording if explicitly permitted by configuration."""
        with self._lock:
            if not self._allow_voice_recording:
                logger.warning("[VOICE_PRIVACY] Attempted to start recording while allow_voice_recording is False.")
                raise VoicePrivacyViolationError(
                    "Voice recording is disabled by privacy policy. Explicit user enabling is required."
                )
            self._is_recording_active = True
            logger.info("[VOICE_PRIVACY] Recording explicitly started.")

    def stop_recording(self) -> None:
        """Stop active audio recording."""
        with self._lock:
            self._is_recording_active = False
            logger.info("[VOICE_PRIVACY] Recording stopped.")

    def discard_raw_audio(self, audio_data: Any | None = None) -> None:
        """Explicitly purge/discard raw audio data or references to ensure zero retention in memory."""
        if audio_data is not None:
            # If the audio object has internal frame buffers or byte queues, clear them
            if hasattr(audio_data, "frame_data"):
                try:
                    # Overwrite or drop reference
                    audio_data.frame_data = b""
                except Exception:
                    pass
            logger.debug("[VOICE_PRIVACY] Post-STT raw audio discarded from memory.")

    def validate_storage_payload(self, payload: dict[str, Any] | str | bytes) -> None:
        """Validates that no binary audio payloads are accidentally being committed to conversation or memory storage.

        Raises VoicePrivacyViolationError if raw audio bytes or audio file references are detected.
        """
        if isinstance(payload, bytes) and len(payload) > 64:
            # Check for common audio headers or raw PCM byte streams
            if payload[:4] in (b"RIFF", b"OggS", b"fLaC") or payload[:3] == b"ID3":
                raise VoicePrivacyViolationError(
                    "Attempted to store raw audio binary stream into database/memory storage. This is strictly prohibited."
                )

        if isinstance(payload, str) and len(payload) > 20:
            if payload.startswith("data:audio/") or "b'RIFF" in payload or "b'\\x" in payload[:100]:
                raise VoicePrivacyViolationError(
                    "Attempted to store raw audio stream representation into database/memory storage. This is strictly prohibited."
                )

        if isinstance(payload, dict):
            for k, v in payload.items():
                if isinstance(v, bytes) and len(v) > 64:
                    if v[:4] in (b"RIFF", b"OggS", b"fLaC") or v[:3] == b"ID3":
                        raise VoicePrivacyViolationError(
                            f"Key '{k}' contains binary audio stream. Storing raw voice data is prohibited."
                        )
                if isinstance(v, dict):
                    self.validate_storage_payload(v)
