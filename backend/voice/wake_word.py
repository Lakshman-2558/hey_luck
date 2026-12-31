"""Wake Word Detector & Keyword Spotting (KWS) for 'Hey Luck' (Phase 3 - Lesson 3).

Provides:
1. WakeWordDetector — text/phonetic keyword spotting on STT transcripts.
2. OpenWakeWordWorker — lightweight offline always-on audio wake-word worker
   using openWakeWord + sounddevice (16kHz mono, 1280-sample / 80ms chunks).
   No audio leaves the PC until the wake word crosses threshold.
"""

from __future__ import annotations

import os
import queue
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, NamedTuple

from backend.core.config import PROJECT_ROOT, get_settings
from backend.core.logging import get_logger
from backend.security import PrivacyBlackoutError, get_security_manager

logger = get_logger(__name__)

# Offline openWakeWord audio framing (16kHz mono, 80ms chunks)
OWW_SAMPLE_RATE = 16000
OWW_CHANNELS = 1
OWW_CHUNK_SAMPLES = 1280
DEFAULT_OWW_MODEL_FALLBACK = "hey_jarvis"
DEFAULT_OWW_CUSTOM_MODEL_PATHS = (
    PROJECT_ROOT / "data" / "models" / "hey_luck.onnx",
    Path(__file__).resolve().parent / "models" / "hey_luck.onnx",
)

# Primary wake word variations and common phonetic / multilingual STT near-matches
WAKE_WORD_PATTERNS = (
    r"\bhey[\s,.\-!?]*luck\b",
    r"\bhi[\s,.\-!?]*luck\b",
    r"\bhello[\s,.\-!?]*luck\b",
    r"\bhay[\s,.\-!?]*luck\b",
    r"\bhe[\s,.\-!?]*luck\b",
    r"\ba[\s,.\-!?]*luck\b",
    r"\bok(?:ay)?[\s,.\-!?]*luck\b",
    r"\bhey[\s,.\-!?]*look\b",
    r"\bhey[\s,.\-!?]*luke\b",
    r"\bhey[\s,.\-!?]*lak(?:h)?\b",
    r"\bhey[\s,.\-!?]*lock\b",
    r"\bhey[\s,.\-!?]*lug\b",
    r"హే[\s,.\-!?]*లక్",
    r"హే[\s,.\-!?]*లాక్",
    r"हे[\s,.\-!?]*ल[कख]",
)

SLEEP_COMMAND_PATTERNS = (
    r"^(?:hey[\s,.\-!?]*luck[,\s]+)?(?:go\s+to\s+sleep|sleep\s+mode|stop\s+listening|stand\s*by|pause\s+listening)$",
    r"^bye\s+(?:hey\s+)?luck$",
)


class WakeWordResult(NamedTuple):
    """Result of wake word detection analysis."""

    detected: bool
    wake_phrase: str
    remaining_command: str


class WakeWordDetector:
    """Local Keyword Spotter analyzing text/phonetic streams for 'Hey Luck'."""

    def __init__(self, wake_word: str = "Hey Luck") -> None:
        self._wake_word = wake_word.strip().lower()
        self._patterns = [re.compile(p, re.IGNORECASE) for p in WAKE_WORD_PATTERNS]
        self._sleep_patterns = [re.compile(p, re.IGNORECASE) for p in SLEEP_COMMAND_PATTERNS]

    def is_sleep_command(self, transcript: str) -> bool:
        """Return True if transcript asks Hey Luck to return to wake-word standby."""
        cleaned = (transcript or "").strip(" ,.!?")
        if not cleaned:
            return False
        return any(p.match(cleaned) for p in self._sleep_patterns)

    def detect(self, transcript: str) -> WakeWordResult:
        """Analyze transcript for 'Hey Luck' wake word.

        Returns WakeWordResult indicating if detected, matched phrase, and any remaining command text.
        Example: "Hey Luck, what is FastAPI?" -> detected=True, command="what is FastAPI?"
        """
        cleaned = (transcript or "").strip()
        if not cleaned:
            return WakeWordResult(detected=False, wake_phrase="", remaining_command="")

        for pattern in self._patterns:
            match = pattern.search(cleaned)
            if match:
                matched_phrase = match.group(0)
                # Extract text after the wake word if user spoke wake word + command in single turn
                remaining = cleaned[match.end() :].strip(" ,.!?")
                logger.info(
                    "Wake word detected! Phrase='%s', Remaining command='%s'",
                    matched_phrase,
                    remaining,
                )
                return WakeWordResult(
                    detected=True,
                    wake_phrase=matched_phrase,
                    remaining_command=remaining,
                )

        return WakeWordResult(detected=False, wake_phrase="", remaining_command="")


