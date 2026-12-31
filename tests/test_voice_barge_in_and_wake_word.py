"""Focused tests for voice barge-in interruption and 'Hey Luck' wake-word detection."""

from __future__ import annotations

import struct
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.security import (
    get_token_manager,
    reset_rate_limiter,
    reset_security_manager,
    reset_token_manager,
)
from backend.voice.desktop_voice_session import (
    DesktopVoiceController,
    reset_desktop_voice_controller,
)
from backend.voice.vad import VoiceActivityDetector
from backend.voice.voice_engine import RealTimeVoiceEngine
from backend.voice.voice_state import VoiceState
from backend.voice.wake_word import (
    DEFAULT_OWW_MODEL_FALLBACK,
    OpenWakeWordWorker,
    WakeWordDetector,
    resolve_wake_word_model,
)
from frontend.services.tts_service import TTSService


def _pcm_frame(amplitude: int, samples: int = 480) -> bytes:
    """Create a 16-bit mono PCM frame with constant amplitude (approx RMS == amplitude)."""
    return struct.pack(f"<{samples}h", *([amplitude] * samples))


@pytest.fixture(autouse=True)
def _reset():
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()
    reset_desktop_voice_controller()
    yield
    reset_desktop_voice_controller()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()


class TestVADBargeInThresholds:
    def test_speaker_echo_does_not_false_trigger_mid_sentence(self) -> None:
        vad = VoiceActivityDetector()
        for echo_amp in (160, 450, 650):
            vad.reset()
            results = [
                vad.is_speech(_pcm_frame(echo_amp), speaker_is_playing=True) for _ in range(10)
            ]
            assert not any(results), f"Echo amplitude {echo_amp} should not cut off TTS"

    def test_deliberate_user_speech_triggers_barge_in_during_playback(self) -> None:
        vad = VoiceActivityDetector()
        speech_frame = _pcm_frame(950)
        results = [vad.is_speech(speech_frame, speaker_is_playing=True) for _ in range(6)]
        assert results[-1] is True
        assert vad.get_effective_onset(speaker_is_playing=True) == 850.0


class TestBargeInEngineAndTTS:
    def test_voice_engine_interrupts_playback_on_deliberate_speech_during_active_audio(self) -> None:
        tts_mock = MagicMock()
        tts_mock.is_playing = True
        engine = RealTimeVoiceEngine(
            orchestrator=MagicMock(),
            tts_service=tts_mock,
        )
        engine.set_state(VoiceState.SPEAKING, "Speaking response")

        speech_frame = _pcm_frame(950)
        for _ in range(6):
            engine._on_audio_frame_captured(speech_frame)

        assert engine.state == VoiceState.INTERRUPTED
        assert engine.consume_barge_in_flag() is True
        tts_mock.stop.assert_called_once()

    def test_voice_engine_does_not_interrupt_before_audio_starts_playing(self) -> None:
        tts_mock = MagicMock()
        tts_mock.is_playing = False
        engine = RealTimeVoiceEngine(
            orchestrator=MagicMock(),
            tts_service=tts_mock,
        )
        engine.set_state(VoiceState.SPEAKING, "Synthesizing response")

        loud_frame = _pcm_frame(1100)
        for _ in range(8):
            engine._on_audio_frame_captured(loud_frame)

        assert engine.state == VoiceState.SPEAKING
        tts_mock.stop.assert_not_called()

    def test_voice_engine_ignores_echo_burst_during_initial_grace_window(self) -> None:
        import time

        tts_mock = MagicMock()
        tts_mock.is_playing = True
        engine = RealTimeVoiceEngine(
            orchestrator=MagicMock(),
            tts_service=tts_mock,
        )
        engine.set_state(VoiceState.SPEAKING, "Speaking response")
        engine._speak_started_at = time.monotonic()

        loud_frame = _pcm_frame(1000)
        for _ in range(6):
            engine._on_audio_frame_captured(loud_frame)

        assert engine.state == VoiceState.SPEAKING
        tts_mock.stop.assert_not_called()

    def test_stale_speak_skipped_when_interrupted_before_playback(self) -> None:
        tts_mock = MagicMock()
        tts_mock.cancel_generation = 0
        engine = RealTimeVoiceEngine(
            orchestrator=MagicMock(),
            tts_service=tts_mock,
        )
        pre_interrupt_gen = engine.interrupt_generation
        engine.interrupt_playback()
        engine.speak("Should be skipped", bg=False, cancel_generation=pre_interrupt_gen)
        tts_mock.speak.assert_not_called()

    def test_tts_service_stop_bumps_cancel_generation_and_skips_stale_call(self) -> None:
        tts = TTSService()
        gen_before = tts.cancel_generation
        tts.stop()
        assert tts.cancel_generation == gen_before + 1
        # Must return immediately without touching playback engines
        tts.speak("Stale text", cancel_generation=gen_before)


