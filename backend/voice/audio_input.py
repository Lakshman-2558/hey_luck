"""Full-Duplex Audio Input stream capture (Phase 3 & Phase 9 Security Integration).

Runs a dedicated background microphone thread capturing continuous audio frames
without closing during speaker playback. Enforces immediate BLACKOUT shutdown
and zero unauthorized audio retention.
"""

from __future__ import annotations

import queue
import threading
import time
from typing import Callable

import speech_recognition as sr

from backend.core.logging import get_logger
from backend.security.manager import get_security_manager
from backend.security.types import PrivacyBlackoutError, PrivacyMode
from backend.voice.audio_lifecycle import get_audio_lifecycle_manager

logger = get_logger(__name__)


class AudioInput:
    """Manages full-duplex background microphone sampling thread with privacy enforcement."""

    def __init__(self, sample_rate: int = 16000, frame_duration_ms: int = 30) -> None:
        self._sample_rate = sample_rate
        self._frame_duration_ms = frame_duration_ms
        self._frame_bytes = int(sample_rate * (frame_duration_ms / 1000.0) * 2)  # 16-bit PCM
        self._audio_queue: queue.Queue[bytes] = queue.Queue(maxsize=100)
        self._is_listening = False
        self._cancel_event = threading.Event()
        self._ready_event = threading.Event()
        self._lock = threading.Lock()
        self._worker_thread: threading.Thread | None = None
        self._microphone: sr.Microphone | None = None
        self._lifecycle = get_audio_lifecycle_manager()
        self._consumer_id = f"audio_input_{id(self)}"
        self._lifecycle.register_consumer(self._consumer_id)

        # Subscribe to central privacy mode changes
        try:
            get_security_manager().subscribe_privacy_mode_change(self._on_privacy_mode_change)
        except Exception as exc:
            logger.debug("Failed subscribing AudioInput to SecurityManager: %s", exc)

    @property
    def is_listening(self) -> bool:
        """Return True if background microphone stream is active."""
        with self._lock:
            return self._is_listening

    @property
    def is_microphone_active(self) -> bool:
        """Observable hardware state indicating whether microphone capture is active."""
        with self._lock:
            return self._is_listening

    def _on_privacy_mode_change(self, mode: PrivacyMode) -> None:
        """Handle global privacy mode transitions. BLACKOUT immediately halts capture."""
        if mode == PrivacyMode.BLACKOUT:
            logger.warning("[MIC] BLACKOUT activated: terminating microphone capture immediately.")
            self.stop_listening()
            self.clear_queue()
            try:
                get_security_manager().voice_privacy.set_microphone_active(False)
            except Exception:
                pass

    def start_listening(self, callback: Callable[[bytes], None] | None = None) -> None:
        """Start non-blocking full-duplex background microphone capture thread."""
        sec_mgr = get_security_manager()
        if sec_mgr.is_blackout:
            logger.warning("[MIC] start_listening rejected: BLACKOUT mode is active.")
            raise PrivacyBlackoutError("Microphone capture is strictly prohibited in BLACKOUT mode.")

        with self._lock:
            if self._is_listening:
                return
            self._cancel_event.clear()
            self._ready_event.clear()
            self._is_listening = True
            self._worker_thread = threading.Thread(
                target=self._capture_loop,
                args=(callback,),
                daemon=True,
            )
            self._worker_thread.start()
            logger.info("AudioInput full-duplex background capture thread started.")
            logger.info("[MIC] thread_alive=%s", self._worker_thread.is_alive())

        try:
            sec_mgr.voice_privacy.set_microphone_active(True)
        except Exception:
            pass

    def stop_listening(self) -> None:
        """Stop background microphone capture thread safely and clear pending frames."""
        self._ready_event.clear()
        self._cancel_event.set()
        worker: threading.Thread | None = None
        with self._lock:
            worker = self._worker_thread
            if not self._is_listening and worker is None:
                return
            self._is_listening = False
            logger.info("AudioInput capture thread stopping...")
            logger.info("[MIC] device_open=False thread_alive=stopping")

        if worker is not None and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=1.5)
        self.clear_queue()
        try:
            get_security_manager().voice_privacy.set_microphone_active(False)
        except Exception:
            pass

    def close(self) -> None:
        """Release all audio lifecycle resources owned by this AudioInput instance."""
        self.stop_listening()
        mic = self._microphone
        self._microphone = None
        self._lifecycle.release_microphone(mic)
        self._lifecycle.unregister_consumer(self._consumer_id)

    def wait_ready(self, timeout: float = 0.5) -> bool:
        """Wait until the microphone device stream is successfully opened and capturing."""
        return self._ready_event.wait(timeout=timeout)

    def read_frame(self, timeout: float = 0.2) -> bytes | None:
        """Read next PCM audio frame from buffer queue."""
        try:
            return self._audio_queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def clear_queue(self) -> None:
        """Clear all pending PCM frames from the buffer queue."""
        with self._audio_queue.mutex:
            self._audio_queue.queue.clear()

    def drain_recent(self, max_frames: int = 15) -> list[bytes]:
        """Drain frames from buffer queue, preserving up to max_frames most recent frames."""
        frames: list[bytes] = []
        with self._audio_queue.mutex:
            while self._audio_queue.queue:
                frames.append(self._audio_queue.queue.popleft())
        return frames[-max_frames:]

    def _capture_loop(self, callback: Callable[[bytes], None] | None = None) -> None:
        """Background thread loop capturing continuous mic frames concurrently."""
        while not self._cancel_event.is_set():
            # Verify not in BLACKOUT
            if get_security_manager().is_blackout:
                logger.warning("[MIC] BLACKOUT detected in capture loop; aborting.")
                break

            try:
                mic = self._lifecycle.create_microphone(sample_rate=self._sample_rate)
                self._microphone = mic
                with self._lifecycle.open_microphone(mic) as source:
                    logger.info("AudioInput: Microphone stream opened for full-duplex capture.")
                    logger.info("[MIC] device_open=True (sample_rate=%d)", self._sample_rate)
                    with self._lock:
                        if not self._cancel_event.is_set():
                            self._is_listening = True
                            self._ready_event.set()
                    try:
                        get_security_manager().voice_privacy.set_microphone_active(True)
                    except Exception:
                        pass

                    frame_count = 0
                    while not self._cancel_event.is_set():
                        if get_security_manager().is_blackout:
                            logger.warning("[MIC] BLACKOUT triggered during active capture; stopping loop.")
                            break

                        try:
                            # Capture raw audio frame
                            audio_data = source.stream.read(self._frame_bytes // 2)
                            if audio_data:
                                frame_count += 1
                                if frame_count % 50 == 0:
                                    logger.info("[MIC] frame_received (count=%d, queue_size=%d)", frame_count, self._audio_queue.qsize())
                                if self._audio_queue.full():
                                    try:
                                        self._audio_queue.get_nowait()
                                    except queue.Empty:
                                        pass
                                self._audio_queue.put(audio_data)
                                if callback:
                                    callback(audio_data)
                        except Exception as exc:
                            logger.debug("[MIC] Audio frame read exception: %s", exc)
                            self._cancel_event.wait(timeout=0.01)
            except Exception as exc:
                self._ready_event.clear()
                if not self._cancel_event.is_set():
                    logger.warning("[MIC] device_open=False AudioInput microphone stream interrupted: %s. Reconnecting in 0.5s...", exc)
                    self._cancel_event.wait(timeout=0.5)

        with self._lock:
            self._is_listening = False
        try:
            get_security_manager().voice_privacy.set_microphone_active(False)
        except Exception:
            pass
        logger.info("[MIC] device_open=False thread_alive=False AudioInput background capture thread stopped.")
