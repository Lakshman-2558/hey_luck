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
from backend.voice.audio_lifecycle import get_audio_lifecycle_manager
from frontend.services.language import AUTO_STT_LANGUAGES, normalize_spoken_transcript

logger = get_logger(__name__)

# Conjunctions and open-ended words indicating an incomplete spoken thought
INCOMPLETE_CLAUSE_ENDINGS = (
    "and", "or", "but", "because", "so", "that", "to", "with", "is", "are",
    "was", "were", "am", "in", "on", "at", "for", "if", "when", "while", "where",
)


class STTServiceError(Exception):
    """Raised when listening or recognition fails."""


class STTServiceCancelled(STTServiceError):
    """Raised when listening is cancelled explicitly by user (e.g. mic sleep)."""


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

        self._last_detected_language: str | None = None
        self._last_confidence: float = 0.0

        self._microphone: sr.Microphone | None = None
        self._calibrated = False
        self._init_lock = threading.Lock()
        self._init_error: str | None = None
        self._cancel_event = threading.Event()
        self._shutting_down = False
        self._lifecycle = get_audio_lifecycle_manager()
        self._consumer_id = f"stt_{id(self)}"
        self._lifecycle.register_consumer(self._consumer_id)
        self._init_thread: threading.Thread | None = None

        if auto_initialize:
            self._init_thread = threading.Thread(target=self.initialize_resources, daemon=True)
            self._init_thread.start()

    def shutdown(self) -> None:
        """Safely cancel capture, release microphone handles, and mark STT shut down."""
        self._shutting_down = True
        self._cancel_event.set()
        if self._init_thread and self._init_thread.is_alive() and self._init_thread is not threading.current_thread():
            self._init_thread.join(timeout=1.5)
        with self._init_lock:
            mic = self._microphone
            self._microphone = None
            self._calibrated = False
        self._lifecycle.release_microphone(mic)
        self._lifecycle.unregister_consumer(self._consumer_id)
        logger.info("[STT] Audio resources released safely.")

    close = shutdown

    def cancel(self) -> None:
        """Signal ongoing listening operation to abort immediately."""
        self._cancel_event.set()
        logger.info("[STT] listening cancelled via cancel()")

    def reset_cancel(self) -> None:
        """Clear cancellation event before starting a new listening turn."""
        self._cancel_event.clear()

    @property
    def is_cancelled(self) -> bool:
        """Return True if cancellation has been requested."""
        return self._cancel_event.is_set()

    @property
    def last_detected_language(self) -> str | None:
        """Return detected language for the most recent utterance ('en', 'te', 'mixed', or None)."""
        return self._last_detected_language

    @property
    def last_confidence(self) -> float:
        """Return confidence score for the most recent utterance detection."""
        return self._last_confidence

    def initialize_resources(self) -> bool:
        """Pre-initialize PyAudio handles & calibrate ambient noise floor safely across threads."""
        with self._init_lock:
            if self._shutting_down:
                return False
            if self._calibrated and self._microphone is not None:
                return True

            t0 = time.perf_counter()
            logger.info("Pre-warming microphone hardware & STT resources at app startup...")

            try:
                if self._microphone is None:
                    self._microphone = self._lifecycle.create_microphone()

                with self._lifecycle.open_microphone(self._microphone) as source:
                    self._recognizer.adjust_for_ambient_noise(source, duration=0.25)
                    self._recognizer.energy_threshold = max(
                        120,
                        int(self._recognizer.energy_threshold * 0.9),
                    )

                if self._shutting_down:
                    mic = self._microphone
                    self._microphone = None
                    self._lifecycle.release_microphone(mic)
                    return False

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
                self._lifecycle.release_microphone(self._microphone)
                self._microphone = None
                logger.warning("Microphone hardware initialization failed: %s", exc)
                return False
            except Exception as exc:
                self._init_error = f"Audio hardware initialization error: {exc}"
                self._lifecycle.release_microphone(self._microphone)
                self._microphone = None
                logger.warning("Unexpected microphone initialization error: %s", exc)
                return False

    def listen_once(
        self,
        audio_input: Any | None = None,
        vad: Any | None = None,
        is_barge_in: bool = False,
    ) -> str:
        """Instantly capture speech using pre-warmed microphone handles or continuous AudioInput stream."""
        if self._cancel_event.is_set():
            logger.info("[STT] cancelled before listen_once.")
            raise STTServiceCancelled("Listening cancelled by user.")

        if audio_input is not None:
            if getattr(audio_input, "is_listening", False) or (hasattr(audio_input, "wait_ready") and audio_input.wait_ready(timeout=1.5)):
                return self.listen_from_audio_input(
                    audio_input,
                    vad=vad,
                    timeout=self._listen_timeout,
                    is_barge_in=is_barge_in,
                )
            if getattr(audio_input, "is_listening", False):
                raise STTServiceError("Microphone stream is still initializing.")

        # Reset per-utterance language state for every new turn
        self._last_detected_language = None
        self._last_confidence = 0.0

        t_click = time.perf_counter()

        if not self._calibrated or self._microphone is None:
            success = self.initialize_resources()
            if not success:
                raise STTServiceError(
                    self._init_error or "Microphone initialization failed. Check device permissions."
                )

        assert self._microphone is not None

        try:
            with self._lifecycle.open_microphone(self._microphone) as source:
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

        try:
            from backend.security.manager import get_security_manager
            if get_security_manager().is_blackout:
                raise STTServiceError("Microphone capture is strictly prohibited in BLACKOUT mode.")
        except ImportError:
            pass

        t_rec_start = time.perf_counter()
        text = self._recognize_text(audio)

        # Voice Privacy: Discard raw audio immediately after STT processing
        try:
            from backend.security.manager import get_security_manager
            get_security_manager().voice_privacy.discard_raw_audio(audio)
        except Exception:
            pass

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

        cleaned = normalize_spoken_transcript((text or "").strip())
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

        # Reset per-utterance language state for every new turn
        self._last_detected_language = None
        self._last_confidence = 0.0

        t0 = time.perf_counter()

        try:
            from backend.security.manager import get_security_manager
            if get_security_manager().is_blackout:
                raise STTServiceError("Microphone capture is strictly prohibited in BLACKOUT mode.")
        except ImportError:
            pass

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

        if self._cancel_event.is_set():
            logger.info("[STT] cancelled before audio input capture.")
            raise STTServiceCancelled("Listening cancelled by user.")

        while True:
            if self._cancel_event.is_set():
                logger.info("[STT] aborted promptly due to cancellation.")
                raise STTServiceCancelled("Listening cancelled by user.")

            now = time.perf_counter()
            if not in_speech and (now - start_time > timeout):
                logger.info("[STT] finished (timeout: didn't hear anything)")
                raise STTServiceError("Didn't hear anything.")
            if in_speech and speech_start_time and (now - speech_start_time > phrase_time_limit):
                break

            frame = audio_input.read_frame(timeout=0.05)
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

        # Voice Privacy: Discard raw audio immediately after STT processing
        try:
            from backend.security.manager import get_security_manager
            get_security_manager().voice_privacy.discard_raw_audio(audio_data)
        except Exception:
            pass
        speech_frames.clear()
        pre_speech_ring.clear()
        del raw_pcm
        del audio_data

        logger.info("[STT] end (text='%s', rec_latency=%.4fs, total=%.4fs)", text, t_rec_end - t_rec_start, t_rec_end - t0)

        cleaned = normalize_spoken_transcript((text or "").strip())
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
                return text
            
            # Explicit language requested
            text = self._recognizer.recognize_google(audio, language=self._language)
            self._last_detected_language = self._language
            self._last_confidence = 0.90
            logger.info("[STT] Explicit language picked lang=%s, transcript='%s'", self._language, text)
            return text
        except sr.UnknownValueError as exc:
            raise STTServiceError(
                "Could not understand audio. Speak clearly in Telugu, English, or Hindi."
            ) from exc
        except sr.RequestError as exc:
            raise STTServiceError(
                "Speech recognition service unavailable. Check your internet connection."
            ) from exc

    def _recognize_fast_auto(self, audio: sr.AudioData) -> tuple[str, str]:
        """Multilingual auto recognition accurately identifying English, Telugu, and mixed Telugu+English.

        Does NOT force Telugu and does NOT hardcode English. Resets per utterance and preserves mixed speech naturally.
        """
        from frontend.services.language import (
            _TELUGU,
            classify_transcript_language,
            COMMON_ENGLISH_WORDS,
            COMMON_TELUGU_SCRIPT_MARKERS,
            COMMON_TELUGU_ROMAN_MARKERS,
        )

        import concurrent.futures

        def _query_lang(lang: str) -> tuple[str, float]:
            try:
                res = self._recognizer.recognize_google(audio, language=lang, show_all=True)
                return _best_alternative(res)
            except Exception as exc:
                logger.debug("[STT] %s recognition error: %s", lang, exc)
                return "", -1.0

        en_text, en_score = "", -1.0
        te_text, te_score = "", -1.0

        # Run primary language candidates concurrently
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="STTWorker") as pool:
                fut_en = pool.submit(_query_lang, "en-IN")
                fut_te = pool.submit(_query_lang, "te-IN")
                done, not_done = concurrent.futures.wait([fut_en, fut_te], timeout=8.0)
                if fut_en in done:
                    en_text, en_score = fut_en.result()
                if fut_te in done:
                    te_text, te_score = fut_te.result()
        except Exception as exc:
            logger.warning("[STT] Concurrent recognition pool error: %s", exc)

        # Neither returned a result: try other languages in AUTO_STT_LANGUAGES
        if not en_text and not te_text:
            for lang in ("hi-IN", "ta-IN"):
                try:
                    res = self._recognizer.recognize_google(audio, language=lang, show_all=True)
                    t, s = _best_alternative(res)
                    if t:
                        code, conf = classify_transcript_language(t)
                        self._last_detected_language = code
                        self._last_confidence = s if s > 0 else conf
                        logger.info("[STT] Auto-detected language: %s (confidence=%.2f, transcript='%s')", code, self._last_confidence, t)
                        return t, code
                except Exception:
                    continue
            fallback_text = self._recognizer.recognize_google(audio, language="en-IN")
            self._last_detected_language = "en"
            self._last_confidence = 0.70
            logger.info("[STT] Fallback auto-detected language: en (confidence=0.70, transcript='%s')", fallback_text)
            return fallback_text, "en"

        # If only one candidate produced output:
        if en_text and not te_text:
            code, conf = classify_transcript_language(en_text)
            final_conf = en_score if en_score > 0 else conf
            self._last_detected_language = code
            self._last_confidence = final_conf
            logger.info("[STT] Auto-detected language: %s (confidence=%.2f, transcript='%s')", code, final_conf, en_text)
            return en_text, code

        if te_text and not en_text:
            code, conf = classify_transcript_language(te_text)
            final_conf = te_score if te_score > 0 else conf
            self._last_detected_language = code
            self._last_confidence = final_conf
            logger.info("[STT] Auto-detected language: %s (confidence=%.2f, transcript='%s')", code, final_conf, te_text)
            return te_text, code

        # Both produced text: evaluate lexical validity and script composition
        has_te_script = len(_TELUGU.findall(te_text)) > 0
        en_words = [w.strip(".,!?;:\"'()[]{}").lower() for w in en_text.split() if w.strip(".,!?;:\"'()[]{}")]
        te_words = [w.strip(".,!?;:\"'()[]{}").lower() for w in te_text.split() if w.strip(".,!?;:\"'()[]{}")]

        en_matches = sum(1 for w in en_words if w in COMMON_ENGLISH_WORDS)
        en_ratio = (en_matches / len(en_words)) if en_words else 0.0

        # Check for mixed Telugu+English code-switching
        # e.g., te_text has Telugu script AND Latin letters / English words
        te_latin_chars = sum(1 for c in te_text if ("a" <= c <= "z" or "A" <= c <= "Z"))
        if has_te_script and te_latin_chars > 0:
            final_conf = max(te_score, en_score, 0.88)
            self._last_detected_language = "mixed"
            self._last_confidence = final_conf
            logger.info("[STT] Auto-detected language: mixed (confidence=%.2f, transcript='%s')", final_conf, te_text)
            return te_text, "mixed"

        # Check if te_text contains Telugu script and en_text contains clear English words
        has_te_marker = any(w in COMMON_TELUGU_SCRIPT_MARKERS for w in te_text.split())
        has_roman_te_marker = any(w in COMMON_TELUGU_ROMAN_MARKERS for w in en_words)

        if has_te_script and en_matches > 0 and has_te_marker:
            # Utterance had both Telugu structure and English vocabulary
            # Preserve mixed speech naturally (using te_text if it captured the Telugu script)
            final_conf = max(te_score, en_score, 0.85)
            self._last_detected_language = "mixed"
            self._last_confidence = final_conf
            logger.info("[STT] Auto-detected language: mixed (confidence=%.2f, transcript='%s')", final_conf, te_text)
            return te_text, "mixed"

        if has_roman_te_marker and en_matches > 0:
            final_conf = max(en_score, 0.85)
            self._last_detected_language = "mixed"
            self._last_confidence = final_conf
            logger.info("[STT] Auto-detected language: mixed (confidence=%.2f, transcript='%s')", final_conf, en_text)
            return en_text, "mixed"

        # Check Pure English vs. Pure Telugu
        # If user spoke English: en_ratio will be high (>= 0.50), while te-IN only generated phonetic Telugu transliteration
        if en_ratio >= 0.50 or (en_matches >= 2 and en_ratio >= 0.35):
            # English recognized cleanly
            if te_score > en_score + 0.35 and has_te_marker and en_ratio < 0.60:
                # Strong native Telugu marker with significantly higher confidence
                final_conf = te_score
                self._last_detected_language = "te"
                self._last_confidence = final_conf
                logger.info("[STT] Auto-detected language: te (confidence=%.2f, transcript='%s')", final_conf, te_text)
                return te_text, "te"
            final_conf = en_score if en_score > 0 else 0.85
            self._last_detected_language = "en"
            self._last_confidence = final_conf
            logger.info("[STT] Auto-detected language: en (confidence=%.2f, transcript='%s')", final_conf, en_text)
            return en_text, "en"

        # If user spoke Telugu: en_words will NOT match English vocabulary (en_ratio == 0 or very low)
        if has_te_script and en_ratio < 0.35:
            final_conf = te_score if te_score > 0 else 0.85
            self._last_detected_language = "te"
            self._last_confidence = final_conf
            logger.info("[STT] Auto-detected language: te (confidence=%.2f, transcript='%s')", final_conf, te_text)
            return te_text, "te"

        # Neither strongly lexicalized: fallback to higher confidence score
        if en_score >= te_score:
            code, conf = classify_transcript_language(en_text)
            self._last_detected_language = code
            self._last_confidence = en_score if en_score > 0 else conf
            logger.info("[STT] Auto-detected language: %s (confidence=%.2f, transcript='%s')", code, self._last_confidence, en_text)
            return en_text, code

        code, conf = classify_transcript_language(te_text)
        self._last_detected_language = code
        self._last_confidence = te_score if te_score > 0 else conf
        logger.info("[STT] Auto-detected language: %s (confidence=%.2f, transcript='%s')", code, self._last_confidence, te_text)
        return te_text, code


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
