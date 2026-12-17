"""Memory Extractor module — extracts structured long-term memory payloads using Gemini.

Defines structured NLU instructions and extraction prompts. Decides memory categories,
updates keys, structured content payloads, priority, and confidence.
"""

from __future__ import annotations

import json
from typing import Any

from backend.ai import AIProvider, ModelProfileName, build_routing_kwargs, get_ai_manager
from backend.core.logging import get_logger
from backend.memory.models.schemas import ClassificationResult

logger = get_logger(__name__)

EXTRACTION_INSTRUCTIONS = """
Analyze the user's utterance and determine if it contains a long-term personal fact, preference, goal, project, skill, task, or reminder.

Return a JSON object conforming exactly to the ClassificationResult schema:
{
  "should_save": boolean (true if a persistent, useful fact/task/goal was found),
  "category": string or null (one of: personal, preferences, goals, projects, skills, tasks, reminders, notes, other),
  "key": string or null (snake_case identifier for updates, e.g., "display_name", "favorite_editor", "target_career"),
  "content": string, object, or null (The value/payload to save. If category is 'tasks', 'reminders', 'goals', 'preferences', or 'projects', content must match their respective payload schemas exactly),
  "priority": integer (0 to 10. Higher for names/goals, lower for minor notes),
  "confidence": float (0.0 to 1.0. High for direct claims, low for vague statements),
  "reason": string or null (Short explanation of why it was classified this way)
}

Specialized payload guidelines for the 'content' field:
- tasks: {"title": "Task description", "status": "pending"}
- reminders: {"message": "Reminder message", "trigger_time": "ISO datetime string"}
- goals: {"goal_description": "Goal description", "status": "active"}
- preferences: {"pref_key": "name_of_pref", "value": "value_of_pref"}
- projects: {"project_name": "name_of_project", "tech_stack": ["Python", "SQLite"]}
- personal / notes / other: Plain string text.

Rules for ignore/save:
- Greetings, gratitude, and general questions must have should_save = false.
- Ambiguous or temporary information must have should_save = false.
- Explicit facts or stable long-term traits must have should_save = true.
"""


class MemoryExtractor:
    """Uses AIProvider structured NLU outputs to classify memory payloads."""

    def __init__(
        self,
        ai_provider: AIProvider | None = None,
        gemini_service: Any | None = None,
    ) -> None:
        self._provider = ai_provider or gemini_service or get_ai_manager()

    @property
    def _gemini(self) -> AIProvider:
        """Backwards compatibility accessor."""
        return self._provider

    def extract(self, utterance: str) -> ClassificationResult:
        """Invokes AI structured extraction NLU and returns a validated ClassificationResult.

        Ensures errors are gracefully captured so that memory failures do not disrupt chat.
        """
        cleaned = (utterance or "").strip()
        if not cleaned:
            return ClassificationResult(
                should_save=False,
                reason="Empty utterance",
                source="ai",
            )

        prompt = (
            f"{EXTRACTION_INSTRUCTIONS}\n\n"
            f"User Utterance: \"{cleaned}\"\n\n"
            f"JSON Output:"
        )

        try:
            raw_json = self._provider.generate_structured(
                prompt=prompt,
                response_schema=ClassificationResult,
                **build_routing_kwargs(
                    self._provider,
                    profile=ModelProfileName.FAST_CHAT,
                    task_category="memory_extraction",
                ),
            )
            parsed = json.loads(raw_json)
            # Ensure the source is marked as AI-extracted
            parsed["source"] = "ai"
            return ClassificationResult(**parsed)
        except Exception as exc:
            logger.exception("AI structured memory extraction failed gracefully")
            # Safe non-blocking fallback
            return ClassificationResult(
                should_save=False,
                reason=f"AI extraction failure: {exc}",
                source="ai",
            )
