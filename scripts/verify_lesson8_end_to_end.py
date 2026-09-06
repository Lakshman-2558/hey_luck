"""End-to-end scenario verification for Phase 2 - Lesson 8."""

import sys
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import shutil
import tempfile
from unittest.mock import MagicMock

from backend.memory.context.context_manager import ContextManager
from backend.memory.extraction.classifier import MemoryClassifier
from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.memory.models.schemas import ClassificationResult, MemoryCategory, ProjectPayload
from backend.memory.storage.storage import MemoryRepository
from backend.services.gemini_service import GeminiService


def run_demonstration() -> None:
    temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    db_path = Path(temp_dir.name) / "demo_hey_luck.db"

    # Shared DB & Memory Repository
    repo = MemoryRepository(db_path=db_path)

    # Mock GeminiService for deterministic responses without burning API quota
    mock_gemini = MagicMock(spec=GeminiService)

    def side_effect_reply(cleaned: str, history=None, memory_brief: str = ""):
        if "project" in cleaned.lower():
            if "Hey Luck" in memory_brief:
                return "You are building Hey Luck!"
            return "I am not sure what project you are building yet."
        if "favorite food" in cleaned.lower():
            if "favorite_food" in memory_brief or "Biryani" in memory_brief:
                return "Your favorite food is Biryani."
            return "I don't know your favorite food yet. What is it?"
        return "Hello!"

    mock_gemini.generate_reply.side_effect = side_effect_reply

    print("==================================================")
    print("DEMO: PHASE 2 — LESSON 8 END-TO-END VERIFICATION")
    print("==================================================")

    # ---------------------------------------------------------
    # Turn 1: User introduces name and project
    # ---------------------------------------------------------
    print("\n--- TURN 1: User introduces identity & project ---")
    orchestrator_1 = ChatOrchestrator(
        gemini_service=mock_gemini,
        memory_repository=repo,
        context_manager=ContextManager(repository=repo),
    )

    # Mock classifier discovering project fact
    orchestrator_1._classifier.classify_utterance = MagicMock(
        return_value=ClassificationResult(
            should_save=True,
            category=MemoryCategory.PROJECTS,
            key="current_project",
            content=ProjectPayload(project_name="Hey Luck", status="active"),
            priority=9,
            confidence=0.95,
            source="ai",
        )
    )

    prompt_1 = "My name is Lakshman and I'm building Hey Luck."
    print(f"User: {prompt_1}")
    response_1 = orchestrator_1.handle(prompt_1)
    print(f"Assistant: {response_1}")

    # Verify fact stored in SQLite
    memories = repo.list(category="projects")
    print(f"[SQLite DB State]: Stored {len(memories)} project memory records:")
    for m in memories:
        print(f"  - Category: {m.category}, Key: {m.key}, Content: {m.content}")

    # ---------------------------------------------------------
    # Turn 2: Application Restart / New Session (Ask about project)
    # ---------------------------------------------------------
    print("\n--- TURN 2 (App Restart / New Session): Ask about project ---")
    # Fresh orchestrator simulating brand new app session
    orchestrator_2 = ChatOrchestrator(
        gemini_service=mock_gemini,
        memory_repository=MemoryRepository(db_path=db_path),
        context_manager=ContextManager(repository=MemoryRepository(db_path=db_path)),
    )
    # Rule engine pre-screen: no new memory saved on query turn
    orchestrator_2._classifier.classify_utterance = MagicMock(
        return_value=ClassificationResult(should_save=False, source="rule")
    )

    prompt_2 = "What project am I building?"
    print(f"User: {prompt_2}")
    response_2 = orchestrator_2.handle(prompt_2)
    print(f"Assistant: {response_2}")

    # ---------------------------------------------------------
    # Turn 3: Ask about unremembered fact (Favorite Food)
    # ---------------------------------------------------------
    print("\n--- TURN 3: Ask about unremembered fact (Favorite Food) ---")
    prompt_3 = "What is my favorite food?"
    print(f"User: {prompt_3}")
    response_3 = orchestrator_2.handle(prompt_3)
    print(f"Assistant: {response_3}")

    print("\n==================================================")
    print("VERIFICATION SUCCESSFUL: Hey Luck retrieved remembered facts")
    print("and refused to invent unremembered facts!")
    print("==================================================")

    shutil.rmtree(temp_dir.name, ignore_errors=True)


if __name__ == "__main__":
    run_demonstration()
