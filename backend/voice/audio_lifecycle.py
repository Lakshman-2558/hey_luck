"""Shared process-wide PortAudio/PyAudio lifecycle coordinator.

Prevents concurrent unsafe PortAudio initialization, device probing, stream
opening, and termination across multiple STTService instances and AudioInput
worker threads without using arbitrary sleeps or blocking UI threads.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Any, Iterator

from backend.core.logging import get_logger

logger = get_logger(__name__)


class AudioLifecycleManager:
    """Process-wide coordinator serializing PortAudio initialization and teardown."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._state_lock = threading.Lock()
        self._active_consumers: set[str] = set()

    @contextmanager
    def serialized_audio_io(self) -> Iterator[None]:
        """Acquire the process-wide lock only around PortAudio init/open/close calls."""
        self._lock.acquire()
        try:
            yield
        finally:
            self._lock.release()

    def register_consumer(self, owner_id: str) -> None:
        with self._state_lock:
            self._active_consumers.add(owner_id)

    def unregister_consumer(self, owner_id: str) -> None:
        with self._state_lock:
            self._active_consumers.discard(owner_id)

    @property
    def active_consumer_count(self) -> int:
        with self._state_lock:
            return len(self._active_consumers)

    def create_microphone(
        self,
        *,
        sample_rate: int | None = None,
        device_index: int | None = None,
    ) -> Any:
        """Create a SpeechRecognition Microphone instance safely under the global lock."""
        import speech_recognition as sr

        kwargs: dict[str, Any] = {}
        if sample_rate is not None:
            kwargs["sample_rate"] = sample_rate
        if device_index is not None:
            kwargs["device_index"] = device_index

        with self._lock:
            return sr.Microphone(**kwargs)

    @contextmanager
    def open_microphone(self, mic: Any) -> Iterator[Any]:
        """Serialize mic.__enter__() and mic.__exit__() while allowing concurrent stream reads."""
        with self._lock:
            source = mic.__enter__()
        try:
            yield source
        except BaseException as exc:
            with self._lock:
                try:
                    mic.__exit__(type(exc), exc, exc.__traceback__)
                except Exception as close_exc:
                    logger.debug("Error during serialized microphone close: %s", close_exc)
            raise
        else:
            with self._lock:
                mic.__exit__(None, None, None)

    def release_microphone(self, mic: Any | None) -> None:
        """Safely close any dangling PyAudio handle referenced by ``mic``."""
        if mic is None:
            return
        with self._lock:
            try:
                stream = getattr(mic, "stream", None)
                if stream is not None and hasattr(stream, "close"):
                    try:
                        stream.close()
                    except Exception:
                        pass
                audio = getattr(mic, "audio", None)
                if audio is not None and hasattr(audio, "terminate"):
                    try:
                        audio.terminate()
                    except Exception:
                        pass
            except Exception as exc:
                logger.debug("Safe microphone release notice: %s", exc)


_global_audio_lifecycle = AudioLifecycleManager()


def get_audio_lifecycle_manager() -> AudioLifecycleManager:
    """Return the process-wide AudioLifecycleManager singleton."""
    return _global_audio_lifecycle
