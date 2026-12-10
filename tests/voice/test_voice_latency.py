"""Comprehensive Unit & Benchmark tests for Voice Latency & Real-Time Optimization (Phase 11).

Tests:
- Complete 9-stage latency instrumentation
- Fast-path routing and ambiguous command fallback
- Concurrent multilingual STT
- Background memory extraction
- Streaming TTS and sentence clause buffering
- Playback ordering and barge-in / full-duplex microphone preservation
- Event-based synchronization (no arbitrary sleeps)
- Truthful progress acknowledgment and cancellation cleanup
"""

import concurrent.futures
import time
import unittest
from unittest.mock import MagicMock, patch

from backend.memory.context.context_manager import ContextManager
from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.memory.storage.storage import MemoryRepository
from backend.services.gemini_service import GeminiService
from backend.voice.acknowledgment import get_in_progress_acknowledgment
from backend.voice.audio_input import AudioInput
from backend.voice.audio_queue import AudioPlaybackQueue, PlaybackState
from backend.voice.fast_path import FastPathRouter, FastPathResult
from backend.voice.latency_tracker import LatencyReport, LatencyTracker
from backend.voice.sentence_buffer import SentenceClauseBuffer
from backend.voice.streaming_tts import ElevenLabsStreamingTTS
from backend.voice.voice_engine import RealTimeVoiceEngine
from backend.voice.voice_state import VoiceState
from frontend.services.stt_service import STTService


class TestLatencyInstrumentation(unittest.TestCase):
    """Test complete 9-stage latency tracker and reporting."""

    def test_complete_latency_stages(self) -> None:
        tracker = LatencyTracker()
        tracker.start_turn()

        tracker.record_speech_end(0.05)
        tracker.record_stt(0.20)
        tracker.record_intent(0.04)
        tracker.record_planner(0.06)
        tracker.record_first_token(0.15)
        tracker.record_tool_start(0.01)
        tracker.record_tool_end(0.08)
        tracker.record_verification(0.03)
        tracker.record_first_audio(0.10)
        tracker.record_response_complete(0.35)

        report = tracker.build_report()

        self.assertIsInstance(report, LatencyReport)
        self.assertAlmostEqual(report.speech_end_ms, 50.0, places=1)
        self.assertAlmostEqual(report.stt_ms, 200.0, places=1)
        self.assertAlmostEqual(report.intent_ms, 40.0, places=1)
        self.assertAlmostEqual(report.planner_ms, 60.0, places=1)
        self.assertAlmostEqual(report.first_token_ms, 150.0, places=1)
        self.assertAlmostEqual(report.tool_ms, 80.0, places=1)
        self.assertAlmostEqual(report.verification_ms, 30.0, places=1)
        self.assertAlmostEqual(report.first_audio_ms, 100.0, places=1)
        self.assertAlmostEqual(report.response_complete_ms, 350.0, places=1)
        self.assertGreater(report.total_ms, 0)
        self.assertIn("speech_end", str(report))
        self.assertIn("first_audio", str(report))


class TestFastPathRouting(unittest.TestCase):
    """Test deterministic fast path for zero-LLM local command execution."""

    def setUp(self) -> None:
        self.router = FastPathRouter()

    def test_fast_path_time_command_english(self) -> None:
        res = self.router.evaluate("what time is it")
        self.assertTrue(res.matched)
        self.assertEqual(res.tool_name, "get_time")
        self.assertIn("Current time", res.spoken_reply)
        self.assertLess(res.execution_time_ms, 50.0)

    def test_fast_path_time_command_telugu(self) -> None:
        res = self.router.evaluate("సమయం ఎంత", language="te")
        self.assertTrue(res.matched)
        self.assertEqual(res.tool_name, "get_time")
        self.assertIn("ippudu", res.spoken_reply.lower())

    def test_fast_path_media_volume_control(self) -> None:
        with patch.object(self.router._executor, "execute") as mock_exec:
            mock_res = MagicMock()
            mock_res.success = True
            mock_res.result = "Volume increased"
            mock_res.error = None
            mock_res.metadata = {}
            mock_exec.return_value = mock_res

            res = self.router.evaluate("volume up")
            self.assertTrue(res.matched)
            self.assertEqual(res.tool_name, "play_media")
            self.assertEqual(res.spoken_reply, "Volume increased.")

    def test_fast_path_window_minimize(self) -> None:
        with patch.object(self.router._executor, "execute") as mock_exec:
            mock_res = MagicMock()
            mock_res.success = True
            mock_res.result = "Window minimized"
            mock_res.error = None
            mock_res.metadata = {}
            mock_exec.return_value = mock_res

            res = self.router.evaluate("minimize window")
            self.assertTrue(res.matched)
            self.assertEqual(res.tool_name, "press_hotkey")

    def test_fast_path_fallback_on_ambiguous_query(self) -> None:
        # Complex or knowledge-based queries must bypass fast path and route to agent
        queries = [
            "what is the theory of general relativity",
            "tell me a story about time travel",
            "can you adjust the volume of the microphone",
            "how do I maximize my productivity",
            "open the document and format it",
        ]
        for q in queries:
            res = self.router.evaluate(q)
            self.assertFalse(res.matched, f"Query '{q}' should not match fast path")
            self.assertEqual(res.spoken_reply, "")


