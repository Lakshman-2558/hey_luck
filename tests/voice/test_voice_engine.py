"""Unit tests for Real-Time Voice Engine & Audio Queue (Phase 3 - Lesson 1 & 2)."""

import time
import unittest
from unittest.mock import MagicMock, patch

from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.services.gemini_service import GeminiServiceError
from backend.voice.audio_queue import AudioPlaybackQueue, PlaybackState
from backend.voice.streaming_tts import ElevenLabsStreamingTTS, ElevenLabsStreamingTTSError
from backend.voice.voice_engine import RealTimeVoiceEngine


class TestAudioPlaybackQueue(unittest.TestCase):
    """Test suite for AudioPlaybackQueue thread safety & cancellation."""

    def test_enqueue_and_process_chunks(self) -> None:
        """Audio chunks pushed to queue must be received by output sink."""
        received: list[bytes] = []

        def mock_sink(chunk: bytes) -> None:
            received.append(chunk)

        audio_q = AudioPlaybackQueue(output_sink=mock_sink)
        req_id = audio_q.start_new_request()

        audio_q.enqueue_chunk(b"chunk1", request_id=req_id)
        audio_q.enqueue_chunk(b"chunk2", request_id=req_id)
        audio_q.finish_stream(request_id=req_id)

        time.sleep(0.3)
        self.assertIn(b"chunk1", received)
        self.assertIn(b"chunk2", received)

    def test_interruption_clears_queue(self) -> None:
        """Calling interrupt() must clear pending chunks immediately."""
        audio_q = AudioPlaybackQueue()
        req_id = audio_q.start_new_request()

        audio_q.enqueue_chunk(b"chunk1", request_id=req_id)
        audio_q.enqueue_chunk(b"chunk2", request_id=req_id)

        audio_q.interrupt()
        self.assertIn(audio_q.state, {PlaybackState.INTERRUPTED, PlaybackState.CANCELLED, PlaybackState.IDLE})


class TestElevenLabsStreamingTTS(unittest.TestCase):
    """Test suite for ElevenLabsStreamingTTS."""

    def test_missing_api_key_raises_streaming_error(self) -> None:
        """Unconfigured API key must raise ElevenLabsStreamingTTSError."""
        with patch("backend.voice.streaming_tts.get_settings") as mock_settings:
            mock_settings.return_value.elevenlabs_api_key = "your_elevenlabs_api_key_here"
            tts = ElevenLabsStreamingTTS()
            with self.assertRaises(ElevenLabsStreamingTTSError):
                list(tts.stream_text("Hello"))


class TestRealTimeVoiceEngine(unittest.TestCase):
    """Test suite for RealTimeVoiceEngine orchestration."""

    def setUp(self) -> None:
        self.mock_orchestrator = MagicMock(spec=ChatOrchestrator)
        self.mock_orchestrator.handle.return_value = "Hello Lakshman!"

        self.mock_tts = MagicMock(spec=ElevenLabsStreamingTTS)
        self.mock_tts.stream_text.return_value = iter([b"audio_chunk_1", b"audio_chunk_2"])

        self.received_audio: list[bytes] = []
        self.mock_queue = AudioPlaybackQueue(output_sink=lambda b: self.received_audio.append(b))

        self.engine = RealTimeVoiceEngine(
            orchestrator=self.mock_orchestrator,
            streaming_tts=self.mock_tts,
            audio_queue=self.mock_queue,
        )

    def test_process_turn_successful_flow(self) -> None:
        """Utterance must be sent to orchestrator and streamed to audio queue."""
        res = self.engine.process_turn("Hello Hey Luck")

        self.assertEqual(res["status"], "success")
        self.assertEqual(res["response_text"], "Hello Lakshman!")
        self.assertGreater(res["audio_chunks_sent"], 0)
        self.mock_orchestrator.handle.assert_called_once_with("Hello Hey Luck", session_id=None)

    def test_empty_speech_returns_empty_status(self) -> None:
        """Empty utterance must return empty_utterance status without calling orchestrator."""
        res = self.engine.process_turn("   ")
        self.assertEqual(res["status"], "empty_utterance")
        self.mock_orchestrator.handle.assert_not_called()

    def test_tts_failure_falls_back_to_text(self) -> None:
        """If streaming TTS fails, text response must still be returned safely."""
        self.mock_tts.stream_text.side_effect = ElevenLabsStreamingTTSError("Network error")

        res = self.engine.process_turn("Hello")
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["response_text"], "Hello Lakshman!")
        self.assertIsNotNone(res["tts_error"])

    def test_interruption_triggers_queue_cancel(self) -> None:
        """Calling interrupt_playback must invoke queue cancellation."""
        with patch.object(self.mock_queue, "interrupt") as mock_interrupt:
            self.engine.interrupt_playback()
            mock_interrupt.assert_called_once()


if __name__ == "__main__":
    unittest.main()