class TestWakeWordDetector:
    @pytest.mark.parametrize(
        ("phrase", "expected_cmd"),
        [
            ("Hey Luck, what time is it?", "what time is it"),
            ("Hey, Luck, open Chrome", "open Chrome"),
            ("hey, luck.", ""),
            ("hey luck", ""),
            ("Hi Luck open chrome", "open chrome"),
            ("Okay Luck set a timer", "set a timer"),
            ("hay luck check weather", "check weather"),
            ("hey lak tell me a joke", "tell me a joke"),
            ("హే లక్ టైమ్ ఎంత", "టైమ్ ఎంత"),
            ("హే, లాక్", ""),
            ("हे लक समय बताओ", "समय बताओ"),
        ],
    )
    def test_detects_wake_word_variants_and_strips_command(self, phrase: str, expected_cmd: str) -> None:
        detector = WakeWordDetector()
        res = detector.detect(phrase)
        assert res.detected is True
        assert res.remaining_command == expected_cmd

    def test_ignores_unrelated_speech_and_recognizes_sleep_commands(self) -> None:
        detector = WakeWordDetector()
        assert detector.detect("Good morning everyone").detected is False
        assert detector.is_sleep_command("go to sleep") is True
        assert detector.is_sleep_command("Hey Luck, stop listening") is True
        assert detector.is_sleep_command("what is the weather") is False

    def test_engine_bare_wake_word_greets_without_calling_llm(self) -> None:
        orch = MagicMock()
        engine = RealTimeVoiceEngine(orchestrator=orch, tts_service=None)
        engine.set_listening_mode(False)

        ignored = engine.process_turn_with_wake_word("random room chatter", enable_tts=False)
        assert ignored["status"] == "ignored_idle"
        assert ignored["wake_word_detected"] is False
        orch.handle.assert_not_called()

        woken = engine.process_turn_with_wake_word("Hey Luck", enable_tts=False)
        assert woken["status"] == "woken"
        assert woken["wake_word_detected"] is True
        assert engine.is_active_listening is True
        orch.handle.assert_not_called()


class TestDesktopVoiceWakeWordAndInterruptAPI:
    def test_desktop_controller_wake_word_toggle_and_interrupt_keeps_awake(self) -> None:
        ctrl = DesktopVoiceController()
        ctrl._tts = MagicMock()
        ctrl._voice_engine = MagicMock()
        ctrl._active = True
        ctrl._paused = False

        status_on = ctrl.set_wake_word_enabled(True)
        assert status_on["wake_word_enabled"] is True
        assert status_on["awake"] is False

        status_interrupt = ctrl.interrupt()
        assert status_interrupt["awake"] is True
        ctrl._voice_engine.interrupt_playback.assert_called_once()
        ctrl._tts.stop.assert_called_once()

        status_off = ctrl.set_wake_word_enabled(False)
        assert status_off["wake_word_enabled"] is False
        assert status_off["awake"] is True

    def test_wake_word_endpoint(self) -> None:
        token, _ = get_token_manager().issue_token(subject="desktop", scope="desktop", owner="local")
        client = TestClient(app, headers={"Authorization": f"Bearer {token}"})

        resp_on = client.post("/api/v1/voice/wake-word", json={"enabled": True})
        assert resp_on.status_code == 200
        assert resp_on.json()["wake_word_enabled"] is True
        assert resp_on.json()["awake"] is False

        resp_off = client.post("/api/v1/voice/wake-word", json={"enabled": False})
        assert resp_off.status_code == 200
        assert resp_off.json()["wake_word_enabled"] is False
        assert resp_off.json()["awake"] is True