def resolve_wake_word_model(model_path: str | None = None) -> tuple[list[str], bool]:
    """Resolve custom ONNX model path from arg/env/default paths, or fall back to built-in model.

    Returns (wakeword_models, is_custom_model).
    """
    settings = get_settings()
    explicit = (
        model_path
        if model_path is not None
        else os.getenv("WAKE_WORD_MODEL_PATH") or getattr(settings, "wake_word_model_path", "")
    ).strip()

    if explicit:
        candidate = Path(explicit).expanduser()
        if not candidate.is_absolute():
            candidate = (PROJECT_ROOT / candidate).resolve()
        if candidate.is_file():
            return [str(candidate)], True
        logger.warning(
            "[WAKE] WAKE_WORD_MODEL_PATH '%s' not found; falling back to built-in model '%s'.",
            explicit,
            DEFAULT_OWW_MODEL_FALLBACK,
        )

    for default_path in DEFAULT_OWW_CUSTOM_MODEL_PATHS:
        if default_path.is_file():
            return [str(default_path)], True

    return [DEFAULT_OWW_MODEL_FALLBACK], False


def _load_openwakeword_model(model_names: list[str], *, is_custom: bool) -> Any:
    """Instantiate an openWakeWord Model using custom ONNX path or bundled fallback."""
    from openwakeword.model import Model  # type: ignore[import-not-found]

    if is_custom:
        return Model(wakeword_models=model_names, inference_framework="onnx")

    try:
        return Model(wakeword_models=model_names, inference_framework="onnx")
    except Exception as exc:
        logger.info(
            "[WAKE] Built-in model %s with onnx framework unavailable (%s); trying default openWakeWord models.",
            model_names,
            exc,
        )
        return Model()


