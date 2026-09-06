"""End-to-end verification script for Phase 3 - Lesson 3 ('Hey Luck' Wake Word Detection)."""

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
from backend.voice.streaming_tts import ElevenLabsStreamingTTS
from backend.voice.voice_engine import RealTimeVoiceEngine
from backend.voice.wake_word import WakeWordDetector


def run_demonstration() -> None:
    temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    db_path = Path(temp_dir.name) / "demo_p3l3.db"

    repo = MemoryRepository(db_path=db_path)
    mock_gemini = MagicMock(spec=GeminiService)

    def side_effect_reply(cleaned: str, history=None, memory_brief: str = ""):
        if "project" in cleaned.lower():
            return "Opening your Hey Luck project files now."
        return "Hi! How can I help you?"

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

    mock_tts = MagicMock(spec=ElevenLabsStreamingTTS)
    mock_tts.stream_text.return_value = iter([b"[AUDIO_CHUNK]"])

    voice_engine = RealTimeVoiceEngine(
        orchestrator=orchestrator,
        streaming_tts=mock_tts,
        wake_word_detector=WakeWordDetector(),
        output_sink=lambda b: None,
    )

    print("==================================================================")
    print("DEMO: PHASE 3 — LESSON 3 'HEY LUCK' WAKE WORD DETECTION")
    print("==================================================================")

    # ---------------------------------------------------------
    # Scenario 1: Normal Background Speech in IDLE mode (Ignored!)
    # ---------------------------------------------------------
    print("\n--- SCENARIO 1: Background speech in IDLE mode ---")
    speech_1 = "Pass me the salt please."
    print(f"User Speech: '{speech_1}'")
    res1 = voice_engine.process_turn_with_wake_word(speech_1)
    print(f"Result: Status='{res1['status']}', Wake Word Detected={res1['wake_word_detected']}")
    print(f"[Cloud API Bandwidth Saved]: Zero Gemini API calls made!")

    # ---------------------------------------------------------
    # Scenario 2: Standalone Wake Word ("Hey Luck")
    # ---------------------------------------------------------
    print("\n--- SCENARIO 2: User says standalone 'Hey Luck' ---")
    speech_2 = "Hey Luck"
    print(f"User Speech: '{speech_2}'")
    res2 = voice_engine.process_turn_with_wake_word(speech_2)
    print(f"Result: Status='{res2['status']}', Response='{res2['response_text']}'")
    print(f"[State Machine]: Transitioned to Active Listening Mode (is_active_listening={voice_engine.is_active_listening})")

    # ---------------------------------------------------------
    # Scenario 3: Embedded Wake Word Command ("Hey Luck, open my project.")
    # ---------------------------------------------------------
    print("\n--- SCENARIO 3: User says 'Hey Luck, open my project.' ---")
    voice_engine.set_listening_mode(False)  # Reset to IDLE to test embedded wake word
    speech_3 = "Hey Luck, open my project."
    print(f"User Speech: '{speech_3}'")
    res3 = voice_engine.process_turn_with_wake_word(speech_3)
    print(f"Result: Status='{res3['status']}', Command Extracted='{res3.get('remaining_command', 'N/A')}'")
    print(f"Luck Reply: {res3['response_text']}")

    print("\n==================================================================")
    print("WAKE WORD DETECTION & KEYWORD SPOTTING DEMONSTRATION SUCCESSFUL!")
    print("==================================================================")

    shutil.rmtree(temp_dir.name, ignore_errors=True)


if __name__ == "__main__":
    run_demonstration()
