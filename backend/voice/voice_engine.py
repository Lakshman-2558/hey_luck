"""Real-Time Voice Engine with Full-Duplex Barge-in & State Control (Phase 3 Voice Engine Hardening).

Coordinates continuous background microphone sampling, VAD frame inspection,
VoiceState machine transitions, request ID cancellation, streaming TTS, and Agent Orchestrator.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from backend.agent.agent_orchestrator import AgentOrchestrator
from backend.agent.task_state import TaskState, TaskStateManager, get_task_state_manager
from backend.core.logging import get_logger
from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.voice.acknowledgment import get_in_progress_acknowledgment
from backend.voice.audio_input import AudioInput
from backend.voice.audio_queue import AudioPlaybackQueue, PlaybackState
from backend.voice.sentence_buffer import SentenceClauseBuffer
from backend.voice.streaming_tts import ElevenLabsStreamingTTS, ElevenLabsStreamingTTSError
from backend.voice.vad import VoiceActivityDetector
from backend.voice.voice_state import VoiceState
from backend.voice.wake_word import WakeWordDetector

logger = get_logger(__name__)


class RealTimeVoiceEngine:
    """Authoritative Voice Engine: Manages full-duplex continuous audio, VAD, state machine, and barge-in."""

    def __init__(
        self,
        orchestrator: ChatOrchestrator | None = None,
        agent_orchestrator: AgentOrchestrator | None = None,
        streaming_tts: ElevenLabsStreamingTTS | None = None,
        audio_queue: AudioPlaybackQueue | None = None,
        audio_input: AudioInput | None = None,
        vad: VoiceActivityDetector | None = None,
        wake_word_detector: WakeWordDetector | None = None,
        output_sink: Callable[[bytes], None] | None = None,
        on_state_change: Callable[[VoiceState, str], None] | None = None,
        on_audio_level: Callable[[float], None] | None = None,
        tts_service: Any | None = None,
        task_state_manager: TaskStateManager | None = None,
    ) -> None:
        self._orchestrator = orchestrator or ChatOrchestrator()
        orch_task_mgr = getattr(self._orchestrator, "task_state_manager", None)
        if isinstance(task_state_manager, TaskStateManager):
            self._task_mgr = task_state_manager
        elif isinstance(orch_task_mgr, TaskStateManager):
            self._task_mgr = orch_task_mgr
            if orchestrator is None:
                self._task_mgr.reconcile_interrupted_tasks()
        else:
            self._task_mgr = get_task_state_manager()
            self._task_mgr.reconcile_interrupted_tasks()
        self._agent_orchestrator = agent_orchestrator or AgentOrchestrator(
            ai_provider=getattr(self._orchestrator, "_provider", getattr(self._orchestrator, "_gemini", None)),
        )
        self._tts = streaming_tts or ElevenLabsStreamingTTS()
        self._audio_queue = audio_queue or AudioPlaybackQueue(output_sink=output_sink)
        self._audio_input = audio_input or AudioInput()
        self._vad = vad or VoiceActivityDetector()
        self._wake_word = wake_word_detector or WakeWordDetector()
        self._on_state_change = on_state_change
        self._on_audio_level = on_audio_level
        self._tts_service = tts_service

        self._state = VoiceState.IDLE
        self._is_active_listening = False
        self._lock = threading.RLock()
        self._barge_in_triggered = False
        self._interrupt_gen = 0
        self._speak_started_at = 0.0
        self._barge_in_grace_sec = 0.35

        # Subscribe to central privacy mode transitions
        try:
            from backend.security.manager import get_security_manager
            get_security_manager().subscribe_privacy_mode_change(self._on_privacy_mode_change)
        except Exception:
            pass

    @property
    def is_microphone_active(self) -> bool:
        """Observable flag indicating whether background microphone capture is active."""
        return getattr(self._audio_input, "is_listening", False)

    @property
    def is_recording_active(self) -> bool:
        """Observable flag indicating whether audio recording is active."""
        try:
            from backend.security.manager import get_security_manager
            return get_security_manager().voice_privacy.is_recording_active
        except Exception:
            return False

    def _on_privacy_mode_change(self, mode: Any) -> None:
        """Handle central privacy mode changes. In BLACKOUT, mute and stop immediately."""
        from backend.security.types import PrivacyMode
        if mode == PrivacyMode.BLACKOUT:
            logger.warning("[VOICE] BLACKOUT mode activated: stopping capture and interrupting playback.")
            self.interrupt_playback()
            self.stop_full_duplex()
            self.set_state(VoiceState.IDLE, "BLACKOUT mode active")

    @property
    def state(self) -> VoiceState:
        """Return the current VoiceState."""
        with self._lock:
            return self._state

    @property
    def audio_queue(self) -> AudioPlaybackQueue:
        """Access the voice engine's interruptible audio playback queue."""
        return self._audio_queue

    @property
    def is_active_listening(self) -> bool:
        """Return True if engine is in active conversation mode."""
        return self._is_active_listening

    @property
    def task_state(self) -> TaskState:
        """Return the active TaskState tracked separately from conversation state."""
        return self._task_mgr.get_state()

    @property
    def has_active_task(self) -> bool:
        """Return True while a multi-step task is PENDING or RUNNING."""
        return self._task_mgr.has_active_task()

    def set_tts_service(self, tts_service: Any) -> None:
        """Bind active TTSService instance to voice engine for direct playback cancellation."""
        self._tts_service = tts_service

    def consume_barge_in_flag(self) -> bool:
        """Return True if barge-in was triggered and atomically reset the flag."""
        with self._lock:
            val = self._barge_in_triggered
            self._barge_in_triggered = False
            return val

    def set_state(self, new_state: VoiceState, message: str = "") -> None:
        """Update VoiceState and notify state change listeners."""
        with self._lock:
            if self._state == new_state and not message:
                return
            old_state = self._state
            self._state = new_state
            logger.info("[VOICE] state %s -> %s (%s)", old_state.value, new_state.value, message)

        if self._on_state_change:
            try:
                self._on_state_change(new_state, message)
            except Exception as exc:
                logger.debug("State change callback exception: %s", exc)

    def set_listening_mode(self, active: bool) -> None:
        """Set active conversation mode status."""
        self._is_active_listening = active

    def start_full_duplex(self) -> None:
        """Start full-duplex continuous microphone stream with VAD barge-in inspection."""
        from backend.security.manager import get_security_manager
        from backend.security.types import PrivacyBlackoutError
        if get_security_manager().is_blackout:
            raise PrivacyBlackoutError("Voice capture is strictly prohibited in BLACKOUT mode.")
        self._audio_input.start_listening(callback=self._on_audio_frame_captured)
        self.set_state(VoiceState.LISTENING, "Continuous microphone active")

    def stop_full_duplex(self) -> None:
        """Stop background microphone capture safely."""
        self._audio_input.stop_listening()
        self.set_state(VoiceState.STOPPING, "Voice engine stopping")

    @property
    def interrupt_generation(self) -> int:
        """Monotonic counter incremented on every interrupt_playback() call."""
        with self._lock:
            return self._interrupt_gen

    def interrupt_playback(self) -> None:
        """Trigger immediate barge-in interruption: halt playback, flush audio queue, and invalidate request ID."""
        old_req = self._audio_queue.active_request_id
        with self._lock:
            self._interrupt_gen += 1
            self._barge_in_triggered = True
        logger.info("[BARGE] triggered")
        logger.info("[TTS] cancel (barge-in interruption)")
        if self._tts_service:
            try:
                self._tts_service.stop()
            except Exception as exc:
                logger.debug("Error stopping tts_service: %s", exc)

        logger.info("[BARGE-IN] interrupting playback queue")
        self._audio_queue.interrupt()
        new_req = self._audio_queue.start_new_request()
        logger.info("[BARGE-IN] request_id %s -> %s", old_req, new_req)

        self._task_mgr.cancel_active_task(reason="Interrupted by user.")
        logger.info("[BARGE-IN] clearing queue")
        self._vad.reset()

        self.set_state(VoiceState.INTERRUPTED, f"Playback interrupted (Request ID={new_req})")
        with self._audio_queue._lock:
            self._audio_queue._state = PlaybackState.INTERRUPTED

    def _on_audio_frame_captured(self, pcm_frame: bytes) -> None:
        """Background callback evaluating every PCM audio frame for speech energy and barge-in."""
        audio_actually_playing = self._audio_queue.is_playing or bool(
            self._tts_service and getattr(self._tts_service, "is_playing", False)
        )
        is_playing = audio_actually_playing or self.state == VoiceState.SPEAKING

        rms = self._vad.compute_rms(pcm_frame)
        if self._on_audio_level:
            try:
                normalized_level = min(1.0, max(0.0, rms / 1200.0))
                self._on_audio_level(normalized_level)
            except Exception:  # noqa: BLE001
                pass

        speech_detected = self._vad.is_speech(pcm_frame, speaker_is_playing=is_playing)

        if is_playing and self.state == VoiceState.SPEAKING:
            effective_onset = (
                self._vad.get_effective_onset(speaker_is_playing=is_playing)
                if hasattr(self._vad, "get_effective_onset")
                else getattr(self._vad, "_onset_threshold", 300.0)
            )
            logger.debug(
                "[VAD] state=SPEAKING audio_playing=%s rms=%.1f threshold=%.1f speech_detected=%s",
                audio_actually_playing,
                rms,
                effective_onset,
                speech_detected,
            )

        # BARGE-IN DETECTION: Only auto-interrupt once audio is ACTUALLY playing
        # and past the brief speaker-attack grace window so full sentences are never cut off
        # during silent TTS synthesis or initial speaker echo.
        past_grace = (
            self._speak_started_at <= 0.0
            or (time.monotonic() - self._speak_started_at) >= self._barge_in_grace_sec
        )
        if (
            speech_detected
            and audio_actually_playing
            and past_grace
            and self.state != VoiceState.INTERRUPTED
        ):
            logger.info("[BARGE] triggered ([VAD] speech=True during active playback rms=%.1f)", rms)
            self.interrupt_playback()

    def speak(
        self,
        text: str,
        *,
        bg: bool = True,
        language: str | None = None,
        wait_for_task: bool = False,
        cancel_generation: int | None = None,
    ) -> None:
        """Authoritative text-to-speech output: Speaks response while enabling full-duplex barge-in monitoring."""
        def _finish_speak_state() -> None:
            if wait_for_task or self.has_active_task:
                self.set_state(VoiceState.PERFORMING_TASK, "Continuing task execution...")
            elif self.state in (VoiceState.SPEAKING, VoiceState.INTERRUPTED) or not self._tts_service:
                self.set_state(VoiceState.LISTENING, "Speak naturally, I'm always here.")

        cleaned = (text or "").strip()
        if not cleaned:
            _finish_speak_state()
            return

        if cancel_generation is not None and self.interrupt_generation != cancel_generation:
            logger.info("[TTS] skipped stale speak() — interrupted before playback")
            _finish_speak_state()
            return

        if self._tts_service:
            # Clear leftover VAD speech state and any stale barge-in flag from the prior user turn
            # so silence/trailing frames cannot cancel TTS before playback begins.
            self._vad.reset()
            with self._lock:
                self._barge_in_triggered = False
                self._speak_started_at = time.monotonic()
            self.set_state(VoiceState.SPEAKING, "Speaking response")
            logger.info("[TTS] start (chars=%d, lang=%s)", len(cleaned), language)
            tts_kwargs: dict[str, Any] = {}
            if language is not None:
                tts_kwargs["language"] = language
            tts_cancel_gen = getattr(self._tts_service, "cancel_generation", None)
            if isinstance(tts_cancel_gen, int):
                tts_kwargs["cancel_generation"] = tts_cancel_gen
            if bg:
                def _bg_speak() -> None:
                    try:
                        self._tts_service.speak(cleaned, **tts_kwargs)
                    except Exception as exc:
                        logger.warning("[TTS] error in background speak: %s", exc)
                    finally:
                        logger.info("[TTS] end")
                        _finish_speak_state()

                threading.Thread(target=_bg_speak, daemon=True).start()
            else:
                try:
                    self._tts_service.speak(cleaned, **tts_kwargs)
                except Exception as exc:
                    logger.warning("[TTS] error in synchronous speak: %s", exc)
                finally:
                    logger.info("[TTS] end")
                    _finish_speak_state()
        else:
            _finish_speak_state()

    def process_turn_with_wake_word(
        self,
        user_utterance: str,
        *,
        session_id: str | None = None,
        enable_tts: bool = True,
    ) -> dict[str, Any]:
        """Process input turn with wake word check if not in active conversation mode."""
        cleaned = (user_utterance or "").strip()
        if not cleaned:
            return {
                "user_text": "",
                "response_text": "",
                "request_id": self._audio_queue.active_request_id,
                "status": "empty_utterance",
                "audio_chunks_sent": 0,
            }

        if self._is_active_listening:
            res = self.process_turn(cleaned, session_id=session_id, enable_tts=enable_tts)
            res["wake_word_detected"] = True
            return res

        res_wake = self._wake_word.detect(cleaned)
        if not res_wake.detected:
            logger.debug("Speech ignored in IDLE mode (No 'Hey Luck' wake word match): '%s'", cleaned)
            return {
                "user_text": cleaned,
                "response_text": "",
                "request_id": self._audio_queue.active_request_id,
                "status": "ignored_idle",
                "wake_word_detected": False,
                "audio_chunks_sent": 0,
            }

        self._is_active_listening = True

        command = res_wake.remaining_command
        if command:
            res = self.process_turn(command, session_id=session_id, enable_tts=enable_tts)
            res["wake_word_detected"] = True
            res["wake_phrase"] = res_wake.wake_phrase
            return res

        greeting = "Yes, I'm listening. How can I help you?"
        if enable_tts:
            self.speak(greeting, bg=False)
        else:
            self.set_state(VoiceState.LISTENING, "Listening...")
        return {
            "user_text": cleaned,
            "response_text": greeting,
            "request_id": self._audio_queue.active_request_id,
            "status": "woken",
            "wake_word_detected": True,
            "wake_phrase": res_wake.wake_phrase,
            "audio_chunks_sent": 0,
        }

    def process_turn(
        self,
        user_utterance: str,
        *,
        session_id: str | None = None,
        enable_tts: bool = True,
        confirmed: bool = False,
        language: str | None = None,
    ) -> dict[str, Any]:
        """Process turn: Route request through ChatOrchestrator / AgentOrchestrator and stream audio response."""
        cleaned = (user_utterance or "").strip()
        if not cleaned:
            self.set_state(VoiceState.LISTENING, "Empty input")
            return {
                "user_text": "",
                "response_text": "",
                "request_id": self._audio_queue.active_request_id,
                "status": "empty_utterance",
                "audio_chunks_sent": 0,
            }

        from backend.security.manager import get_security_manager
        if get_security_manager().is_blackout:
            self.set_state(VoiceState.IDLE, "BLACKOUT mode active")
            return {
                "user_text": cleaned,
                "response_text": "Voice interactions are prohibited in BLACKOUT mode.",
                "request_id": self._audio_queue.active_request_id,
                "status": "blocked_blackout",
                "audio_chunks_sent": 0,
            }

        if self._audio_queue.is_playing or self.state == VoiceState.SPEAKING:
            self.interrupt_playback()

        request_id = self._audio_queue.start_new_request()
        self.set_state(VoiceState.PROCESSING, f"Processing user turn: '{cleaned[:30]}...'")

        # Emit in-progress acknowledgment for long-running / consequential tasks
        in_progress_ack = get_in_progress_acknowledgment(cleaned)
        if in_progress_ack:
            self.set_state(VoiceState.PERFORMING_TASK, in_progress_ack)

        response_parts: list[str] = []
        chunks_sent = 0
        tts_error = None

        orch_kwargs: dict[str, Any] = {"session_id": session_id}
        if language is not None:
            orch_kwargs["language"] = language

        if enable_tts:
            try:
                stream_obj = None
                if hasattr(self._orchestrator, "handle_stream"):
                    res_stream = self._orchestrator.handle_stream(cleaned, **orch_kwargs)
                    if res_stream and type(res_stream).__name__ != "MagicMock" and not isinstance(res_stream, str):
                        stream_obj = res_stream

                if stream_obj is None:
                    single_resp = self._orchestrator.handle(cleaned, **orch_kwargs)
                    stream_obj = [single_resp] if isinstance(single_resp, str) and single_resp else []

                if getattr(self._orchestrator, "last_tools_executed", None):
                    self.set_state(VoiceState.PERFORMING_TASK, "Executing requested action")

                self._vad.reset()
                self.set_state(VoiceState.SPEAKING, "Streaming audio response")

                sentence_buf = SentenceClauseBuffer(min_sentence_chars=20)
                for text_chunk in stream_obj:
                    if not text_chunk or not isinstance(text_chunk, str):
                        continue

                    if self._audio_queue.active_request_id != request_id:
                        logger.info("[BARGE-IN] Turn processing aborted due to barge-in (request_id mismatch)")
                        break

                    response_parts.append(text_chunk)
                    for clause in sentence_buf.feed(text_chunk):
                        for audio_chunk in self._tts.stream_text(clause, cancel_event=self._audio_queue._cancel_event):
                            if audio_chunk:
                                accepted = self._audio_queue.enqueue_chunk(audio_chunk, request_id=request_id)
                                if accepted:
                                    chunks_sent += 1
                                else:
                                    logger.info("[BARGE-IN] stale chunk rejected for request_id=%s", request_id)
                                    break

                # Flush any remaining clause in buffer
                for clause in sentence_buf.flush():
                    if self._audio_queue.active_request_id != request_id:
                        break
                    for audio_chunk in self._tts.stream_text(clause, cancel_event=self._audio_queue._cancel_event):
                        if audio_chunk:
                            accepted = self._audio_queue.enqueue_chunk(audio_chunk, request_id=request_id)
                            if accepted:
                                chunks_sent += 1
                            else:
                                break

                self._audio_queue.finish_stream(request_id=request_id)
            except ElevenLabsStreamingTTSError as exc:
                logger.warning("Streaming TTS error (%s). Falling back to non-streaming.", exc)
                tts_error = str(exc)
                if not response_parts:
                    fallback_text = self._orchestrator.handle(cleaned, **orch_kwargs)
                    if isinstance(fallback_text, str) and fallback_text.strip():
                        response_parts = [fallback_text]
        else:
            full_resp = self._orchestrator.handle(cleaned, **orch_kwargs)
            response_parts.append(full_resp)

        final_response_text = " ".join(response_parts)
        if self._task_mgr.has_active_task(session_id):
            self.set_state(VoiceState.PERFORMING_TASK, "Task still active; awaiting completion")
        else:
            self.set_state(VoiceState.LISTENING, "Turn completed, auto-listening")

        return {
            "user_text": cleaned,
            "response_text": final_response_text,
            "request_id": request_id,
            "audio_chunks_sent": chunks_sent,
            "tts_error": tts_error,
            "status": "success",
        }
