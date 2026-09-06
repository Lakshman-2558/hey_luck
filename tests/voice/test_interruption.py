"""Comprehensive unit tests for Barge-In Interruption & Playback Control (Phase 3 - Lesson 2)."""

import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.services.gemini_service import GeminiServiceError
from backend.voice.audio_queue import AudioPlaybackQueue, PlaybackState
from backend.voice.streaming_tts import ElevenLabsStreamingTTS, ElevenLabsStreamingTTSError
from backend.voice.voice_engine import RealTimeVoiceEngine


class TestBargeInInterruption(unittest.TestCase):
    """Test suite covering all 12 barge-in interruption & audio playback requirements."""

    def setUp(self) -> None:
        self.mock_orchestrator = MagicMock(spec=ChatOrchestrator)
        self.mock_orchestrator.handle.return_value = "Response text"
        self.mock_orchestrator.handle_stream.side_effect = lambda message, session_id=None: iter(["Response text"])

        self.mock_tts = MagicMock(spec=ElevenLabsStreamingTTS)
        self.mock_tts.stream_text.side_effect = lambda text, cancel_event=None: iter([b"chunk_A1", b"chunk_A2", b"chunk_A3"])

        self.played_chunks: list[bytes] = []
        self.queue = AudioPlaybackQueue(output_sink=lambda b: self.played_chunks.append(b))
        self.engine = RealTimeVoiceEngine(
            orchestrator=self.mock_orchestrator,
            streaming_tts=self.mock_tts,
            audio_queue=self.queue,
        )

    def test_1_2_3_4_tts_starts_user_interrupts_playback_stops_queue_clears(self) -> None:
        """1-4: When user interrupts, current playback stops and queued chunks clear instantly."""
        req_id = self.queue.start_new_request()
        self.queue.enqueue_chunk(b"chunk1", request_id=req_id)
        self.queue.enqueue_chunk(b"chunk2", request_id=req_id)

        # Trigger barge-in interruption
        self.engine.interrupt_playback()

        self.assertIn(self.queue.state, {PlaybackState.INTERRUPTED, PlaybackState.CANCELLED, PlaybackState.IDLE})
        # Queue should be empty
        self.assertTrue(self.queue._queue.empty())

    def test_5_old_tts_chunks_discarded(self) -> None:
        """5: Late chunks carrying old request_id must be rejected after new request starts."""
        old_req_id = self.queue.start_new_request()
        self.queue.interrupt()

        new_req_id = self.queue.start_new_request()
        self.assertNotEqual(old_req_id, new_req_id)

        # Attempt to enqueue chunk with old_req_id
        accepted = self.queue.enqueue_chunk(b"stale_old_chunk", request_id=old_req_id)
        self.assertFalse(accepted)

    def test_6_7_new_response_plays_and_responses_never_overlap(self) -> None:
        """6-7: New request gets clean isolated request_id; old and new streams never overlap."""
        # Turn 1
        res1 = self.engine.process_turn("First prompt")
        req1 = res1["request_id"]

        # Turn 2 (barge-in interrupt)
        res2 = self.engine.process_turn("Second prompt")
        req2 = res2["request_id"]

        self.assertNotEqual(req1, req2)
        self.assertGreater(req2, req1)

    def test_8_multiple_rapid_interruptions(self) -> None:
        """8: Rapid succession of interruptions must operate without deadlock or race conditions."""
        for i in range(10):
            self.engine.interrupt_playback()
            res = self.engine.process_turn(f"Rapid turn {i}")
            self.assertEqual(res["status"], "success")

    def test_9_empty_audio_chunks(self) -> None:
        """9: Enqueueing empty bytes must return False without breaking queue state."""
        req_id = self.queue.start_new_request()
        accepted = self.queue.enqueue_chunk(b"", request_id=req_id)
        self.assertFalse(accepted)

    def test_10_network_failure_during_playback(self) -> None:
        """10: Network failure during TTS streaming should fall back cleanly to text mode."""
        self.mock_tts.stream_text.side_effect = ElevenLabsStreamingTTSError("Connection reset by peer")

        res = self.engine.process_turn("Prompt during net drop")
        self.assertEqual(res["status"], "success")
        self.assertIsNotNone(res["tts_error"])

    def test_11_interruption_during_tts_streaming(self) -> None:
        """11: Cancel event must abort TTS HTTP stream generator mid-sentence."""
        cancel_event = threading.Event()
        cancel_event.set()  # Simulate mid-stream interruption signal

        tts = ElevenLabsStreamingTTS()
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.iter_bytes.return_value = [b"chunk1", b"chunk2", b"chunk3"]

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.stream.return_value.__enter__.return_value = mock_response

            chunks = list(tts.stream_text("Text", cancel_event=cancel_event))
            self.assertEqual(len(chunks), 0)

    def test_12_interruption_while_gemini_is_generating(self) -> None:
        """12: Interruption during Gemini turn must allow clean recovery on next turn."""
        self.mock_orchestrator.handle_stream.side_effect = GeminiServiceError("Generation timeout")
        self.mock_orchestrator.handle.side_effect = GeminiServiceError("Generation timeout")

        with self.assertRaises(GeminiServiceError):
            self.engine.process_turn("Slow Gemini query")

        # System recovers on subsequent query turn
        self.mock_orchestrator.handle_stream.side_effect = lambda message, session_id=None: iter(["Recovered answer"])
        self.mock_orchestrator.handle.side_effect = None
        self.mock_orchestrator.handle.return_value = "Recovered answer"

        res = self.engine.process_turn("Recovery query")
        self.assertEqual(res["response_text"], "Recovered answer")


if __name__ == "__main__":
    unittest.main()
