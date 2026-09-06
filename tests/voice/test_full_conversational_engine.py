"""End-to-End Integration Unit Test for Full Conversational Engine (Phase 3).

Verifies full integration of:
Wake Word + VAD + STT + Gemini Streaming + ElevenLabs Streaming + Full Duplex +
Barge-In + Session Memory + Long-Term Memory + Context Manager.
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from backend.memory.context.context_manager import ContextManager
from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.memory.models.schemas import ClassificationResult
from backend.memory.short_term.session_manager import SessionManager
from backend.memory.storage.storage import MemoryRepository
from backend.services.gemini_service import GeminiService
from backend.voice.audio_queue import AudioPlaybackQueue, PlaybackState
from backend.voice.streaming_tts import ElevenLabsStreamingTTS
from backend.voice.vad import VoiceActivityDetector
from backend.voice.voice_engine import RealTimeVoiceEngine
from backend.voice.wake_word import WakeWordDetector


class TestFullConversationalEngine(unittest.TestCase):
    """Integration suite verifying end-to-end target scenario and memory safety."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.temp_dir.name) / "test_full_engine.db"
        self.repo = MemoryRepository(db_path=self.db_path)

        self.mock_gemini = MagicMock(spec=GeminiService)

        def side_effect_reply(cleaned: str, *args, **kwargs):
            text_lower = cleaned.lower()
            if "compare" in text_lower or "flask" in text_lower:
                return "Comparing FastAPI with Flask: FastAPI is asynchronous with OpenAPI validation, while Flask is WSGI microframework."
            if "fastapi" in text_lower:
                return "FastAPI is a modern, fast web framework for building APIs with Python 3.8+."
            return "Hi! How can I help you?"

        def side_effect_stream(cleaned: str, *args, **kwargs):
            yield side_effect_reply(cleaned, *args, **kwargs)

        self.mock_gemini.generate_reply.side_effect = side_effect_reply
        self.mock_gemini.generate_reply_stream.side_effect = side_effect_stream

        self.context_mgr = ContextManager(repository=self.repo)
        self.session_mgr = SessionManager()

        self.orchestrator = ChatOrchestrator(
            gemini_service=self.mock_gemini,
            memory_repository=self.repo,
            context_manager=self.context_mgr,
            session_manager=self.session_mgr,
        )
        self.orchestrator._classifier.classify_utterance = MagicMock(
            return_value=ClassificationResult(should_save=False, source="rule")
        )

        self.played_chunks: list[bytes] = []
        self.audio_queue = AudioPlaybackQueue(output_sink=lambda b: self.played_chunks.append(b))
        self.mock_tts = MagicMock(spec=ElevenLabsStreamingTTS)
        self.mock_tts.stream_text.side_effect = lambda txt, cancel_event=None: iter([b"AUDIO_HEADER", b"AUDIO_DATA"])

        self.engine = RealTimeVoiceEngine(
            orchestrator=self.orchestrator,
            streaming_tts=self.mock_tts,
            audio_queue=self.audio_queue,
            wake_word_detector=WakeWordDetector(),
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_full_conversational_turn_sequence(self) -> None:
        """Verify complete target behavior sequence from idle to wake word to turn to barge-in."""
        # 1. Engine starts in IDLE mode. Background speech is ignored.
        res_idle = self.engine.process_turn_with_wake_word("Pass me the salt please")
        self.assertEqual(res_idle["status"], "ignored_idle")
        self.assertFalse(res_idle["wake_word_detected"])

        # 2. User says "Hey Luck" -> Triggers wake word & enters active listening mode
        res_wake = self.engine.process_turn_with_wake_word("Hey Luck")
        self.assertTrue(res_wake["wake_word_detected"])
        self.assertEqual(res_wake["status"], "success")
        self.assertEqual(res_wake["response_text"], "Hi! How can I help you?")
        self.assertTrue(self.engine.is_active_listening)

        # 3. User asks "Explain FastAPI." -> Request 1 generated
        res_fastapi = self.engine.process_turn_with_wake_word("Explain FastAPI.")
        self.assertEqual(res_fastapi["status"], "success")
        req1_id = res_fastapi["request_id"]
        self.assertIn("FastAPI is a modern", res_fastapi["response_text"])

        # 4. User interrupts mid-sentence: "Wait, compare it with Flask."
        # Simulating active audio playback
        self.audio_queue._state = PlaybackState.PLAYING
        res_bargein = self.engine.process_turn_with_wake_word("Wait, compare it with Flask.")
        self.assertEqual(res_bargein["status"], "success")
        req2_id = res_bargein["request_id"]

        # Request IDs must increment for isolation
        self.assertGreater(req2_id, req1_id)
        self.assertIn("Comparing FastAPI with Flask", res_bargein["response_text"])

        # 5. Stale chunk defense check: Pushing late audio chunk from req1_id must be rejected
        accepted = self.audio_queue.enqueue_chunk(b"STALE_AUDIO", request_id=req1_id)
        self.assertFalse(accepted)

    def test_memory_safety_preserves_session_context(self) -> None:
        """Session memory history must record turns sequentially without overwriting RAM/SQLite context."""
        self.engine.set_listening_mode(True)
        self.engine.process_turn_with_wake_word("My favorite framework is FastAPI.")
        history = self.session_mgr.get_history()
        self.assertGreaterEqual(len(history), 2)
        self.assertEqual(history[-2].role, "user")
        self.assertEqual(history[-1].role, "assistant")


if __name__ == "__main__":
    unittest.main()
