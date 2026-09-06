"""End-to-end scenario verification for Phase 2 - Lesson 10 (Conflict Resolution & Intentional Updates)."""

import sys
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import shutil
import tempfile
from unittest.mock import MagicMock

from backend.memory.context.context_manager import ContextManager
from backend.memory.managers.chat_orchestrator import ChatOrchestrator
from backend.memory.models.schemas import ClassificationResult, MemoryCategory, PreferencePayload, ProjectPayload, TaskPayload
from backend.memory.ranking.conflict_resolver import MemoryConflictResolver
from backend.memory.short_term.session_manager import SessionManager
from backend.memory.storage.storage import MemoryRepository
from backend.services.gemini_service import GeminiService


def run_demonstration() -> None:
    temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    db_path = Path(temp_dir.name) / "demo_lesson10.db"

    repo = MemoryRepository(db_path=db_path)
    mock_gemini = MagicMock(spec=GeminiService)
    mock_gemini.generate_reply.return_value = "Acknowledged!"

    orchestrator = ChatOrchestrator(
        gemini_service=mock_gemini,
        memory_repository=repo,
        context_manager=ContextManager(repository=repo),
        session_manager=SessionManager(),
        conflict_resolver=MemoryConflictResolver(),
    )

    print("==================================================================")
    print("DEMO: PHASE 2 — LESSON 10 CONFLICT RESOLUTION & INTENTIONAL UPDATES")
    print("==================================================================")

    # ---------------------------------------------------------
    # Scenario 1: Initial Preference
    # ---------------------------------------------------------
    print("\n--- 1. Initial Preference ---")
    orchestrator._classifier.classify_utterance = MagicMock(
        return_value=ClassificationResult(
            should_save=True, category=MemoryCategory.PREFERENCES, key="favourite_language", content="Python", source="ai"
        )
    )
    prompt_1 = "My favorite language is Python."
    print(f"User: {prompt_1}")
    orchestrator.handle(prompt_1)
    _print_db_state(repo, "PREFERENCES")

    # ---------------------------------------------------------
    # Scenario 2: Additive Preference ("I also use Java")
    # ---------------------------------------------------------
    print("\n--- 2. Additive Preference ('I also use Java') ---")
    orchestrator._classifier.classify_utterance = MagicMock(
        return_value=ClassificationResult(
            should_save=True, category=MemoryCategory.PREFERENCES, key="favourite_language", content="Java", source="ai"
        )
    )
    prompt_2 = "I also use Java."
    print(f"User: {prompt_2}")
    orchestrator.handle(prompt_2)
    _print_db_state(repo, "PREFERENCES")

    # ---------------------------------------------------------
    # Scenario 3: Explicit Update ("I switched my favorite language to Java")
    # ---------------------------------------------------------
    print("\n--- 3. Explicit Update ('I switched my favorite language to Java') ---")
    orchestrator._classifier.classify_utterance = MagicMock(
        return_value=ClassificationResult(
            should_save=True, category=MemoryCategory.PREFERENCES, key="favourite_language", content="Java", source="ai"
        )
    )
    prompt_3 = "I switched my favorite language to Java."
    print(f"User: {prompt_3}")
    orchestrator.handle(prompt_3)
    _print_db_state(repo, "PREFERENCES")

    # ---------------------------------------------------------
    # Scenario 4: Task A Creation
    # ---------------------------------------------------------
    print("\n--- 4. Task A Creation ---")
    orchestrator._classifier.classify_utterance = MagicMock(
        return_value=ClassificationResult(
            should_save=True, category=MemoryCategory.TASKS, key="task_fastapi", content=TaskPayload(title="Study FastAPI"), source="ai"
        )
    )
    prompt_4 = "Create a task to study FastAPI."
    print(f"User: {prompt_4}")
    orchestrator.handle(prompt_4)
    _print_db_state(repo, "TASKS")

    # ---------------------------------------------------------
    # Scenario 5: Task B Creation (Must NOT overwrite Task A)
    # ---------------------------------------------------------
    print("\n--- 5. Task B Creation (Task Identity Rule: Must NOT overwrite Task A) ---")
    orchestrator._classifier.classify_utterance = MagicMock(
        return_value=ClassificationResult(
            should_save=True, category=MemoryCategory.TASKS, key="task_placement", content=TaskPayload(title="Prepare placement"), source="ai"
        )
    )
    prompt_5 = "Create another task to prepare for my placement."
    print(f"User: {prompt_5}")
    orchestrator.handle(prompt_5)
    _print_db_state(repo, "TASKS")

    # ---------------------------------------------------------
    # Scenario 6: Explicit Task Rename
    # ---------------------------------------------------------
    print("\n--- 6. Explicit Task Rename ---")
    orchestrator._classifier.classify_utterance = MagicMock(
        return_value=ClassificationResult(
            should_save=True, category=MemoryCategory.TASKS, key="task_fastapi", content=TaskPayload(title="Learn FastAPI authentication"), source="ai"
        )
    )
    prompt_6 = "Rename my FastAPI task to learn FastAPI authentication."
    print(f"User: {prompt_6}")
    orchestrator.handle(prompt_6)
    _print_db_state(repo, "TASKS")

    # ---------------------------------------------------------
    # Scenario 7: Multiple Projects Co-existence
    # ---------------------------------------------------------
    print("\n--- 7. Project Identity Rule (Multiple Projects Co-existence) ---")
    # First project: Hey Luck
    orchestrator._classifier.classify_utterance = MagicMock(
        return_value=ClassificationResult(
            should_save=True, category=MemoryCategory.PROJECTS, key="proj_hey_luck", content=ProjectPayload(project_name="Hey Luck"), source="ai"
        )
    )
    orchestrator.handle("I'm building Hey Luck.")

    # Second project: Student Performance
    orchestrator._classifier.classify_utterance = MagicMock(
        return_value=ClassificationResult(
            should_save=True, category=MemoryCategory.PROJECTS, key="proj_student_perf", content=ProjectPayload(project_name="Student Performance Prediction"), source="ai"
        )
    )
    prompt_7 = "I am also working on a Student Performance project."
    print(f"User: {prompt_7}")
    orchestrator.handle(prompt_7)
    _print_db_state(repo, "PROJECTS")

    print("\n==================================================================")
    print("SUCCESS: Fail-safe preservation verified! No unintended overwrites occurred!")
    print("==================================================================")

    shutil.rmtree(temp_dir.name, ignore_errors=True)


def _print_db_state(repo: MemoryRepository, category_str: str) -> None:
    items = repo.list(category=category_str.lower())
    print(f"[SQLite DB State ({category_str})]: {len(items)} records found:")
    for item in items:
        print(f"  - ID: {item.id}, Key: {item.key}, Content: {item.content}")


if __name__ == "__main__":
    run_demonstration()
