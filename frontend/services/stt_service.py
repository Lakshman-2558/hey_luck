"""Speech-to-text service with adaptive turn detection & noise floor calibration (Phase 3).

Optimized for fast/slow English, Telugu, Hindi, code-switching, and natural pauses.
Prevents early cut-offs using dynamic energy thresholding and adaptive sentence completion.
"""

from __future__ import annotations

import threading
import time

import speech_recognition as sr

from backend.core.config import get_settings
from backend.core.logging import get_logger
from frontend.services.language import AUTO_STT_LANGUAGES

logger = get_logger(__name__)

# Conjunctions and open-ended words indicating an incomplete spoken thought
INCOMPLETE_CLAUSE_ENDINGS = (
    "and", "or", "but", "because", "so", "that", "to", "with", "is", "are",
    "was", "were", "am", "in", "on", "at", "for", "if", "when", "while", "where",
)


class STTServiceError(Exception):
    """Raised when listening or recognition fails."""


class STTService:
    """Capture microphone audio with adaptive turn detection and noise floor tracking."""

    def __init__(
        self,
        *,
        energy_threshold: int = 200,
        pause_threshold: float = 0.85,  # 0.85s requires sustained silence before ending turn
        non_speaking_duration: float = 0.50,  # 0.50s allows natural mid-sentence pauses
        phrase_time_limit: float = 30.0,
        listen_timeout: float = 10.0,
        language: str | None = None,
        auto_initialize: bool = True,
    ) -> None:
        settings = get_settings()
        self._recognizer = sr.Recognizer()
        self._recognizer.pause_threshold = pause_threshold
        self._recognizer.non_speaking_duration = non_speaking_duration
        self._recognizer.phrase_threshold = 0.15  # Fast 0.15s speech start detection
        self._recognizer.dynamic_energy_threshold = True  # Dynamically adapt to room noise
        self._recognizer.dynamic_energy_adjustment_damping = 0.15
        self._recognizer.dynamic_energy_ratio = 1.4
        self._recognizer.energy_threshold = energy_threshold
        self._phrase_time_limit = phrase_time_limit
        self._listen_timeout = listen_timeout
        self._language = (language or settings.stt_language or "auto").strip()

        self._microphone: sr.Microphone | None = None
        self._calibrated = False
        self._init_lock = threading.Lock()
        self._init_error: str | None = None

        if auto_initialize:
            threading.Thread(target=self.initialize_resources, daemon=True).start()

    def initialize_resources(self) -> bool:
        """Pre-initialize PyAudio handles & calibrate ambient noise floor at app startup."""
        with self._init_lock:
            if self._calibrated and self._microphone is not None:
                return True

            t0 = time.perf_counter()
            logger.info("Pre-warming microphone hardware & STT resources at app startup...")

            try:
                if self._microphone is None:
                    self._microphone = sr.Microphone()

                with self._microphone as source:
                    self._recognizer.adjust_for_ambient_noise(source, duration=0.25)
                    self._recognizer.energy_threshold = max(
                        120,
                        int(self._recognizer.energy_threshold * 0.9),
                    )

                self._calibrated = True
                self._init_error = None
                t1 = time.perf_counter()
                logger.info("Microphone resources pre-warmed successfully in %.4fs.", t1 - t0)
                return True
            except OSError as exc:
                self._init_error = (
                    "Microphone unavailable. Check Windows privacy settings "
                    "and verify a recording device is connected."
                )
                logger.warning("Microphone hardware initialization failed: %s", exc)
                return False
            except Exception as exc:
                self._init_error = f"Audio hardware initialization error: {exc}"
                logger.warning("Unexpected microphone initialization error: %s", exc)
                return False

    def listen_once(
        self,
        audio_input: Any | None = None,
        vad: Any | None = None,
        is_barge_in: bool = False,
    ) -> str:
        """Instantly capture speech using pre-warmed microphone handles or continuous AudioInput stream."""
        if audio_input is not None:
            for _ in range(10):
                if getattr(audio_input, "is_listening", False):
                    return self.listen_from_audio_input(
                        audio_input,
                        vad=vad,
                        timeout=self._listen_timeout,
                        is_barge_in=is_barge_in,
                    )
                time.sleep(0.05)

        t_click = time.perf_counter()

        if not self._calibrated or self._microphone is None:
            success = self.initialize_resources()
            if not success:
                raise STTServiceError(
                    self._init_error or "Microphone initialization failed. Check device permissions."
                )

        assert self._microphone is not None

        try:
            with self._microphone as source:
                t_mic_ready = time.perf_counter()
                logger.info("Listen click -> Microphone ready delay: %.4fs", t_mic_ready - t_click)

                audio = self._recognizer.listen(
                    source,
                    timeout=self._listen_timeout,
                    phrase_time_limit=self._phrase_time_limit,
                )
        except sr.WaitTimeoutError as exc:
            raise STTServiceError(
                "Didn't hear anything. Click Listen and start speaking within a few seconds."
            ) from exc
        except OSError as exc:
            self._calibrated = False
            raise STTServiceError(
                "Microphone disconnected or unavailable. Reconnect device and try again."
            ) from exc
        except Exception as exc:  # noqa: BLE001
            raise STTServiceError(f"Failed to capture audio: {exc}") from exc

        t_rec_start = time.perf_counter()
        text = self._recognize_text(audio)

        # Adaptive Clause Continuation: If speech ends with an open-ended conjunction/clause, listen briefly for continuation
        words = text.strip().split()
        if words and words[-1].lower() in INCOMPLETE_CLAUSE_ENDINGS:
            logger.info("Detected open clause ending '%s'. Capturing continuation chunk...", words[-1])
            try:
                with self._microphone as source:
                    extra_audio = self._recognizer.listen(
                        source,
                        timeout=3.0,
                        phrase_time_limit=15.0,
                    )
                    extra_text = self._recognize_text(extra_audio)
                    if extra_text.strip():
                        text = f"{text.strip()} {extra_text.strip()}"
                        logger.info("Concatenated continuous phrase transcript: %s", text)
            except Exception as exc:
                logger.debug("Clause continuation timeout or finished: %s", exc)

        t_rec_end = time.perf_counter()
        logger.info(
            "STT recognition latency: %.4fs (Total Turn Capture: %.4fs)",
            t_rec_end - t_rec_start,
            t_rec_end - t_click,
        )

        cleaned = (text or "").strip()
        if not cleaned:
            raise STTServiceError("Recognized empty speech.")

        return cleaned

    def listen_from_audio_input(
        self,
        audio_input: Any,
        vad: Any | None = None,
        timeout: float = 10.0,
        phrase_time_limit: float = 30.0,
        is_barge_in: bool = False,
    ) -> str:
        """Capture speech directly from full-duplex AudioInput PCM stream without PyAudio device locking."""
        from collections import deque
        from backend.voice.vad import VoiceActivityDetector

        t0 = time.perf_counter()

        # If barge-in occurred, preserve recent buffered frames for speech onset.
        # Otherwise, flush residual frames from previous speaker output.
        buffered_frames: list[bytes] = []
        if is_barge_in and hasattr(audio_input, "drain_recent"):
            buffered_frames = audio_input.drain_recent(max_frames=15)
        elif hasattr(audio_input, "clear_queue"):
            audio_input.clear_queue()

        # Dedicated VAD detector for this turn to prevent thread race on debouncing counters
        base_thresh = getattr(vad, "_base_threshold", 38.0) if vad else 38.0
        leak_mult = getattr(vad, "_leakage_multiplier", 3.5) if vad else 3.5
        detector = VoiceActivityDetector(base_threshold=base_thresh, leakage_multiplier=leak_mult)
        if vad and hasattr(vad, "noise_floor"):
            detector._noise_floor = vad.noise_floor
            detector._onset_threshold = max(detector._base_threshold, detector._noise_floor * 1.8 + 15.0)
            detector._offset_threshold = max(detector._base_threshold * 0.60, detector._noise_floor * 1.2 + 8.0)

        logger.info("[STT] start (timeout=%.1fs, onset=%.1f, noise_floor=%.1f, barge_in=%s)", timeout, detector._onset_threshold, detector.noise_floor, is_barge_in)

        pre_speech_ring: deque[bytes] = deque(maxlen=10)  # ~300ms pre-speech PCM buffer
        speech_frames: list[bytes] = []
        in_speech = False
        silence_frame_count = 0
        min_silence_to_stop = 18  # ~540ms of sustained silence after speaking to end turn

        start_time = time.perf_counter()
        speech_start_time: float | None = None

        # Seed pre-speech ring and detect if barge-in speech is already in progress
        for b_frame in buffered_frames:
            speech_detected = detector.is_speech(b_frame)
            if not in_speech:
                pre_speech_ring.append(b_frame)
                if speech_detected:
                    in_speech = True
                    silence_frame_count = 0
                    speech_start_time = time.perf_counter()
                    speech_frames.extend(pre_speech_ring)
                    logger.info("[VAD] speech=True (STT captured speech onset from buffered frames)")
            else:
                speech_frames.append(b_frame)
                if speech_detected:
                    silence_frame_count = 0
                else:
                    silence_frame_count += 1

        while True:
            now = time.perf_counter()
            if not in_speech and (now - start_time > timeout):
                logger.info("[STT] finished (timeout: didn't hear anything)")
                raise STTServiceError("Didn't hear anything.")
            if in_speech and speech_start_time and (now - speech_start_time > phrase_time_limit):
                break

            frame = audio_input.read_frame(timeout=0.1)
            if not frame:
                continue

            speech_detected = detector.is_speech(frame)

            if not in_speech:
                pre_speech_ring.append(frame)
                if speech_detected:
                    in_speech = True
                    silence_frame_count = 0
                    speech_start_time = time.perf_counter()
                    speech_frames.extend(pre_speech_ring)
                    logger.info("[VAD] speech=True (STT captured speech onset from AudioInput)")
            else:
                speech_frames.append(frame)
                if speech_detected:
                    silence_frame_count = 0
                else:
                    silence_frame_count += 1
                    if silence_frame_count >= min_silence_to_stop:
                        logger.info("[VAD] speech=False (STT detected speech end, silence_frames=%d)", silence_frame_count)
                        break

        if not speech_frames or len(speech_frames) < 6:
            logger.info("[STT] finished (empty speech, frames=%d)", len(speech_frames))
            raise STTServiceError("Recognized empty speech.")

        raw_pcm = b"".join(speech_frames)
        audio_data = sr.AudioData(raw_pcm, 16000, 2)

        t_rec_start = time.perf_counter()
        text = self._recognize_text(audio_data)
        t_rec_end = time.perf_counter()

        logger.info("[STT] end (text='%s', rec_latency=%.4fs, total=%.4fs)", text, t_rec_end - t_rec_start, t_rec_end - t0)

        cleaned = (text or "").strip()
        if not cleaned:
            raise STTServiceError("Recognized empty speech.")

        logger.info("[STT] utterance complete ('%s')", cleaned)
        logger.info("[STT] returned to engine")
        return cleaned

    def _recognize_text(self, audio: sr.AudioData) -> str:
        """Recognize audio via fast primary pass or fallback auto-multilingual pass."""
        try:
            if self._language.lower() == "auto":
                text, used_lang = self._recognize_fast_auto(audio)
                logger.info("STT fast picked lang=%s", used_lang)
                return text
            return self._recognizer.recognize_google(audio, language=self._language)
        except sr.UnknownValueError as exc:
            raise STTServiceError(
                "Could not understand audio. Speak clearly in Telugu, English, or Hindi."
            ) from exc
        except sr.RequestError as exc:
            raise STTServiceError(
                "Speech recognition service unavailable. Check your internet connection."
            ) from exc

    def _recognize_fast_auto(self, audio: sr.AudioData) -> tuple[str, str]:
        """Multilingual auto recognition accurately identifying Telugu, Hindi, and English without dropping native script."""
        from frontend.services.language import detect_lang_from_text

        candidates: list[tuple[str, str, float, bool]] = []

        # 1. Check en-IN
        en_text, en_score = "", -1.0
        try:
            res_en = self._recognizer.recognize_google(audio, language="en-IN", show_all=True)
            en_text, en_score = _best_alternative(res_en)
            if en_text:
                candidates.append((en_text, "en-IN", en_score, False))
        except Exception:
            pass

        # 2. Check te-IN (Telugu)
        try:
            res_te = self._recognizer.recognize_google(audio, language="te-IN", show_all=True)
            te_text, te_score = _best_alternative(res_te)
            if te_text:
                has_te = detect_lang_from_text(te_text) == "te"
                candidates.append((te_text, "te-IN", te_score, has_te))
        except Exception:
            pass

        # If Telugu script is detected with reasonable score, return Telugu directly!
        for text, lang, score, has_native in candidates:
            if has_native and score >= 0.35:
                return text, lang

        # If clear English was spoken with high confidence, return English
        if en_text and en_score >= 0.75:
            return en_text, "en-IN"

        # 3. Check other languages in AUTO_STT_LANGUAGES (hi-IN, ta-IN)
        for lang in ("hi-IN", "ta-IN"):
            try:
                res = self._recognizer.recognize_google(audio, language=lang, show_all=True)
                t, s = _best_alternative(res)
                if t:
                    has_native = detect_lang_from_text(t) != "en"
                    candidates.append((t, lang, s, has_native))
            except Exception:
                continue

        # Sort candidates: prioritize native script first, then confidence score
        if candidates:
            candidates.sort(key=lambda c: (1 if c[3] else 0, c[2]), reverse=True)
            return candidates[0][0], candidates[0][1]

        if en_text:
            return en_text, "en-IN"

        fallback_text = self._recognizer.recognize_google(audio, language="en-IN")
        return fallback_text, "en-IN"


def _best_alternative(result: object) -> tuple[str, float]:
    """Parse SpeechRecognition show_all payload into text + confidence."""
    if not result:
        return "", -1.0
    if isinstance(result, str):
        return result.strip(), 0.0
    if not isinstance(result, dict):
        return "", -1.0

    alternatives = result.get("alternative") or []
    if not alternatives:
        return "", -1.0

    top = alternatives[0]
    text = (top.get("transcript") or "").strip()
    conf = top.get("confidence")
    score = float(conf) if conf is not None else 0.85
    return text, score
