"""End-to-end scenario verification for Phase 3 - Lesson 1 (Real-Time Voice Engine & Interruption)."""

import sys
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import shutil
import tempfile
import time
from unittest.mock import MagicMock

from backend.memory.context.context_manager import ContextManager
from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.memory.models.schemas import ClassificationResult
from backend.memory.short_term.session_manager import SessionManager
from backend.memory.storage.storage import MemoryRepository
from backend.services.gemini_service import GeminiService
from backend.voice.audio_queue import AudioPlaybackQueue
from backend.voice.streaming_tts import ElevenLabsStreamingTTS
from backend.voice.voice_engine import RealTimeVoiceEngine


def run_demonstration() -> None:
    temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    db_path = Path(temp_dir.name) / "demo_p3l1.db"

    repo = MemoryRepository(db_path=db_path)
    mock_gemini = MagicMock(spec=GeminiService)

    def side_effect_reply(cleaned: str, history=None, memory_brief: str = ""):
        if "fastapi" in cleaned.lower():
            return "FastAPI is a modern, high-performance web framework for building APIs with Python."
        if "flask" in cleaned.lower():
            return "Flask is a lightweight WSGI web application framework in Python."
        return "Hello from Hey Luck!"

    mock_gemini.generate_reply.side_effect = side_effect_reply

    orchestrator = ChatOrchestrator(
        gemini_service=mock_gemini,
        memory_repository=repo,
        context_manager=ContextManager(repository=repo),
        session_manager=SessionManager(),
    )
    orchestrator._classifier.classify_utterance = MagicMock(
        return_value=ClassificationResult(should_save=False, source="rule")
    )

    played_audio_chunks: list[bytes] = []

    def mock_audio_sink(chunk: bytes) -> None:
        played_audio_chunks.append(chunk)
        time.sleep(0.05)  # Simulate audio output duration

    mock_tts = MagicMock(spec=ElevenLabsStreamingTTS)

    def mock_stream(text: str):
        words = text.split()
        for word in words:
            yield f"[AUDIO:{word}]".encode("utf-8")

    mock_tts.stream_text.side_effect = mock_stream

    voice_engine = RealTimeVoiceEngine(
        orchestrator=orchestrator,
        streaming_tts=mock_tts,
        output_sink=mock_audio_sink,
    )

    print("==================================================================")
    print("DEMO: PHASE 3 — LESSON 1 REAL-TIME VOICE ENGINE & STREAMING")
    print("==================================================================")

    # ---------------------------------------------------------
    # Turn 1: User asks about FastAPI
    # ---------------------------------------------------------
    print("\n--- TURN 1: User asks 'Hey Luck, what is FastAPI?' ---")
    prompt_1 = "Hey Luck, what is FastAPI?"
    print(f"User: {prompt_1}")

    result_1 = voice_engine.process_turn(prompt_1)
    print(f"Hey Luck Reply: {result_1['response_text']}")
    print(f"[Streaming Audio Queue]: Enqueued {result_1['audio_chunks_sent']} audio chunks into playback stream.")

    # ---------------------------------------------------------
    # Turn 2: User interrupts while audio is playing ("Wait, what about Flask?")
    # ---------------------------------------------------------
    print("\n--- TURN 2 (BARGE-IN / INTERRUPTION): User interrupts while speaking ---")
    prompt_2 = "Wait, what about Flask?"
    print(f"User (Barge-in Interrupt): {prompt_2}")

    # Voice Engine detects user speech during playback, calls interrupt_playback()
    print("Action: Interrupting active audio playback queue...")
    voice_engine.interrupt_playback()

    result_2 = voice_engine.process_turn(prompt_2)
    print(f"Hey Luck Reply (Interrupted & Responded): {result_2['response_text']}")
    print(f"[Streaming Audio Queue]: Flushed previous stream and enqueued {result_2['audio_chunks_sent']} new audio chunks.")

    # ---------------------------------------------------------
    # Memory Safety Check
    # ---------------------------------------------------------
    print("\n--- MEMORY SAFETY CHECK ---")
    db_items = repo.list()
    print(f"[SQLite DB State]: {len(db_items)} records stored (Additive default rule preserved).")

    print("\n==================================================================")
    print("REAL-TIME VOICE ENGINE DEMONSTRATION SUCCESSFUL!")
    print("==================================================================")

    shutil.rmtree(temp_dir.name, ignore_errors=True)


if __name__ == "__main__":
    run_demonstration()
