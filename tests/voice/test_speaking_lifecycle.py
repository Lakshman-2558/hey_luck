"""Unit tests verifying speaking lifecycle integrity (no premature return to LISTENING)."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from backend.voice.audio_input import AudioInput
from backend.voice.vad import VoiceActivityDetector
from backend.voice.voice_engine import RealTimeVoiceEngine
from backend.voice.voice_state import VoiceState
from frontend.services.tts_service import TTSService, TTSServiceError


class TestSpeakingLifecycle(unittest.TestCase):
    """Ensure assistant speaks instead of jumping straight back to LISTENING."""

    def test_stale_vad_speech_state_does_not_cancel_speak(self) -> None:
        """Stale VAD in_speech_state from prior user turn must be reset on speak()."""
        vad = VoiceActivityDetector(base_threshold=38.0, min_speech_frames=2, min_silence_frames=18)
        loud_frame = b"\x80\x1f" * 160  # ~8064 PCM amplitude
        silent_frame = b"\x00\x00" * 160

        # Simulate user speaking so engine's VAD enters in_speech_state=True
        vad.is_speech(loud_frame, speaker_is_playing=False)
        vad.is_speech(loud_frame, speaker_is_playing=False)
        self.assertTrue(vad.in_speech_state)

        mock_tts = MagicMock(spec=TTSService)
        mock_tts.is_playing = False
        mock_audio_input = MagicMock(spec=AudioInput)
        engine = RealTimeVoiceEngine(
            audio_input=mock_audio_input,
            vad=vad,
            tts_service=mock_tts,
        )

        states_seen: list[VoiceState] = []

        def fake_speak(text: str, **kwargs) -> None:
            states_seen.append(engine.state)
            # Simulate background silent audio frames arriving during synthesis/playback
            engine._on_audio_frame_captured(silent_frame)
            engine._on_audio_frame_captured(silent_frame)
            states_seen.append(engine.state)

        mock_tts.speak.side_effect = fake_speak

        engine.speak("Hello there!", bg=False)

        self.assertEqual(states_seen, [VoiceState.SPEAKING, VoiceState.SPEAKING])
        mock_tts.stop.assert_not_called()
        self.assertEqual(engine.state, VoiceState.LISTENING)

    def test_tts_service_falls_back_to_pyttsx3_when_edge_fails(self) -> None:
        """When primary edge TTS fails and wasn't cancelled, TTSService falls back to pyttsx3."""
        tts = TTSService()
        tts._engine_name = "edge"

        with patch.object(tts, "_speak_edge", side_effect=TTSServiceError("network down")) as mock_edge, \
             patch.object(tts, "_speak_pyttsx3") as mock_pyttsx3:
            tts.speak("Testing fallback speech")
            mock_edge.assert_called_once()
            mock_pyttsx3.assert_called_once_with("Testing fallback speech")

    def test_tts_service_does_not_fallback_when_stopped(self) -> None:
        """Cancelled edge TTS must not trigger pyttsx3 fallback."""
        tts = TTSService()
        tts._engine_name = "edge"

        def cancel_during_edge(text: str, *, language: str | None = None) -> None:
            tts.stop()
            raise TTSServiceError("cancelled")

        with patch.object(tts, "_speak_edge", side_effect=cancel_during_edge), \
             patch.object(tts, "_speak_pyttsx3") as mock_pyttsx3:
            tts.speak("Cancelled speech")
            mock_pyttsx3.assert_not_called()

    def test_pyttsx3_stops_immediately_on_interrupt(self) -> None:
        """Calling TTSService.stop() interrupts _speak_pyttsx3 mid-utterance."""
        import sys
        import threading
        import time

        tts = TTSService()
        tts._engine_name = "pyttsx3"

        mock_engine = MagicMock()
        mock_engine.connect.return_value = {"topic": "finished-utterance", "cb": lambda **kw: None}
        mock_engine.getProperty.return_value = []
        mock_pyttsx3_mod = MagicMock()
        mock_pyttsx3_mod.init.return_value = mock_engine

        err: list[Exception] = []

        def run_speak() -> None:
            try:
                tts.speak("Long sentence that should be interrupted mid-way.")
            except Exception as exc:  # noqa: BLE001
                err.append(exc)

        with patch.dict(sys.modules, {"pyttsx3": mock_pyttsx3_mod}):
            t = threading.Thread(target=run_speak, daemon=True)
            t.start()
            # Wait briefly until loop starts iterating
            deadline = time.perf_counter() + 1.0
            while not tts.is_playing and time.perf_counter() < deadline:
                time.sleep(0.01)
            self.assertTrue(tts.is_playing)

            tts.stop()
            t.join(timeout=1.0)

        self.assertFalse(t.is_alive())
        self.assertEqual(err, [])
        self.assertFalse(tts.is_playing)
        mock_engine.stop.assert_called()

    def test_telugu_voice_selection(self) -> None:
        """Telugu script or language tag resolves to te-IN-ShrutiNeural."""
        from frontend.services.language import edge_voice_for_text

        self.assertEqual(edge_voice_for_text("నమస్కారం, ఎలా ఉన్నారు?"), "te-IN-ShrutiNeural")
        self.assertEqual(edge_voice_for_text("Hello", language="te-IN"), "te-IN-ShrutiNeural")


if __name__ == "__main__":
    unittest.main()