class TestConcurrentSTT(unittest.TestCase):
    """Test concurrent multilingual recognition in STTService."""

    def test_concurrent_multilingual_execution(self) -> None:
        stt = STTService(auto_initialize=False)
        audio_mock = MagicMock()

        call_times = {}

        def mock_recognize(audio_data, language, show_all=True):
            call_times[language] = time.perf_counter()
            time.sleep(0.05)
            if language == "en-IN":
                return "hello world"
            return "హలో వరల్డ్"

        with patch.object(stt._recognizer, "recognize_google", side_effect=mock_recognize):
            t_start = time.perf_counter()
            text, lang = stt._recognize_fast_auto(audio_mock)
            t_duration = time.perf_counter() - t_start

            self.assertIsNotNone(text)
            self.assertIn(lang, ("en", "te", "mixed"))
            # Both were invoked concurrently
            self.assertIn("en-IN", call_times)
            self.assertIn("te-IN", call_times)
            # Parallel execution duration should be ~0.05s (plus thread overhead), well under sequential 0.10s
            self.assertLess(t_duration, 0.09)

    def test_concurrent_stt_handles_one_language_failure(self) -> None:
        stt = STTService(auto_initialize=False)
        audio_mock = MagicMock()

        def mock_recognize(audio_data, language, show_all=True):
            if language == "te-IN":
                raise Exception("Telugu recognizer timed out")
            return "English result"

        with patch.object(stt._recognizer, "recognize_google", side_effect=mock_recognize):
            text, lang = stt._recognize_fast_auto(audio_mock)
            self.assertEqual(text, "English result")
            self.assertEqual(lang, "en")


class TestBackgroundMemoryExtraction(unittest.TestCase):
    """Test offloading memory extraction off the conversational critical path."""

    def test_background_memory_dispatch(self) -> None:
        import tempfile
        from pathlib import Path

        mock_gemini = MagicMock(spec=GeminiService)
        mock_gemini.generate_reply.return_value = "Nice to meet you, Alice!"
        mock_gemini.generate_reply_stream.side_effect = lambda *a, **kw: iter(["Nice to meet you, Alice!"])

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            temp_db = Path(tmp_dir) / "latency_test.db"
            mock_repo = MagicMock(spec=MemoryRepository)
            mock_repo._db_path = temp_db
            mock_context_mgr = MagicMock(spec=ContextManager)
            mock_context_mgr.retrieve_context.return_value = {"memories": []}

            orchestrator = ChatOrchestrator(
                gemini_service=mock_gemini,
                memory_repository=mock_repo,
                context_manager=mock_context_mgr,
            )

            classification_started = False
            classification_done = False

            def slow_classify(text):
                nonlocal classification_started, classification_done
                classification_started = True
                time.sleep(0.20)
                classification_done = True
                mock_res = MagicMock()
                mock_res.should_save = False
                return mock_res

            orchestrator._classifier.classify_utterance = slow_classify

            t0 = time.perf_counter()
            reply = orchestrator.handle("My name is Alice")
            t1 = time.perf_counter()

            self.assertEqual(reply, "Nice to meet you, Alice!")
            # Critical response completed quickly without waiting for the slow memory extraction
            self.assertLess(t1 - t0, 0.12)
            self.assertFalse(classification_done)

            # Wait for background memory worker to complete
            orchestrator.flush_memory_workers(timeout=1.0)
            self.assertTrue(classification_done)


