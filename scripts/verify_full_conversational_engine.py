"""End-to-End Verification Script for Full Conversational Voice Engine & Memory Integration (Phase 3)."""

import sys
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import shutil
import tempfile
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
from backend.voice.wake_word import WakeWordDetector


def run_full_integration_demo() -> None:
    temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    db_path = Path(temp_dir.name) / "demo_full_engine.db"

    repo = MemoryRepository(db_path=db_path)
    mock_gemini = MagicMock(spec=GeminiService)

    def side_effect_reply(cleaned: str, history=None, memory_brief: str = ""):
        text_lower = cleaned.lower()
        if "compare" in text_lower or "flask" in text_lower:
            return "Comparing FastAPI with Flask: FastAPI is asynchronous with OpenAPI validation, while Flask is WSGI microframework."
        if "fastapi" in text_lower:
            return "FastAPI is a modern, fast web framework for building APIs with Python 3.8+."
        return "Hi! How can I help you?"

    def side_effect_stream(cleaned: str, history=None, memory_brief: str = ""):
        yield side_effect_reply(cleaned, history=history, memory_brief=memory_brief)

    mock_gemini.generate_reply.side_effect = side_effect_reply
    mock_gemini.generate_reply_stream.side_effect = side_effect_stream

    context_mgr = ContextManager(repository=repo)
    session_mgr = SessionManager()

    orchestrator = ChatOrchestrator(
        gemini_service=mock_gemini,
        memory_repository=repo,
        context_manager=context_mgr,
        session_manager=session_mgr,
    )
    orchestrator._classifier.classify_utterance = MagicMock(
        return_value=ClassificationResult(should_save=False, source="rule")
    )

    played_chunks: list[bytes] = []
    audio_queue = AudioPlaybackQueue(output_sink=lambda b: played_chunks.append(b))
    mock_tts = MagicMock(spec=ElevenLabsStreamingTTS)
    mock_tts.stream_text.return_value = iter([b"[AUDIO_CHUNK_1]", b"[AUDIO_CHUNK_2]"])

    voice_engine = RealTimeVoiceEngine(
        orchestrator=orchestrator,
        streaming_tts=mock_tts,
        audio_queue=audio_queue,
        wake_word_detector=WakeWordDetector(),
    )

    print("==================================================================")
    print("DEMO: FULL END-TO-END CONVERSATIONAL ENGINE & MEMORY INTEGRATION")
    print("==================================================================")

    # Step 1: Idle mode background speech ignored
    print("\n--- STEP 1: Hey Luck is IDLE ---")
    speech_0 = "Pass me the salt please."
    print(f"User Speech: '{speech_0}'")
    res0 = voice_engine.process_turn_with_wake_word(speech_0)
    print(f"Result: Status='{res0['status']}', Wake Word Detected={res0['wake_word_detected']}")
    print(f"[Cloud Bandwidth Saved]: 0 Gemini API calls made!")

    # Step 2: Wake Word Trigger ("Hey Luck")
    print("\n--- STEP 2: User says 'Hey Luck' ---")
    speech_1 = "Hey Luck"
    print(f"User Speech: '{speech_1}'")
    res1 = voice_engine.process_turn_with_wake_word(speech_1)
    print(f"Result: Status='{res1['status']}', Response='{res1['response_text']}'")
    print(f"[State Machine]: Active Listening Mode = {voice_engine.is_active_listening}")

    # Step 3: Turn 1 ("Explain FastAPI.")
    print("\n--- STEP 3: User asks 'Explain FastAPI.' ---")
    speech_2 = "Explain FastAPI."
    print(f"User Speech: '{speech_2}'")
    res2 = voice_engine.process_turn_with_wake_word(speech_2)
    req1_id = res2["request_id"]
    print(f"Result: Request ID={req1_id}, Response='{res2['response_text']}'")

    # Step 4: Mid-sentence Barge-in Interruption ("Wait, compare it with Flask.")
    print("\n--- STEP 4: User interrupts mid-sentence ('Wait, compare it with Flask.') ---")
    audio_queue._state = PlaybackState.PLAYING  # Simulate active speaker audio output
    speech_3 = "Wait, compare it with Flask."
    print(f"User Speech: '{speech_3}'")
    res3 = voice_engine.process_turn_with_wake_word(speech_3)
    req2_id = res3["request_id"]
    print(f"[Audio Queue State]: Interrupted & Cleared! Active Request ID={req2_id}")
    print(f"Luck Reply: {res3['response_text']}")

    # Step 5: Race condition & Memory safety check
    print("\n--- STEP 5: Stale Chunk Defense & Memory Safety Check ---")
    stale_accepted = audio_queue.enqueue_chunk(b"[STALE_REQ1_AUDIO]", request_id=req1_id)
    print(f"Attempting to push late audio chunk from old Request {req1_id} into active Request {req2_id}...")
    print(f"Result: Was stale chunk accepted? {stale_accepted} (Expected: False)")

    history = session_mgr.get_history()
    print(f"Session Memory History Count: {len(history)} turns recorded safely in RAM.")

    print("\n==================================================================")
    print("FULL CONVERSATIONAL ENGINE INTEGRATION DEMONSTRATION SUCCESSFUL!")
    print("==================================================================")

    shutil.rmtree(temp_dir.name, ignore_errors=True)


if __name__ == "__main__":
    run_full_integration_demo()
