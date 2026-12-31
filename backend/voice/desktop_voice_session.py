"""Desktop Voice Session Controller bridging RealTimeVoiceEngine with HTTP/WebSocket APIs.

Separates three independent lifecycles:
1. Python backend process lifecycle (independent, long-lived).
2. Frontend window lifecycle (ephemeral client_id per window).
3. Microphone / voice session lifecycle (single active session owned by a client_id
   with lease-based timeout + immediate WebSocket/unload cleanup).

Reuses existing STTService, TTSService, RealTimeVoiceEngine, ChatOrchestrator,
LatencyTracker, and SecurityManager without duplicating voice or chat logic.
"""

from __future__ import annotations

import threading
import time
import uuid
from typing import Any

from backend.core.config import get_settings
from backend.core.logging import get_logger
from backend.memory.managers.chat_orchestrator import get_chat_orchestrator
from backend.security import PrivacyBlackoutError, get_security_manager
from backend.services.visualization_service import detect_visualization_intent
from backend.voice.latency_tracker import LatencyTracker
from backend.voice.voice_state import VoiceState
from backend.voice.wake_word import OpenWakeWordWorker, WakeWordDetector

logger = get_logger(__name__)

DEFAULT_VOICE_LEASE_TTL_SECONDS = 45.0


def _broadcast(event_type: str, payload: dict[str, Any]) -> None:
    try:
        from backend.api.routes.stream import broadcast_event_sync

        broadcast_event_sync(event_type, payload)
    except Exception as exc:
        logger.debug("WebSocket broadcast skipped (%s): %s", event_type, exc)


