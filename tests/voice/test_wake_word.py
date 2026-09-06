"""Unit tests for 'Hey Luck' Wake Word Detection & Keyword Spotting (Phase 3 - Lesson 3)."""

import unittest
from unittest.mock import MagicMock

from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.voice.streaming_tts import ElevenLabsStreamingTTS
from backend.voice.voice_engine import RealTimeVoiceEngine
from backend.voice.wake_word import WakeWordDetector


class TestWakeWordDetection(unittest.TestCase):
    """Test suite covering local keyword spotting for 'Hey Luck'."""

    def setUp(self) -> None:
        self.detector = WakeWordDetector()
        self.mock_orchestrator = MagicMock(spec=ChatOrchestrator)
        self.mock_orchestrator.handle_stream.side_effect = lambda msg, session_id=None: iter(["Project opened!"])
        self.mock_tts = MagicMock(spec=ElevenLabsStreamingTTS)
        self.mock_tts.stream_text.return_value = iter([b"chunk"])

        self.engine = RealTimeVoiceEngine(
            orchestrator=self.mock_orchestrator,
            streaming_tts=self.mock_tts,
            wake_word_detector=self.detector,
        )

    def test_standalone_wake_word(self) -> None:
        """Saying 'Hey Luck' must trigger detection and activate listening mode."""
        res = self.detector.detect("Hey Luck")
        self.assertTrue(res.detected)
        self.assertEqual(res.wake_phrase.lower(), "hey luck")

    def test_embedded_wake_word_command(self) -> None:
        """'Hey Luck, open my project.' must detect wake word and extract remaining command."""
        res = self.detector.detect("Hey Luck, open my project.")
        self.assertTrue(res.detected)
        self.assertEqual(res.remaining_command, "open my project")

    def test_normal_speech_without_wake_word_ignored(self) -> None:
        """Normal speech in IDLE mode without wake word must be ignored cleanly."""
        res = self.engine.process_turn_with_wake_word("What is the weather today?")
        self.assertEqual(res["status"], "ignored_idle")
        self.assertFalse(res["wake_word_detected"])
        self.mock_orchestrator.handle_stream.assert_not_called()

    def test_background_noise_ignored(self) -> None:
        """Background noise or random conversation must not trigger activation."""
        res = self.detector.detect("please pass the salt")
        self.assertFalse(res.detected)

    def test_phonetic_variations(self) -> None:
        """Phonetic near matches like 'Hi Luck' or 'Hey Look' must trigger detection."""
        self.assertTrue(self.detector.detect("Hi Luck").detected)
        self.assertTrue(self.detector.detect("Hey Look").detected)
        self.assertTrue(self.detector.detect("Hello Luck").detected)

    def test_engine_state_machine_transition(self) -> None:
        """IDLE engine must transition to active listening mode upon wake word."""
        self.assertFalse(self.engine.is_active_listening)
        res = self.engine.process_turn_with_wake_word("Hey Luck, open my project.")
        self.assertTrue(self.engine.is_active_listening)
        self.assertTrue(res["wake_word_detected"])


if __name__ == "__main__":
    unittest.main()
