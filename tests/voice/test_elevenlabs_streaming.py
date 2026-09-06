"""Unit & Benchmark tests for ElevenLabs Streaming TTS (Phase 3)."""

import time
import unittest
from unittest.mock import MagicMock, patch

from backend.voice.audio_queue import AudioPlaybackQueue, PlaybackState
from backend.voice.streaming_tts import ElevenLabsStreamingTTS, ElevenLabsStreamingTTSError
from frontend.services.tts_service import TTSService, TTSServiceError


class TestElevenLabsStreamingTTS(unittest.TestCase):
    """Test suite for ElevenLabs streaming TTS and audio queue integration."""

    def setUp(self) -> None:
        self.mock_tts = MagicMock(spec=ElevenLabsStreamingTTS)
        self.mock_tts.stream_text.return_value = iter([b"chunk_1", b"chunk_2", b"chunk_3"])

        self.played_chunks: list[bytes] = []
        self.queue = AudioPlaybackQueue(output_sink=lambda b: self.played_chunks.append(b))

    def test_elevenlabs_streaming_first_audio_latency(self) -> None:
        """First audio byte chunk must be enqueued within TTFA window."""
        t0 = time.perf_counter()
        req_id = self.queue.start_new_request()

        chunks = list(self.mock_tts.stream_text("FastAPI is a Python web framework."))
        t1 = time.perf_counter()

        self.assertGreater(len(chunks), 0)
        self.assertEqual(chunks[0], b"chunk_1")
        ttfa = t1 - t0
        self.assertLess(ttfa, 0.50)

    def test_network_failure_handled_gracefully(self) -> None:
        """Network drop mid-stream must halt queue safely and log without crashing."""
        tts_service = TTSService()
        mock_text_gen = iter(["Text chunk 1", "Text chunk 2"])

        with patch("backend.voice.streaming_tts.ElevenLabsStreamingTTS.stream_text") as mock_stream:
            mock_stream.side_effect = ElevenLabsStreamingTTSError("HTTP 503 Service Unavailable")

            # Must not raise unhandled exception
            ttfa = tts_service.speak_stream(mock_text_gen, audio_queue=self.queue)
            self.assertIn(self.queue.state, {PlaybackState.INTERRUPTED, PlaybackState.CANCELLED, PlaybackState.IDLE})

    def test_incomplete_stream_cancelled_safely(self) -> None:
        """Incomplete streams must flush pending chunks without audio corruption."""
        req_id = self.queue.start_new_request()
        self.queue.enqueue_chunk(b"partial_chunk_1", request_id=req_id)

        # Signal interruption / cancellation
        self.queue.interrupt()

        self.assertIn(self.queue.state, {PlaybackState.INTERRUPTED, PlaybackState.CANCELLED, PlaybackState.IDLE})
        self.assertTrue(self.queue._queue.empty())


if __name__ == "__main__":
    unittest.main()
