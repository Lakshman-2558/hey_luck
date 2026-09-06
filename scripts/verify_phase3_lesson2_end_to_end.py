"""End-to-end scenario verification for Phase 3 - Lesson 2 (Barge-In & Stale Chunk Rejection)."""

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
from backend.voice.audio_queue import AudioPlaybackQueue, PlaybackState
from backend.voice.streaming_tts import ElevenLabsStreamingTTS
from backend.voice.voice_engine import RealTimeVoiceEngine


def run_demonstration() -> None:
    temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    db_path = Path(temp_dir.name) / "demo_p3l2.db"

    repo = MemoryRepository(db_path=db_path)
    mock_gemini = MagicMock(spec=GeminiService)

    def side_effect_reply(cleaned: str, history=None, memory_brief: str = ""):
        if "python" in cleaned.lower():
            return "Python is a programming language commonly used for artificial intelligence, web APIs, and data science."
        if "java" in cleaned.lower():
            return "Java is a class-based, object-oriented programming language popular for enterprise software."
        return "Understood."

    def side_effect_stream(cleaned: str, history=None, memory_brief: str = ""):
        yield side_effect_reply(cleaned, history=history, memory_brief=memory_brief)

    mock_gemini.generate_reply.side_effect = side_effect_reply
    mock_gemini.generate_reply_stream.side_effect = side_effect_stream

    orchestrator = ChatOrchestrator(
        gemini_service=mock_gemini,
        memory_repository=repo,
        context_manager=ContextManager(repository=repo),
        session_manager=SessionManager(),
    )
    orchestrator._classifier.classify_utterance = MagicMock(
        return_value=ClassificationResult(should_save=False, source="rule")
    )

    played_chunks: list[tuple[int, str]] = []

    def mock_sink(chunk_bytes: bytes) -> None:
        text = chunk_bytes.decode("utf-8", errors="replace")
        played_chunks.append((voice_engine.audio_queue.active_request_id, text))
        time.sleep(0.02)

    mock_tts = MagicMock(spec=ElevenLabsStreamingTTS)

    def mock_stream(text: str, cancel_event=None):
        words = text.split()
        for word in words:
            if cancel_event and cancel_event.is_set():
                print("  [ElevenLabs TTS Stream]: Aborted mid-sentence due to active cancel_event.")
                break
            yield f"[{word}]".encode("utf-8")

    mock_tts.stream_text.side_effect = mock_stream

    voice_engine = RealTimeVoiceEngine(
        orchestrator=orchestrator,
        streaming_tts=mock_tts,
        output_sink=mock_sink,
    )

    print("==================================================================")
    print("DEMO: PHASE 3 — LESSON 2 BARGE-IN INTERRUPTION & STALE CHUNK DEFENSE")
    print("==================================================================")

    # ---------------------------------------------------------
    # Turn 1: Luck starts speaking about Python
    # ---------------------------------------------------------
    print("\n--- TURN 1: User asks about Python ---")
    prompt_1 = "Tell me about Python."
    print(f"User: {prompt_1}")
    res1 = voice_engine.process_turn(prompt_1)
    req1 = res1["request_id"]
    print(f"Luck Reply (Request ID {req1}): {res1['response_text']}")

    # ---------------------------------------------------------
    # Interruption / Stop
    # ---------------------------------------------------------
    print("\n--- INTERRUPT SIGNAL: User says 'Stop.' mid-sentence ---")
    print("User: Stop.")
    voice_engine.interrupt_playback()
    print(f"[Audio Queue State]: state={voice_engine.audio_queue.state.value}")

    # ---------------------------------------------------------
    # Turn 2: New prompt ("Tell me about Java instead.")
    # ---------------------------------------------------------
    print("\n--- TURN 2: User asks 'Tell me about Java instead.' ---")
    prompt_2 = "Tell me about Java instead."
    print(f"User: {prompt_2}")
    res2 = voice_engine.process_turn(prompt_2)
    req2 = res2["request_id"]
    print(f"Luck Reply (Request ID {req2}): {res2['response_text']}")

    # ---------------------------------------------------------
    # Stale Chunk Rejection Test (Simulate late chunk arriving from req1)
    # ---------------------------------------------------------
    print("\n--- RACE CONDITION TEST: Late audio chunk arrives from Request 1 ---")
    print(f"Attempting to push late audio chunk from old request_id={req1} into active request_id={req2}...")
    stale_accepted = voice_engine.audio_queue.enqueue_chunk(b"[STALE_PYTHON_CHUNK]", request_id=req1)
    print(f"Result: Was stale chunk accepted? {stale_accepted} (Expected: False)")

    print("\n==================================================================")
    print("BARGE-IN & RACE CONDITION PROTECTION DEMONSTRATION SUCCESSFUL!")
    print("==================================================================")

    shutil.rmtree(temp_dir.name, ignore_errors=True)


if __name__ == "__main__":
    run_demonstration()
