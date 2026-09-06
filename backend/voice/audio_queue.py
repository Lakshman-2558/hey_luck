"""Thread-safe, state-aware Audio Playback Queue with Request ID isolation (Phase 3 - Lesson 2).

Prevents race conditions by rejecting late-arriving audio chunks from cancelled requests
and maintains formal PlaybackState transitions.
"""

from __future__ import annotations

import queue
import threading
from enum import Enum
from typing import Callable

from backend.core.logging import get_logger

logger = get_logger(__name__)


class PlaybackState(str, Enum):
    """Explicit playback state machine for audio output control."""

    IDLE = "IDLE"
    PLAYING = "PLAYING"
    INTERRUPTED = "INTERRUPTED"
    STOPPING = "STOPPING"
    CANCELLED = "CANCELLED"


class AudioPlaybackQueue:
    """Manages thread-safe audio chunk playback with Request ID isolation and Barge-in cancellation."""

    def __init__(self, output_sink: Callable[[bytes], None] | None = None) -> None:
        # Items are stored as tuples: (request_id, audio_chunk_bytes | None)
        self._queue: queue.Queue[tuple[int, bytes | None]] = queue.Queue()
        self._output_sink = output_sink or self._default_sink
        self._cancel_event = threading.Event()
        self._state: PlaybackState = PlaybackState.IDLE
        self._active_request_id: int = 0
        self._lock = threading.Lock()
        self._worker_thread: threading.Thread | None = None

    @property
    def state(self) -> PlaybackState:
        """Return the current active PlaybackState."""
        with self._lock:
            return self._state

    @property
    def active_request_id(self) -> int:
        """Return the currently active request ID."""
        with self._lock:
            return self._active_request_id

    @property
    def is_playing(self) -> bool:
        """Return True if queue state is PLAYING."""
        with self._lock:
            return self._state == PlaybackState.PLAYING

    def start_new_request(self) -> int:
        """Increment and return a new active request_id, clearing previous cancellation flags."""
        with self._lock:
            self._active_request_id += 1
            self._cancel_event.clear()
            self._state = PlaybackState.IDLE
            logger.info("Started new audio request ID: %s", self._active_request_id)
            return self._active_request_id

    def start(self) -> None:
        """Start the background audio playback worker thread if not running."""
        with self._lock:
            if self._worker_thread is None or not self._worker_thread.is_alive():
                self._worker_thread = threading.Thread(target=self._playback_loop, daemon=True)
                self._worker_thread.start()
                logger.info("AudioPlaybackQueue worker thread started.")

    def enqueue_chunk(self, audio_chunk: bytes, request_id: int | None = None) -> bool:
        """Add an audio byte chunk tied to a specific request_id to the queue."""
        if not audio_chunk:
            return False

        with self._lock:
            req_id = request_id if request_id is not None else self._active_request_id
            # Reject late chunks immediately if they belong to an old or cancelled request
            if req_id != self._active_request_id or self._cancel_event.is_set():
                logger.debug("Discarding late/cancelled audio chunk for request_id=%s (active=%s)", req_id, self._active_request_id)
                return False

        self.start()
        self._queue.put((req_id, audio_chunk))
        return True

    def interrupt(self) -> None:
        """Barge-in signal: Immediately stop current playback and flush all queued audio chunks."""
        with self._lock:
            logger.info("Interruption signal received for request_id=%s. Halting playback...", self._active_request_id)
            self._cancel_event.set()
            self._state = PlaybackState.INTERRUPTED

        # Flush queue items
        with self._queue.mutex:
            self._queue.queue.clear()

    def finish_stream(self, request_id: int | None = None) -> None:
        """Signal end of stream for a request."""
        with self._lock:
            req_id = request_id if request_id is not None else self._active_request_id
        self._queue.put((req_id, None))

    def _playback_loop(self) -> None:
        """Worker thread loop consuming audio chunks and guarding against late arrivals."""
        while True:
            try:
                item = self._queue.get(timeout=0.2)
            except queue.Empty:
                with self._lock:
                    if self._state == PlaybackState.PLAYING and not self._cancel_event.is_set():
                        self._state = PlaybackState.IDLE
                    elif self._cancel_event.is_set():
                        self._cancel_event.clear()
                        self._state = PlaybackState.CANCELLED
                continue

            req_id, chunk = item

            with self._lock:
                # Check for late chunk or cancellation flag
                if req_id != self._active_request_id or self._cancel_event.is_set():
                    logger.debug("Playback loop dropped stale chunk from request_id=%s", req_id)
                    self._state = PlaybackState.CANCELLED if self._cancel_event.is_set() else self._state
                    continue

                if chunk is None:
                    # Sentinel reached
                    self._state = PlaybackState.IDLE
                    continue

                self._state = PlaybackState.PLAYING

            try:
                self._output_sink(chunk)
            except Exception as exc:
                logger.exception("Error during audio sink chunk playback: %s", exc)
                with self._lock:
                    self._state = PlaybackState.STOPPING
            finally:
                with self._lock:
                    if self._cancel_event.is_set():
                        self._state = PlaybackState.CANCELLED
                    elif self._queue.empty():
                        self._state = PlaybackState.IDLE

    def _default_sink(self, audio_chunk: bytes) -> None:
        """Default fallback sink."""
        pass
