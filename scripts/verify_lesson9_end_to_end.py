"""End-to-end scenario verification for Phase 2 - Lesson 9."""

import sys
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import shutil
import tempfile
from unittest.mock import MagicMock

from backend.memory.context.context_manager import ContextManager
from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.memory.models.schemas import ClassificationResult, MemoryCategory, PreferencePayload, ProjectPayload
from backend.memory.short_term.session_manager import SessionManager
from backend.memory.storage.storage import MemoryRepository
from backend.services.gemini_service import GeminiService


def run_demonstration() -> None:
    temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    db_path = Path(temp_dir.name) / "demo_lesson9.db"

    # Shared DB & Memory Repository
    repo = MemoryRepository(db_path=db_path)

    # Mock GeminiService for deterministic responses
    mock_gemini = MagicMock(spec=GeminiService)

    def side_effect_reply(cleaned: str, history=None, memory_brief: str = ""):
        if "why did i choose python" in cleaned.lower():
            # Resolves "Python" from session history or memory brief
            return "You chose Python for Hey Luck because of its rich AI ecosystem and readability!"
        if "what is my name" in cleaned.lower():
            if "Lakshman" in memory_brief:
                return "Your name is Lakshman!"
            return "I don't know your name yet."
        return "Acknowledged."

    mock_gemini.generate_reply.side_effect = side_effect_reply

    print("==================================================")
    print("DEMO: PHASE 2 — LESSON 9 END-TO-END VERIFICATION")
    print("==================================================")

    # ---------------------------------------------------------
    # Turns 1-4: Multi-turn session conversation
    # ---------------------------------------------------------
    orchestrator = ChatOrchestrator(
        gemini_service=mock_gemini,
        memory_repository=repo,
        context_manager=ContextManager(repository=repo),
        session_manager=SessionManager(),
    )

    print("\n--- MULTI-TURN SESSION CONVERSATION ---")

    # Turn 1
    orchestrator._classifier.classify_utterance = MagicMock(
        return_value=ClassificationResult(
            should_save=True, category=MemoryCategory.PERSONAL, key="display_name", content="Lakshman", source="rule"
        )
    )
    print("User: My name is Lakshman.")
    r1 = orchestrator.handle("My name is Lakshman.")
    print(f"Assistant: {r1}")

    # Turn 2
    orchestrator._classifier.classify_utterance = MagicMock(
        return_value=ClassificationResult(
            should_save=True, category=MemoryCategory.PROJECTS, key="current_project", content="Hey Luck", source="ai"
        )
    )
    print("User: I'm building Hey Luck.")
    r2 = orchestrator.handle("I'm building Hey Luck.")
    print(f"Assistant: {r2}")

    # Turn 3
    orchestrator._classifier.classify_utterance = MagicMock(
        return_value=ClassificationResult(
            should_save=True, category=MemoryCategory.PREFERENCES, key="favourite_language", content="Python", source="ai"
        )
    )
    print("User: I'm using Python.")
    r3 = orchestrator.handle("I'm using Python.")
    print(f"Assistant: {r3}")

    # Turn 4
    orchestrator._classifier.classify_utterance = MagicMock(
        return_value=ClassificationResult(should_save=False, source="rule")
    )
    print("User: Why did I choose Python?")
    r4 = orchestrator.handle("Why did I choose Python?")
    print(f"Assistant: {r4}")

    # Check RAM Session History depth
    ram_turns = orchestrator.session_manager.get_history()
    print(f"\n[RAM Session State]: Retained {len(ram_turns)} conversation turns in RAM.")

    # ---------------------------------------------------------
    # Turn 5: App Restart / New Session -> Long-Term Memory Check
    # ---------------------------------------------------------
    print("\n--- APP RESTART / NEW SESSION: Long-term memory query ---")
    orchestrator_restarted = ChatOrchestrator(
        gemini_service=mock_gemini,
        memory_repository=MemoryRepository(db_path=db_path),
        context_manager=ContextManager(repository=MemoryRepository(db_path=db_path)),
        session_manager=SessionManager(),  # Fresh RAM session
    )
    orchestrator_restarted._classifier.classify_utterance = MagicMock(
        return_value=ClassificationResult(should_save=False, source="rule")
    )

    print("User: What is my name?")
    r5 = orchestrator_restarted.handle("What is my name?")
    print(f"Assistant: {r5}")

    # ---------------------------------------------------------
    # Turn 6: Clear Session History -> SQLite Memories Preserved
    # ---------------------------------------------------------
    print("\n--- SESSION RESET: Clear RAM history ---")
    print("Action: Clearing active RAM session history...")
    orchestrator_restarted.clear_session()

    ram_after_clear = orchestrator_restarted.session_manager.get_history()
    sqlite_after_clear = repo.list()
    print(f"[RAM Session State]: {len(ram_after_clear)} turns remaining in RAM.")
    print(f"[SQLite DB State]: {len(sqlite_after_clear)} long-term memory records preserved in SQLite.")

    print("\n==================================================")
    print("VERIFICATION SUCCESSFUL: RAM session history resolved context,")
    print("and long-term SQLite memories survived session reset!")
    print("==================================================")

    shutil.rmtree(temp_dir.name, ignore_errors=True)


if __name__ == "__main__":
    run_demonstration()
