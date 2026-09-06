"""Unit tests for Phase 3 Voice Engine Hardening, VoiceState machine, and Barge-In functionality."""

import unittest
from unittest.mock import MagicMock

from backend.voice.audio_input import AudioInput
from backend.voice.audio_queue import AudioPlaybackQueue, PlaybackState
from backend.voice.vad import VoiceActivityDetector
from backend.voice.voice_engine import RealTimeVoiceEngine
from backend.voice.voice_state import VoiceState


class TestVoiceStateHardening(unittest.TestCase):
    def setUp(self):
        self.mock_orchestrator = MagicMock()
        self.mock_audio_input = MagicMock(spec=AudioInput)
        self.mock_vad = MagicMock(spec=VoiceActivityDetector)
        self.audio_queue = AudioPlaybackQueue()

        self.engine = RealTimeVoiceEngine(
            orchestrator=self.mock_orchestrator,
            audio_queue=self.audio_queue,
            audio_input=self.mock_audio_input,
            vad=self.mock_vad,
        )

    def test_initial_state_and_full_duplex_start(self):
        self.assertEqual(self.engine.state, VoiceState.IDLE)
        self.engine.start_full_duplex()

        self.assertEqual(self.engine.state, VoiceState.LISTENING)
        self.mock_audio_input.start_listening.assert_called_once()

    def test_barge_in_interruption_behavior(self):
        self.engine.start_full_duplex()
        self.engine.set_state(VoiceState.SPEAKING, "Playing response")

        # Initial request ID
        old_req_id = self.audio_queue.active_request_id

        # Trigger interruption
        self.engine.interrupt_playback()

        self.assertEqual(self.engine.state, VoiceState.INTERRUPTED)
        self.assertNotEqual(self.audio_queue.active_request_id, old_req_id)
        self.assertEqual(self.audio_queue.state, PlaybackState.INTERRUPTED)

    def test_vad_frame_callback_triggers_barge_in_during_speaking(self):
        self.engine.start_full_duplex()
        self.engine.set_state(VoiceState.SPEAKING, "Playing audio response")

        # Mock VAD returning True (user speech detected)
        self.mock_vad.is_speech.return_value = True

        pcm_frame = b"\x00\x00" * 160
        self.engine._on_audio_frame_captured(pcm_frame)

        self.assertEqual(self.engine.state, VoiceState.INTERRUPTED)
        self.mock_vad.reset.assert_called_once()

    def test_stale_audio_chunk_rejection_after_interruption(self):
        old_req_id = self.audio_queue.start_new_request()
        self.engine.interrupt_playback()
        new_req_id = self.audio_queue.active_request_id

        # Attempt to enqueue chunk with old request ID
        accepted = self.audio_queue.enqueue_chunk(b"stale pcm data", request_id=old_req_id)
        self.assertFalse(accepted)

        # Enqueue chunk with new request ID
        accepted_new = self.audio_queue.enqueue_chunk(b"new pcm data", request_id=new_req_id)
        self.assertTrue(accepted_new)


if __name__ == "__main__":
    unittest.main()