class TestOpenWakeWordWorker:
    def test_resolve_wake_word_model_custom_path_and_fallback(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        custom_model = tmp_path / "hey_luck.onnx"
        custom_model.write_bytes(b"fake-onnx")
        monkeypatch.setenv("WAKE_WORD_MODEL_PATH", str(custom_model))
        models, is_custom = resolve_wake_word_model()
        assert is_custom is True
        assert models == [str(custom_model)]

        monkeypatch.setenv("WAKE_WORD_MODEL_PATH", str(tmp_path / "missing.onnx"))
        models_fb, is_custom_fb = resolve_wake_word_model()
        assert is_custom_fb is False
        assert models_fb == [DEFAULT_OWW_MODEL_FALLBACK]

    def test_threshold_and_cooldown_debounce_prevent_double_trigger(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_now = [10.0]
        monkeypatch.setattr("backend.voice.wake_word.time.monotonic", lambda: fake_now[0])

        class _FakeModel:
            def __init__(self, scores: list[float]) -> None:
                self._scores = list(scores)
                self.reset_calls = 0

            def predict(self, _chunk):
                return {"hey_luck": self._scores.pop(0)}

            def reset(self) -> None:
                self.reset_calls += 1

        events: list[tuple[str, float]] = []
        fake_model = _FakeModel([0.35, 0.72, 0.85, 0.80])
        worker = OpenWakeWordWorker(
            on_detected=lambda name, score: events.append((name, score)),
            threshold=0.5,
            cooldown_sec=2.0,
            model=fake_model,
        )

        # Below threshold
        assert worker.process_audio_chunk(b"")[0] is False
        # Crosses threshold -> triggers
        assert worker.process_audio_chunk(b"")[0] is True
        # Within 2.0s cooldown -> debounced
        fake_now[0] = 11.2
        assert worker.process_audio_chunk(b"")[0] is False
        # Past cooldown -> triggers again
        fake_now[0] = 12.5
        assert worker.process_audio_chunk(b"")[0] is True

        assert len(events) == 2
        assert events[0][0] == "hey_luck"
        assert fake_model.reset_calls == 2

    def test_blackout_blocks_offline_wake_word_start(self) -> None:
        from backend.security import PrivacyBlackoutError, PrivacyMode, get_security_manager

        sec = get_security_manager()
        prev = sec.privacy_mode
        try:
            sec.set_privacy_mode(PrivacyMode.BLACKOUT)
            worker = OpenWakeWordWorker(on_detected=lambda _n, _s: None)
            with pytest.raises(PrivacyBlackoutError):
                worker.start()
        finally:
            sec.set_privacy_mode(prev)

    def test_desktop_controller_offline_wake_handoff_emits_listening(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        emitted: list[tuple[str, dict]] = []
        monkeypatch.setattr(
            "backend.voice.desktop_voice_session._broadcast",
            lambda event_type, payload: emitted.append((event_type, payload)),
        )

        ctrl = DesktopVoiceController()
        ctrl._stt = MagicMock()
        ctrl._tts = MagicMock()
        ctrl._voice_engine = MagicMock()
        ctrl._active = True
        ctrl._paused = False
        ctrl._wake_word_enabled = True
        ctrl._awake = False
        ctrl._using_offline_wake_word = True
        ctrl._awake_event.clear()
        fake_worker = MagicMock()
        ctrl._wake_word_worker = fake_worker

        ctrl._on_offline_wake_detected("hey_luck", 0.88)

        assert ctrl._awake is True
        assert ctrl._awake_event.is_set() is True
        fake_worker.stop.assert_called_once()
        ctrl._voice_engine.start_full_duplex.assert_called_once()
        ctrl._voice_engine.set_listening_mode.assert_called_with(True)
        voice_states = [p for t, p in emitted if t == "voice_state"]
        assert len(voice_states) == 1
        assert voice_states[0]["state"] == VoiceState.LISTENING.value

        # Disabling wake word stops the offline worker
        ctrl.set_wake_word_enabled(False)
        assert ctrl._using_offline_wake_word is False
        assert fake_worker.stop.call_count >= 2
