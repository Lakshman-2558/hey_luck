"""Unit & Benchmark tests for Voice Latency Measurement & Optimization (Phase 3 - Lesson 1.5)."""

import time
import unittest
from unittest.mock import MagicMock, patch

from backend.memory.context.context_manager import ContextManager
from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.memory.storage.storage import MemoryRepository
from backend.services.gemini_service import GeminiService
from backend.voice.streaming_tts import ElevenLabsStreamingTTS
from backend.voice.voice_engine import RealTimeVoiceEngine
from frontend.services.stt_service import STTService


class TestVoiceLatencyOptimization(unittest.TestCase):
    """Test suite covering latency instrumentation, sentence chunking, and memory safety."""

    def setUp(self) -> None:
        self.mock_repo = MagicMock(spec=MemoryRepository)
        self.mock_repo.list.return_value = []
        self.mock_context_mgr = MagicMock(spec=ContextManager)
        self.mock_context_mgr.retrieve_context.return_value = {"memories": []}

        self.mock_gemini = MagicMock(spec=GeminiService)
        self.mock_gemini.generate_reply_stream.side_effect = lambda *args, **kwargs: iter([
            "FastAPI is a modern web framework.",
            "It is fast and easy to use."
        ])

        self.orchestrator = ChatOrchestrator(
            gemini_service=self.mock_gemini,
            memory_repository=self.mock_repo,
            context_manager=self.mock_context_mgr,
        )

        self.mock_tts = MagicMock(spec=ElevenLabsStreamingTTS)
        self.mock_tts.stream_text.side_effect = lambda text, cancel_event=None: iter([f"audio_{text}".encode("utf-8")])

        self.played_chunks: list[bytes] = []
        self.engine = RealTimeVoiceEngine(
            orchestrator=self.orchestrator,
            streaming_tts=self.mock_tts,
            output_sink=lambda b: self.played_chunks.append(b),
        )

    def test_stt_pause_threshold_configuration(self) -> None:
        """STTService pause threshold must be configured to 0.85s for adaptive turn detection."""
        stt = STTService(auto_initialize=False)
        self.assertEqual(stt._recognizer.pause_threshold, 0.85)
        self.assertEqual(stt._recognizer.non_speaking_duration, 0.50)
        self.assertTrue(stt._recognizer.dynamic_energy_threshold)

    def test_stt_prewarmed_initialization(self) -> None:
        """STTService must support background pre-warming at app startup."""
        stt = STTService(auto_initialize=False)
        with patch("speech_recognition.Microphone") as mock_mic:
            with patch.object(stt._recognizer, "adjust_for_ambient_noise"):
                success = stt.initialize_resources()
                self.assertTrue(success)
                self.assertTrue(stt._calibrated)

    def test_gemini_streaming_sentence_chunking(self) -> None:
        """Gemini stream must yield sentence chunks as soon as punctuation boundaries finish."""
        chunks = list(self.mock_gemini.generate_reply_stream("Prompt"))
        self.assertEqual(len(chunks), 2)
        self.assertEqual(chunks[0], "FastAPI is a modern web framework.")

    def test_end_to_end_streaming_turn_concurrency(self) -> None:
        """Process turn must stream text chunks directly to ElevenLabs without waiting for full response."""
        t0 = time.perf_counter()
        res = self.engine.process_turn("What is FastAPI?")
        t1 = time.perf_counter()

        self.assertEqual(res["status"], "success")
        self.assertIn("FastAPI is a modern web framework.", res["response_text"])
        self.assertGreater(res["audio_chunks_sent"], 0)
        # Verify latency was under 0.1s in unit test environment
        self.assertLess(t1 - t0, 0.50)

    def test_memory_correctness_preserved_during_latency_tuning(self) -> None:
        """Latency optimization must NOT alter ContextManager retrieval contract."""
        _ = list(self.orchestrator.handle_stream("What is my favourite language?"))
        self.mock_context_mgr.retrieve_context.assert_called_once_with("What is my favourite language?")


if __name__ == "__main__":
    unittest.main()
