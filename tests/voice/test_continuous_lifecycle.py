"""Test suite validating end-to-end continuous full-duplex hands-free voice lifecycle across turns."""

import math
import struct
import unittest
from unittest.mock import MagicMock

from backend.voice.voice_engine import RealTimeVoiceEngine
from backend.voice.voice_state import VoiceState
from frontend.services.stt_service import STTService


def _make_frames(num_frames: int = 10, amp: int = 6000) -> list[bytes]:
    pcm_frames: list[bytes] = []
    for _ in range(num_frames):
        pcm = bytearray()
        for i in range(480):
            val = int(amp * math.sin(2 * math.pi * 440 * i / 16000))
            pcm.extend(struct.pack("<h", val))
        pcm_frames.append(bytes(pcm))
    return pcm_frames


class TestContinuousVoiceLifecycle(unittest.TestCase):
    """Verify continuous voice capture and state machine across 16 consecutive turns including barge-in & tasks."""

    def setUp(self) -> None:
        self.mock_tts = MagicMock()
        self.mock_tts.is_playing = False
        self.engine = RealTimeVoiceEngine(tts_service=self.mock_tts)
        self.engine.start_full_duplex()
        self.stt = STTService(auto_initialize=False)
        self.stt._recognize_text = MagicMock(return_value="Continuous test sentence")
        self.speech_frames = _make_frames(10, 6000)
        self.silence_frames = _make_frames(25, 0)

    def tearDown(self) -> None:
        self.engine.stop_full_duplex()

    def _simulate_turn(self, utterance: str = "Continuous test sentence", has_task: bool = False) -> None:
        import threading
        import time

        def feed_speech():
            time.sleep(0.02)
            for f in self.speech_frames:
                self.engine._audio_input._audio_queue.put(f)
            for f in self.silence_frames:
                self.engine._audio_input._audio_queue.put(f)

        feeder = threading.Thread(target=feed_speech, daemon=True)
        feeder.start()

        is_barge = self.engine.consume_barge_in_flag()
        text = self.stt.listen_from_audio_input(
            self.engine._audio_input,
            vad=self.engine._vad,
            timeout=2.0,
            is_barge_in=is_barge,
        )
        self.assertEqual(text, utterance)

        # Processing lifecycle
        self.engine.set_state(VoiceState.PROCESSING, "Thinking...")
        if has_task:
            self.engine.set_state(VoiceState.PERFORMING_TASK, "Executing task...")
        self.engine.set_state(VoiceState.SPEAKING, "Speaking response...")
        self.engine.speak("Spoken response", bg=False)
        self.assertEqual(self.engine.state, VoiceState.LISTENING)

    def test_ten_turns_interruption_task_and_five_more_turns(self) -> None:
        """Requirement: Test 10 consecutive turns, interrupt TTS, speak new request, execute task, verify LISTENING, continue 5 more turns."""
        # 1. 10 Consecutive Turns
        for turn in range(1, 11):
            self.assertTrue(self.engine._audio_input.is_listening, f"Turn {turn}: Mic not listening before turn")
            self.assertEqual(self.engine.state, VoiceState.LISTENING, f"Turn {turn}: State not LISTENING before turn")
            self._simulate_turn(utterance="Continuous test sentence")
            self.assertTrue(self.engine._audio_input.is_listening, f"Turn {turn}: Mic not listening after turn")
            self.assertEqual(self.engine.state, VoiceState.LISTENING, f"Turn {turn}: State not LISTENING after turn")

        # 2. Interruption during TTS
        self.engine.set_state(VoiceState.SPEAKING, "Speaking long response...")
        self.mock_tts.is_playing = True

        # User speaks during TTS playback -> triggers barge-in
        for f in self.speech_frames:
            self.engine._on_audio_frame_captured(f)

        self.assertEqual(self.engine.state, VoiceState.INTERRUPTED)
        self.assertTrue(self.engine._barge_in_triggered)
        self.mock_tts.is_playing = False

        # 3. Speak a new request right after interruption + 4. Execute a task
        self._simulate_turn(utterance="Continuous test sentence", has_task=True)

        # 4. Verify it returns to LISTENING
        self.assertEqual(self.engine.state, VoiceState.LISTENING)
        self.assertTrue(self.engine._audio_input.is_listening)

        # 5. Continue for 5 more turns
        for turn in range(12, 17):
            self.assertTrue(self.engine._audio_input.is_listening, f"Turn {turn}: Mic not listening before turn")
            self.assertEqual(self.engine.state, VoiceState.LISTENING, f"Turn {turn}: State not LISTENING before turn")
            self._simulate_turn(utterance="Continuous test sentence")
            self.assertTrue(self.engine._audio_input.is_listening, f"Turn {turn}: Mic not listening after turn")
            self.assertEqual(self.engine.state, VoiceState.LISTENING, f"Turn {turn}: State not LISTENING after turn")


if __name__ == "__main__":
    unittest.main()