class DesktopVoiceController:
    """Singleton controller running full-duplex desktop STT/TTS for the Web/Tauri desktop UI."""

    def __init__(self, *, lease_ttl_seconds: float = DEFAULT_VOICE_LEASE_TTL_SECONDS) -> None:
        self._lock = threading.RLock()
        self._active = False
        self._paused = False
        self._session_id: str | None = None
        self._owner_client_id: str | None = None
        self._voice_session_id: str | None = None
        self._run_generation: int = 0
        self._seq: int = 0
        self._lease_ttl_seconds = max(3.0, float(lease_ttl_seconds))
        self._lease_expires_at: float = 0.0

        self._last_error: str | None = None
        self._state: VoiceState = VoiceState.IDLE
        self._state_message: str = "Standby"
        self._last_audio_level: float = 0.0
        self._last_level_emit_ts: float = 0.0
        self._interrupt_gen: int = 0

        settings = get_settings()
        self._wake_word_detector = WakeWordDetector()
        self._wake_word_enabled: bool = bool(getattr(settings, "wake_word_enabled", True))
        self._wake_idle_timeout_sec: float = max(
            5.0, float(getattr(settings, "wake_word_idle_timeout_sec", 30.0))
        )
        self._awake: bool = not self._wake_word_enabled
        self._last_active_ts: float = 0.0
        self._wake_word_worker: OpenWakeWordWorker | None = None
        self._using_offline_wake_word: bool = False
        self._awake_event = threading.Event()
        if self._awake:
            self._awake_event.set()

        self._stop_event = threading.Event()
        self._resume_event = threading.Event()
        self._worker_thread: threading.Thread | None = None
        self._watchdog_thread: threading.Thread | None = None
        self._watchdog_stop: threading.Event | None = None

        self._stt: Any | None = None
        self._tts: Any | None = None
        self._voice_engine: Any | None = None
        self._privacy_subscribed = False

    def _ensure_components(self) -> None:
        if not self._privacy_subscribed:
            try:
                get_security_manager().subscribe_privacy_mode_change(self._on_privacy_change)
                self._privacy_subscribed = True
            except Exception as exc:
                logger.debug("Privacy subscription notice: %s", exc)

        if self._tts is None:
            from frontend.services.tts_service import TTSService

            self._tts = TTSService()

        if self._stt is None:
            from frontend.services.stt_service import STTService

            self._stt = STTService(auto_initialize=False)

        if self._voice_engine is None:
            from backend.voice.voice_engine import RealTimeVoiceEngine

            self._voice_engine = RealTimeVoiceEngine(
                orchestrator=get_chat_orchestrator(),
                on_state_change=self._on_voice_state_change,
                on_audio_level=self._on_audio_level,
                tts_service=self._tts,
            )

    def _on_privacy_change(self, mode: Any) -> None:
        mode_val = getattr(mode, "value", str(mode)).upper()
        if mode_val == "BLACKOUT":
            self.stop(force=True, reason="BLACKOUT privacy mode active")

    def _next_seq_locked(self) -> int:
        self._seq += 1
        return self._seq

    def _start_offline_wake_word_locked(self) -> bool:
        """Start the lightweight offline openWakeWord worker when in wake-word standby."""
        if not self._active or self._paused or not self._wake_word_enabled or self._awake:
            return False
        if get_security_manager().is_blackout:
            return False
        if self._wake_word_worker is None:
            self._wake_word_worker = OpenWakeWordWorker(
                on_detected=self._on_offline_wake_detected,
            )
        try:
            started = self._wake_word_worker.start()
        except PrivacyBlackoutError:
            started = False
        self._using_offline_wake_word = bool(started)
        if started:
            self._awake_event.clear()
        return self._using_offline_wake_word

    def _stop_offline_wake_word_locked(self) -> None:
        """Stop offline openWakeWord worker and release its sounddevice mic handle."""
        worker = self._wake_word_worker
        self._using_offline_wake_word = False
        if worker is not None:
            try:
                worker.stop()
            except Exception:
                pass

    def _on_offline_wake_detected(self, model_name: str, score: float) -> None:
        """Handoff callback when offline openWakeWord crosses confidence threshold."""
        if get_security_manager().is_blackout:
            self.stop(force=True, reason="BLACKOUT privacy mode active")
            return

        with self._lock:
            if not self._active or self._paused:
                return
            logger.info(
                "[WAKE] Handing off from offline wake word '%s' (score=%.3f) to DesktopVoiceController.",
                model_name,
                score,
            )
            self._stop_offline_wake_word_locked()
            self._awake = True
            self._last_active_ts = time.monotonic()
            if self._stt:
                try:
                    self._stt.reset_cancel()
                except Exception:
                    pass
            try:
                if self._voice_engine:
                    self._voice_engine.start_full_duplex()
                    self._voice_engine.set_listening_mode(True)
            except Exception as exc:
                self._last_error = str(exc)
                self._on_voice_state_change(VoiceState.ERROR, f"Microphone unavailable: {exc}")
                return
            # Emit WebSocket voice_state=LISTENING immediately so the Hey Luck orb lights up
            self._on_voice_state_change(VoiceState.LISTENING, "Listening...")
            self._awake_event.set()

    def _is_mic_capturing_locked(self) -> bool:
        if not self._active or self._paused:
            return False
        if self._using_offline_wake_word and self._wake_word_worker is not None and self._wake_word_worker.is_running:
            return True
        if self._voice_engine is not None and hasattr(self._voice_engine, "is_microphone_active"):
            try:
                return bool(self._voice_engine.is_microphone_active)
            except Exception:
                return self._active and not self._paused
        return True

    def _on_voice_state_change(self, state: VoiceState, message: str) -> None:
        with self._lock:
            # Never emit LISTENING/STARTING when microphone capture is not active
            if (not self._active or self._paused) and state in (
                VoiceState.LISTENING,
                VoiceState.STARTING,
                VoiceState.INTERRUPTED,
            ):
                state = VoiceState.IDLE
                message = "Microphone sleeping" if self._paused else "Standby"

            self._state = state
            self._state_message = message
            seq = self._next_seq_locked()
            payload = {
                "state": state.value,
                "seq": seq,
                "voice_session_id": self._voice_session_id,
                "owner_client_id": self._owner_client_id,
                "details": {
                    "message": message,
                    "active": self._active,
                    "paused": self._paused,
                    "mic_capturing": self._is_mic_capturing_locked(),
                    "wake_word_enabled": self._wake_word_enabled,
                    "awake": self._awake,
                },
            }
        _broadcast("voice_state", payload)

    def _on_audio_level(self, level: float) -> None:
        clamped = max(0.0, min(1.0, float(level)))
        now = time.monotonic()
        with self._lock:
            if not self._active or self._paused:
                return
            self._last_audio_level = clamped
            if now - self._last_level_emit_ts < 0.05:
                return
            self._last_level_emit_ts = now
            vsid = self._voice_session_id
            seq = self._next_seq_locked()
        _broadcast("audio_level", {"level": round(clamped, 3), "seq": seq, "voice_session_id": vsid})

    def _start_lease_watchdog_locked(self) -> None:
        if self._watchdog_stop is not None:
            self._watchdog_stop.set()
        stop_ev = threading.Event()
        self._watchdog_stop = stop_ev
        self._watchdog_thread = threading.Thread(
            target=self._lease_watchdog_loop,
            args=(stop_ev,),
            daemon=True,
            name="DesktopVoiceLeaseWatchdog",
        )
        self._watchdog_thread.start()

    def _lease_watchdog_loop(self, stop_ev: threading.Event) -> None:
        while not stop_ev.wait(timeout=1.0):
            expired = False
            with self._lock:
                if not self._active or stop_ev.is_set():
                    break
                busy_turn = self._state in (
                    VoiceState.PROCESSING,
                    VoiceState.ACTING,
                    VoiceState.PERFORMING_TASK,
                    VoiceState.SPEAKING,
                )
                if not busy_turn and self._owner_client_id and time.monotonic() > self._lease_expires_at:
                    expired = True
            if expired:
                logger.warning("[DESKTOP_VOICE] Voice lease expired; stopping orphan microphone capture.")
                self.stop(force=True, reason="Frontend voice lease expired")
                break

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            mic_capturing = self._is_mic_capturing_locked()
            effective_state = self._state
            if not self._active and effective_state in (VoiceState.LISTENING, VoiceState.STARTING):
                effective_state = VoiceState.IDLE
            return {
                "active": self._active,
                "paused": self._paused,
                "mic_capturing": mic_capturing,
                "state": effective_state.value,
                "message": self._state_message,
                "session_id": self._session_id,
                "owner_client_id": self._owner_client_id,
                "voice_session_id": self._voice_session_id,
                "seq": self._seq,
                "audio_level": self._last_audio_level if mic_capturing else 0.0,
                "wake_word_enabled": self._wake_word_enabled,
                "awake": self._awake,
                "last_error": self._last_error,
            }

    def heartbeat(self, client_id: str | None = None) -> dict[str, Any]:
        """Refresh the active microphone session lease for the owning frontend client."""
        clean_cid = (client_id or "").strip() or None
        with self._lock:
            if self._active and (
                not self._owner_client_id or not clean_cid or self._owner_client_id == clean_cid
            ):
                self._lease_expires_at = time.monotonic() + self._lease_ttl_seconds
            return self.get_status()

    def on_client_disconnected(self, client_id: str) -> bool:
        """Stop voice capture if the disconnecting client owns the active microphone session."""
        clean_cid = (client_id or "").strip()
        if not clean_cid:
            return False
        with self._lock:
            if not self._active or self._owner_client_id != clean_cid:
                return False
        logger.info("[DESKTOP_VOICE] Owning frontend '%s' disconnected; stopping microphone.", clean_cid)
        self.stop(client_id=clean_cid, reason="Frontend disconnected")
        return True

    def start(
        self,
        session_id: str | None = None,
        *,
        client_id: str | None = None,
    ) -> dict[str, Any]:
        """Start (or adopt/wake) the single full-duplex desktop voice listening session."""
        sec = get_security_manager()
        if sec.is_blackout:
            raise PrivacyBlackoutError("Voice capture is prohibited in BLACKOUT mode.")

        clean_cid = (client_id or "").strip() or None

        with self._lock:
            if session_id:
                self._session_id = session_id.strip() or self._session_id
            self._last_error = None
            self._ensure_components()

            # Single active session enforcement:
            # If already active and microphone is live, transfer/refresh lease without spawning a duplicate stream.
            if self._active and not self._paused:
                if clean_cid:
                    self._owner_client_id = clean_cid
                self._lease_expires_at = time.monotonic() + self._lease_ttl_seconds
                return self.get_status()

            if self._active and self._paused:
                self._paused = False
                if clean_cid:
                    self._owner_client_id = clean_cid
                self._lease_expires_at = time.monotonic() + self._lease_ttl_seconds
                if self._stt:
                    self._stt.reset_cancel()
                try:
                    self._voice_engine.start_full_duplex()
                    self._voice_engine.set_listening_mode(True)
                except Exception as exc:
                    self._active = False
                    self._paused = False
                    self._owner_client_id = None
                    self._voice_session_id = None
                    self._last_error = str(exc)
                    self._on_voice_state_change(VoiceState.ERROR, f"Microphone unavailable: {exc}")
                    return self.get_status()
                self._resume_event.set()
                self._start_lease_watchdog_locked()
                return self.get_status()

            # Fresh voice session
            self._run_generation += 1
            gen = self._run_generation
            self._voice_session_id = f"vs_{uuid.uuid4().hex[:12]}"
            self._owner_client_id = clean_cid
            self._lease_expires_at = time.monotonic() + self._lease_ttl_seconds
            self._stop_event.clear()
            self._paused = False
            self._resume_event.set()
            if self._stt:
                self._stt.reset_cancel()

            self._active = True
            self._awake = not self._wake_word_enabled
            self._last_active_ts = time.monotonic()
            try:
                if self._wake_word_enabled and self._start_offline_wake_word_locked():
                    self._on_voice_state_change(
                        VoiceState.IDLE, 'Offline wake-word standby ("Hey Luck")'
                    )
                else:
                    self._awake_event.set()
                    self._voice_engine.start_full_duplex()
                    self._voice_engine.set_listening_mode(self._awake)
                    if self._wake_word_enabled:
                        self._on_voice_state_change(VoiceState.LISTENING, 'Listening for "Hey Luck"...')
            except Exception as exc:
                self._stop_offline_wake_word_locked()
                self._active = False
                self._owner_client_id = None
                self._voice_session_id = None
                self._last_error = str(exc)
                self._on_voice_state_change(VoiceState.ERROR, f"Microphone unavailable: {exc}")
                return self.get_status()

            self._start_lease_watchdog_locked()
            self._worker_thread = threading.Thread(
                target=self._voice_loop,
                args=(gen,),
                daemon=True,
                name="DesktopVoiceWorker",
            )
            self._worker_thread.start()
            return self.get_status()

    def pause(self, *, client_id: str | None = None) -> dict[str, Any]:
        """Pause microphone capture and release active audio stream cleanly."""
        clean_cid = (client_id or "").strip() or None
        with self._lock:
            if not self._active:
                return self.get_status()
            if clean_cid and self._owner_client_id and clean_cid != self._owner_client_id:
                return self.get_status()

            self._paused = True
            self._last_audio_level = 0.0
            self._resume_event.clear()
            self._awake_event.set()
            self._stop_offline_wake_word_locked()
            if self._stt:
                try:
                    self._stt.cancel()
                except Exception:
                    pass
            if self._voice_engine:
                try:
                    self._voice_engine.interrupt_playback()
                    self._voice_engine.stop_full_duplex()
                except Exception:
                    pass
                self._on_voice_state_change(VoiceState.IDLE, "Microphone sleeping")
            if self._tts:
                try:
                    self._tts.stop()
                except Exception:
                    pass
            return self.get_status()

    def stop(
        self,
        *,
        client_id: str | None = None,
        force: bool = False,
        reason: str = "Standby",
    ) -> dict[str, Any]:
        """Stop desktop voice loop and release all microphone/TTS hardware resources cleanly."""
        clean_cid = (client_id or "").strip() or None
        with self._lock:
            if (
                not force
                and clean_cid
                and self._owner_client_id
                and clean_cid != self._owner_client_id
            ):
                # Ignore stop requests from stale/other windows that do not own the active mic
                return self.get_status()

            self._run_generation += 1
            self._active = False
            self._paused = False
            self._last_audio_level = 0.0
            self._owner_client_id = None
            self._voice_session_id = None
            self._lease_expires_at = 0.0
            self._stop_event.set()
            self._resume_event.set()
            self._awake_event.set()
            self._stop_offline_wake_word_locked()
            if self._watchdog_stop is not None:
                self._watchdog_stop.set()
                self._watchdog_stop = None

            if self._stt:
                try:
                    self._stt.cancel()
                except Exception:
                    pass
            if self._voice_engine:
                try:
                    self._voice_engine.set_listening_mode(False)
                    self._voice_engine.interrupt_playback()
                    self._voice_engine.stop_full_duplex()
                except Exception:
                    pass
            if self._tts:
                try:
                    self._tts.stop()
                except Exception:
                    pass

            self._on_voice_state_change(VoiceState.IDLE, reason)
            return self.get_status()

    def bind_session(self, session_id: str | None, *, client_id: str | None = None) -> None:
        """Synchronize the active UI session UUID onto the desktop voice controller safely."""
        clean_sid = (session_id or "").strip() or None
        clean_cid = (client_id or "").strip() or None
        with self._lock:
            if (
                clean_cid
                and self._owner_client_id
                and clean_cid != self._owner_client_id
            ):
                return
            if clean_sid:
                self._session_id = clean_sid

    def set_wake_word_enabled(self, enabled: bool) -> dict[str, Any]:
        """Enable or disable 'Hey Luck' wake-word gating dynamically."""
        with self._lock:
            self._wake_word_enabled = bool(enabled)
            if not self._wake_word_enabled:
                self._stop_offline_wake_word_locked()
                self._awake = True
                self._awake_event.set()
                self._last_active_ts = time.monotonic()
                if self._active and not self._paused and self._voice_engine:
                    try:
                        self._voice_engine.start_full_duplex()
                    except Exception:
                        pass
                    self._voice_engine.set_listening_mode(True)
                    if self._state in (VoiceState.LISTENING, VoiceState.IDLE):
                        self._on_voice_state_change(VoiceState.LISTENING, "Listening...")
                elif self._voice_engine:
                    self._voice_engine.set_listening_mode(True)
            else:
                self._awake = False
                if self._active and not self._paused:
                    if self._start_offline_wake_word_locked():
                        if self._voice_engine:
                            try:
                                self._voice_engine.set_listening_mode(False)
                                self._voice_engine.stop_full_duplex()
                            except Exception:
                                pass
                        self._on_voice_state_change(
                            VoiceState.IDLE, 'Offline wake-word standby ("Hey Luck")'
                        )
                    else:
                        self._awake_event.set()
                        if self._voice_engine:
                            self._voice_engine.set_listening_mode(False)
                        if self._state == VoiceState.LISTENING:
                            self._on_voice_state_change(
                                VoiceState.LISTENING, 'Listening for "Hey Luck"...'
                            )
                else:
                    if self._voice_engine:
                        self._voice_engine.set_listening_mode(False)
            return self.get_status()

    def interrupt(self) -> dict[str, Any]:
        """Interrupt active TTS playback immediately and stay awake for the next utterance."""
        with self._lock:
            self._interrupt_gen += 1
            if self._active and not self._paused:
                self._awake = True
                self._last_active_ts = time.monotonic()
            if self._voice_engine:
                try:
                    self._voice_engine.set_listening_mode(True)
                    self._voice_engine.interrupt_playback()
                except Exception:
                    pass
            if self._tts:
                try:
                    self._tts.stop()
                except Exception:
                    pass
            if self._active and not self._paused:
                if self._voice_engine is not None:
                    self._voice_engine.set_state(VoiceState.LISTENING, "Listening...")
                    if getattr(self._voice_engine, "_on_state_change", None) != self._on_voice_state_change:
                        self._on_voice_state_change(VoiceState.LISTENING, "Listening...")
                else:
                    self._on_voice_state_change(VoiceState.LISTENING, "Listening...")
            else:
                self._on_voice_state_change(VoiceState.IDLE, "Standby")
            return self.get_status()

    def speak(self, text: str, *, language: str | None = None, bg: bool = True) -> dict[str, Any]:
        """Speak text on the desktop speakers via RealTimeVoiceEngine / TTSService."""
        sec = get_security_manager()
        if sec.is_blackout:
            raise PrivacyBlackoutError("Speech output is blocked in BLACKOUT mode.")
        cleaned = (text or "").strip()
        if not cleaned:
            return self.get_status()
        with self._lock:
            self._ensure_components()
            self._voice_engine.speak(cleaned, bg=bg, language=language)
            return self.get_status()

    def _voice_loop(self, generation: int) -> None:
        from frontend.services.stt_service import STTServiceCancelled, STTServiceError

        orchestrator = get_chat_orchestrator()
        while True:
            with self._lock:
                if not self._active or self._stop_event.is_set() or generation != self._run_generation:
                    break
                is_paused = self._paused

            if is_paused:
                self._resume_event.wait(timeout=0.2)
                continue

            # Return to wake-word standby after inactivity in wake-word mode
            with self._lock:
                if (
                    self._wake_word_enabled
                    and self._awake
                    and self._last_active_ts > 0
                    and (time.monotonic() - self._last_active_ts) > self._wake_idle_timeout_sec
                    and self._state == VoiceState.LISTENING
                ):
                    self._awake = False
                    if self._start_offline_wake_word_locked():
                        if self._voice_engine:
                            try:
                                self._voice_engine.set_listening_mode(False)
                                self._voice_engine.stop_full_duplex()
                            except Exception:
                                pass
                        self._on_voice_state_change(
                            VoiceState.IDLE, 'Offline wake-word standby ("Hey Luck")'
                        )
                    else:
                        if self._voice_engine:
                            self._voice_engine.set_listening_mode(False)
                        self._on_voice_state_change(
                            VoiceState.LISTENING, 'Listening for "Hey Luck"...'
                        )

                wait_offline = (
                    self._wake_word_enabled
                    and not self._awake
                    and self._using_offline_wake_word
                )

            if wait_offline:
                self._awake_event.wait(timeout=0.2)
                continue

            try:
                tracker = LatencyTracker()
                tracker.start_turn()
                is_barge = (
                    self._voice_engine.consume_barge_in_flag()
                    if hasattr(self._voice_engine, "consume_barge_in_flag")
                    else False
                )

                t_stt = time.perf_counter()
                user_text = self._stt.listen_once(
                    audio_input=getattr(self._voice_engine, "_audio_input", None),
                    vad=getattr(self._voice_engine, "_vad", None),
                    is_barge_in=is_barge,
                )

                with self._lock:
                    if not self._active or self._paused or generation != self._run_generation:
                        continue
                    wake_enabled = self._wake_word_enabled
                    currently_awake = self._awake

                raw_text = (user_text or "").strip()
                if not raw_text:
                    continue

                detected_lang = getattr(self._stt, "last_detected_language", None)
                tracker.record_stt(time.perf_counter() - t_stt)

                if self._voice_engine.state == VoiceState.SPEAKING or getattr(
                    self._voice_engine, "has_active_task", False
                ):
                    self._voice_engine.interrupt_playback()

                # Wake-word gating ("Hey Luck")
                wake_res = self._wake_word_detector.detect(raw_text)
                if wake_enabled and not currently_awake:
                    if not wake_res.detected:
                        logger.info(
                            "[WAKE] Heard in standby (no 'Hey Luck' match): '%s'", raw_text
                        )
                        continue
                    logger.info(
                        "[WAKE] Activated by '%s' (command='%s')",
                        wake_res.wake_phrase,
                        wake_res.remaining_command,
                    )
                    with self._lock:
                        self._awake = True
                        self._last_active_ts = time.monotonic()
                        if self._voice_engine:
                            self._voice_engine.set_listening_mode(True)
                    if not wake_res.remaining_command:
                        self._voice_engine.speak(
                            "Yes, I'm listening.",
                            bg=False,
                            language=detected_lang,
                        )
                        with self._lock:
                            self._last_active_ts = time.monotonic()
                        continue
                    command_text = wake_res.remaining_command
                else:
                    # Handle voice sleep command when wake-word mode is enabled
                    if wake_enabled and self._wake_word_detector.is_sleep_command(raw_text):
                        with self._lock:
                            self._awake = False
                            if self._voice_engine:
                                self._voice_engine.set_listening_mode(False)
                        self._voice_engine.speak(
                            "Going to standby. Say Hey Luck whenever you need me.",
                            bg=False,
                            language=detected_lang,
                        )
                        with self._lock:
                            if self._start_offline_wake_word_locked():
                                if self._voice_engine:
                                    try:
                                        self._voice_engine.stop_full_duplex()
                                    except Exception:
                                        pass
                                self._on_voice_state_change(
                                    VoiceState.IDLE, 'Offline wake-word standby ("Hey Luck")'
                                )
                        continue
                    # Strip leading "Hey Luck" prefix if user repeated it while already awake
                    command_text = (
                        wake_res.remaining_command
                        if wake_res.detected and wake_res.remaining_command
                        else raw_text
                    )
                    with self._lock:
                        self._last_active_ts = time.monotonic()

                with self._lock:
                    turn_interrupt_gen = self._interrupt_gen
                engine_interrupt_gen = (
                    self._voice_engine.interrupt_generation
                    if hasattr(self._voice_engine, "interrupt_generation")
                    else None
                )

                sid = self._session_id or "default"
                _broadcast(
                    "transcript_user",
                    {
                        "text": command_text,
                        "language": detected_lang,
                        "session_id": sid,
                        "voice_session_id": self._voice_session_id,
                    },
                )
                self._voice_engine.set_state(VoiceState.PROCESSING, "Thinking...")

                t_llm = time.perf_counter()
                reply = orchestrator.handle(
                    command_text,
                    session_id=sid,
                    language=detected_lang,
                    fast_path=True,
                )
                tools_used = orchestrator.get_last_tools_executed(sid)
                tracker.record_llm(time.perf_counter() - t_llm)

                with self._lock:
                    if not self._active or generation != self._run_generation:
                        break
                    interrupted_during_llm = self._interrupt_gen != turn_interrupt_gen
                    self._last_active_ts = time.monotonic()

                if tools_used:
                    self._voice_engine.set_state(
                        VoiceState.PERFORMING_TASK,
                        f"Executed: {', '.join(tools_used)}",
                    )

                viz_intent = detect_visualization_intent(command_text, reply).model_dump()
                _broadcast(
                    "assistant_reply",
                    {
                        "text": reply,
                        "tools_used": tools_used,
                        "session_id": sid,
                        "user_text": command_text,
                        "visualization_intent": viz_intent,
                        "voice_session_id": self._voice_session_id,
                    },
                )

                if interrupted_during_llm:
                    logger.info("[BARGE] Skipping TTS for turn interrupted during processing.")
                    continue

                t_tts = time.perf_counter()
                speak_kwargs: dict[str, Any] = {"bg": False, "language": detected_lang}
                if isinstance(engine_interrupt_gen, int):
                    speak_kwargs["cancel_generation"] = engine_interrupt_gen
                self._voice_engine.speak(reply, **speak_kwargs)
                with self._lock:
                    self._last_active_ts = time.monotonic()
                tracker.record_first_audio(time.perf_counter() - t_tts)
                tracker.build_report()

            except STTServiceCancelled:
                self._resume_event.wait(timeout=0.2)
            except STTServiceError as exc:
                with self._lock:
                    self._last_error = str(exc)
                self._stop_event.wait(timeout=0.25)
            except PrivacyBlackoutError:
                self.stop(force=True, reason="BLACKOUT privacy mode active")
                break
            except Exception as exc:  # noqa: BLE001
                logger.warning("Desktop voice loop error: %s", exc)
                with self._lock:
                    self._last_error = str(exc)
                    still_live = self._active and not self._paused and generation == self._run_generation
                if still_live and self._voice_engine:
                    self._voice_engine.set_state(VoiceState.ERROR, str(exc))
                self._stop_event.wait(timeout=0.6)
            finally:
                with self._lock:
                    should_listen = (
                        self._active
                        and not self._paused
                        and generation == self._run_generation
                        and self._voice_engine is not None
                        and not getattr(self._voice_engine, "has_active_task", False)
                    )
                if should_listen and self._voice_engine:
                    with self._lock:
                        offline_standby = (
                            self._wake_word_enabled
                            and not self._awake
                            and self._using_offline_wake_word
                        )
                        wake_waiting = self._wake_word_enabled and not self._awake
                    if not offline_standby:
                        listen_msg = 'Listening for "Hey Luck"...' if wake_waiting else "Listening..."
                        self._voice_engine.set_state(VoiceState.LISTENING, listen_msg)


_desktop_voice_lock = threading.Lock()
_desktop_voice_controller: DesktopVoiceController | None = None


def get_desktop_voice_controller() -> DesktopVoiceController:
    """Return singleton DesktopVoiceController instance."""
    global _desktop_voice_controller
    with _desktop_voice_lock:
        if _desktop_voice_controller is None:
            _desktop_voice_controller = DesktopVoiceController()
        return _desktop_voice_controller


def reset_desktop_voice_controller() -> None:
    """Stop and reset the global DesktopVoiceController (used in tests)."""
    global _desktop_voice_controller
    with _desktop_voice_lock:
        if _desktop_voice_controller is not None:
            try:
                _desktop_voice_controller.stop(force=True)
            except Exception:
                pass
            _desktop_voice_controller = None
