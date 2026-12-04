"""Desktop audio platform adapter wrapping local microphone and sound playback."""

from __future__ import annotations

import threading
from typing import Callable

from backend.core.logging import get_logger
from backend.platform.base.audio import BaseAudioPlatform
from backend.voice.audio_input import AudioInput

logger = get_logger(__name__)


class DesktopAudioPlatform(BaseAudioPlatform):
    """Wraps local host microphone (PyAudio/speech_recognition) and system audio."""

    def __init__(self, audio_input: AudioInput | None = None) -> None:
        self._audio_input = audio_input or AudioInput()
        self._is_recording = False
        self._record_thread: threading.Thread | None = None
        self._stop_event = threading.Event()

    def start_recording(self, on_chunk: Callable[[bytes], None]) -> None:
        """Starts capturing microphone frames using local AudioInput."""
        if self._is_recording:
            return
        self._is_recording = True
        self._stop_event.clear()

        def _worker() -> None:
            try:
                # Capture continuous audio chunks from local microphone
                for chunk in self._audio_input.capture_continuous(stop_event=self._stop_event):
                    if self._stop_event.is_set():
                        break
                    if chunk:
                        on_chunk(chunk)
            except Exception as exc:
                logger.error("DesktopAudioPlatform recording error: %s", exc)
            finally:
                self._is_recording = False

        self._record_thread = threading.Thread(target=_worker, name="DesktopAudioPlatformThread", daemon=True)
        self._record_thread.start()

    def stop_recording(self) -> None:
        """Stops capturing microphone frames."""
        self._stop_event.set()
        self._is_recording = False

    def is_recording(self) -> bool:
        return self._is_recording

    def play_audio(self, audio_data: bytes, format: str = "wav") -> None:
        """Plays audio data through system audio device."""
        if not audio_data:
            return
        try:
            import io
            import winsound
            if format.lower() == "wav":
                winsound.PlaySound(audio_data, winsound.SND_MEMORY | winsound.SND_ASYNC)
            else:
                logger.debug("DesktopAudioPlatform: non-wav playback requested (%s)", format)
        except Exception as exc:
            logger.debug("DesktopAudioPlatform play_audio fallback: %s", exc)

    def stop_playback(self) -> None:
        """Stops winsound playback if active."""
        try:
            import winsound
            winsound.PlaySound(None, winsound.SND_PURGE)
        except Exception:
            pass