class OpenWakeWordWorker:
    """Offline always-on wake-word detector using openWakeWord + sounddevice.

    Captures temporary 16kHz mono int16 chunks (1280 samples / 80ms) purely in memory.
    Never writes raw audio to disk and respects BLACKOUT privacy mode.
    """

    def __init__(
        self,
        *,
        on_detected: Callable[[str, float], None],
        model_path: str | None = None,
        threshold: float | None = None,
        cooldown_sec: float | None = None,
        sample_rate: int = OWW_SAMPLE_RATE,
        chunk_samples: int = OWW_CHUNK_SAMPLES,
        model: Any | None = None,
    ) -> None:
        settings = get_settings()
        raw_threshold = (
            threshold
            if threshold is not None
            else float(
                os.getenv("WAKE_WORD_THRESHOLD")
                or getattr(settings, "wake_word_threshold", 0.5)
            )
        )
        raw_cooldown = (
            cooldown_sec
            if cooldown_sec is not None
            else float(
                os.getenv("WAKE_WORD_COOLDOWN_SEC")
                or getattr(settings, "wake_word_cooldown_sec", 2.0)
            )
        )

        self._on_detected = on_detected
        self._model_path = model_path
        self._threshold = max(0.01, min(1.0, float(raw_threshold)))
        self._cooldown_sec = max(0.2, float(raw_cooldown))
        self._sample_rate = int(sample_rate)
        self._chunk_samples = int(chunk_samples)

        self._model: Any | None = model
        self._active_model_names: list[str] = []
        self._using_custom_model: bool = False
        self._last_trigger_ts: float = 0.0
        self._last_error: str | None = None

        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._audio_queue: queue.Queue[Any] = queue.Queue(maxsize=32)
        self._thread: threading.Thread | None = None
        self._stream: Any | None = None

    @property
    def is_running(self) -> bool:
        with self._lock:
            return (
                self._thread is not None
                and self._thread.is_alive()
                and not self._stop_event.is_set()
            )

    @property
    def threshold(self) -> float:
        return self._threshold

    @property
    def cooldown_sec(self) -> float:
        return self._cooldown_sec

    @property
    def active_model_names(self) -> list[str]:
        return list(self._active_model_names)

    @property
    def using_custom_model(self) -> bool:
        return self._using_custom_model

    @property
    def last_error(self) -> str | None:
        return self._last_error

    def _enqueue_frame(self, indata: Any) -> None:
        """Non-blocking callback helper: keep only recent in-memory frames."""
        try:
            frame = indata[:, 0].copy() if getattr(indata, "ndim", 1) > 1 else indata.copy()
        except Exception:
            frame = indata
        if self._audio_queue.full():
            try:
                self._audio_queue.get_nowait()
            except queue.Empty:
                pass
        try:
            self._audio_queue.put_nowait(frame)
        except queue.Full:
            pass

    def process_audio_chunk(self, chunk: Any) -> tuple[bool, str, float]:
        """Run openWakeWord prediction on one 1280-sample chunk with cooldown debounce.

        Returns (triggered, model_name, confidence).
        """
        if self._model is None:
            return False, "", 0.0

        prediction = self._model.predict(chunk)
        if not isinstance(prediction, dict) or not prediction:
            return False, "", 0.0

        best_name, best_score_raw = max(prediction.items(), key=lambda kv: float(kv[1]))
        best_score = float(best_score_raw)
        if best_score < self._threshold:
            return False, str(best_name), best_score

        now = time.monotonic()
        with self._lock:
            if self._last_trigger_ts > 0 and (now - self._last_trigger_ts) < self._cooldown_sec:
                return False, str(best_name), best_score
            self._last_trigger_ts = now

        if hasattr(self._model, "reset"):
            try:
                self._model.reset()
            except Exception:
                pass

        logger.info(
            "[WAKE] Offline openWakeWord triggered! model='%s', confidence=%.3f (threshold=%.2f)",
            best_name,
            best_score,
            self._threshold,
        )
        try:
            self._on_detected(str(best_name), best_score)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[WAKE] Wake-word callback error: %s", exc)
        return True, str(best_name), best_score

    def start(self) -> bool:
        """Start background offline microphone monitoring. Returns True if running."""
        if get_security_manager().is_blackout:
            raise PrivacyBlackoutError("Offline wake-word capture is prohibited in BLACKOUT mode.")

        with self._lock:
            if self.is_running:
                return True
            self._last_error = None
            self._stop_event.clear()

            try:
                import sounddevice as sd  # type: ignore[import-not-found]
            except Exception as exc:
                self._last_error = f"sounddevice unavailable: {exc}"
                logger.info(
                    "[WAKE] Offline openWakeWord unavailable (%s); using STT wake-word fallback.",
                    exc,
                )
                return False

            if self._model is None:
                model_names, is_custom = resolve_wake_word_model(self._model_path)
                try:
                    self._model = _load_openwakeword_model(model_names, is_custom=is_custom)
                    self._active_model_names = model_names
                    self._using_custom_model = is_custom
                    if not is_custom:
                        logger.info(
                            "[WAKE] Custom 'hey_luck.onnx' not found; using built-in openWakeWord model %s (threshold=%.2f, cooldown=%.1fs).",
                            model_names,
                            self._threshold,
                            self._cooldown_sec,
                        )
                    else:
                        logger.info(
                            "[WAKE] Loaded custom openWakeWord model %s (threshold=%.2f, cooldown=%.1fs).",
                            model_names,
                            self._threshold,
                            self._cooldown_sec,
                        )
                except Exception as exc:
                    self._last_error = f"openwakeword unavailable: {exc}"
                    logger.info(
                        "[WAKE] Offline openWakeWord model load failed (%s); using STT wake-word fallback.",
                        exc,
                    )
                    return False

            # Drain any stale buffered chunks before starting
            while not self._audio_queue.empty():
                try:
                    self._audio_queue.get_nowait()
                except queue.Empty:
                    break

            def _audio_cb(indata: Any, _frames: int, _time_info: Any, status: Any) -> None:
                if status:
                    logger.debug("[WAKE] Audio input status: %s", status)
                if not self._stop_event.is_set():
                    self._enqueue_frame(indata)

            try:
                stream = sd.InputStream(
                    samplerate=self._sample_rate,
                    channels=OWW_CHANNELS,
                    dtype="int16",
                    blocksize=self._chunk_samples,
                    callback=_audio_cb,
                )
                stream.start()
                self._stream = stream
            except Exception as exc:
                self._last_error = f"Microphone stream error: {exc}"
                logger.warning("[WAKE] Could not open offline wake-word audio stream: %s", exc)
                self._stream = None
                return False

            self._thread = threading.Thread(
                target=self._run_loop,
                daemon=True,
                name="OpenWakeWordWorker",
            )
            self._thread.start()
            return True

    def _run_loop(self) -> None:
        sec = get_security_manager()
        try:
            while not self._stop_event.is_set():
                if sec.is_blackout:
                    logger.info("[WAKE] BLACKOUT mode active; stopping offline wake-word worker.")
                    break
                try:
                    chunk = self._audio_queue.get(timeout=0.15)
                except queue.Empty:
                    continue
                try:
                    self.process_audio_chunk(chunk)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("[WAKE] openWakeWord chunk error: %s", exc)
        finally:
            self._close_stream()

    def _close_stream(self) -> None:
        with self._lock:
            stream = self._stream
            self._stream = None
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass

    def stop(self) -> None:
        """Stop background monitoring and release the microphone immediately."""
        self._stop_event.set()
        self._close_stream()
        with self._lock:
            thread = self._thread
            self._thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.5)
        # Clear any temporary audio chunks from memory
        while not self._audio_queue.empty():
            try:
                self._audio_queue.get_nowait()
            except queue.Empty:
                break