class TestSentenceClauseBuffering(unittest.TestCase):
    """Test streaming sentence & clause buffering for real-time TTS."""

    def test_sentence_boundary_segmentation(self) -> None:
        buf = SentenceClauseBuffer(min_sentence_chars=10)

        clauses1 = buf.feed("Hello there! ")
        self.assertEqual(clauses1, ["Hello there!"])

        clauses2 = buf.feed("This is Hey Luck. ")
        self.assertEqual(clauses2, ["This is Hey Luck."])

        clauses3 = buf.feed("How can I assist you today? ")
        self.assertEqual(clauses3, ["How can I assist you today?"])

    def test_clause_boundary_on_long_sentences(self) -> None:
        buf = SentenceClauseBuffer(min_sentence_chars=15)
        text = "First we will analyze the incoming audio stream; then we route it through the tool executor."
        clauses = []
        for word in text.split(" "):
            clauses.extend(buf.feed(word + " "))
        clauses.extend(buf.flush())

        self.assertGreaterEqual(len(clauses), 2)
        self.assertIn("First we will analyze the incoming audio stream;", clauses[0])

    def test_no_tiny_micro_fragments(self) -> None:
        buf = SentenceClauseBuffer(min_sentence_chars=20)
        # Short fragment ending with punctuation under min chars should not emit prematurely
        clauses = buf.feed("Ok. ")
        self.assertEqual(clauses, [])

        clauses = buf.feed("Let's proceed with the setup.")
        self.assertEqual(len(clauses), 1)
        self.assertEqual(clauses[0], "Ok. Let's proceed with the setup.")


class TestBargeInAndFullDuplex(unittest.TestCase):
    """Test full duplex microphone remaining active during TTS and barge-in cancellation."""

    def test_audio_input_wait_ready_event(self) -> None:
        audio_input = AudioInput()
        self.assertFalse(audio_input.wait_ready(timeout=0.01))

        # Simulate stream open
        audio_input._ready_event.set()
        self.assertTrue(audio_input.wait_ready(timeout=0.05))

        audio_input.stop_listening()
        self.assertFalse(audio_input.wait_ready(timeout=0.01))

    def test_barge_in_cancels_playback_only(self) -> None:
        mock_tts = MagicMock()
        mock_tts.stream_text.side_effect = lambda text, cancel_event=None: iter([b"chunk1", b"chunk2"])

        mock_audio_input = MagicMock()
        mock_audio_input.is_listening = True

        mock_queue = AudioPlaybackQueue()
        req1 = mock_queue.start_new_request()
        mock_queue.enqueue_chunk(b"chunk1", request_id=req1)

        engine = RealTimeVoiceEngine(
            audio_queue=mock_queue,
            audio_input=mock_audio_input,
            streaming_tts=mock_tts,
        )
        engine.set_state(VoiceState.SPEAKING, "Playing TTS")

        # Interrupt playback
        engine.interrupt_playback()

        # Voice state should be INTERRUPTED, queue cleared, but audio_input STILL listening!
        self.assertEqual(engine.state, VoiceState.INTERRUPTED)
        self.assertTrue(mock_audio_input.is_listening)
        self.assertNotEqual(mock_queue.active_request_id, req1)

    def test_immediate_acknowledgment(self) -> None:
        self.assertEqual(get_in_progress_acknowledgment("search youtube for python tutorials"), "Searching YouTube...")
        self.assertEqual(get_in_progress_acknowledgment("open winword"), "Opening Word...")
        self.assertEqual(get_in_progress_acknowledgment("open chrome"), "Opening browser...")
        self.assertEqual(get_in_progress_acknowledgment("check my emails please"), "Checking your emails...")
        self.assertEqual(get_in_progress_acknowledgment("what is the weather"), None)


if __name__ == "__main__":
    unittest.main()
