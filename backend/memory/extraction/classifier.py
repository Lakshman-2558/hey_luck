"""Memory Classifier orchestrator module.

Coordinates local rule-based filtering and AI-based structured fact extraction.
It acts strictly as an orchestrator and does not interact with the database.
"""

from __future__ import annotations

from typing import Any

from backend.ai import AIProvider, get_ai_manager
from backend.core.logging import get_logger
from backend.memory.extraction.memory_extractor import MemoryExtractor
from backend.memory.extraction.rule_engine import pre_screen
from backend.memory.models.schemas import ClassificationResult

logger = get_logger(__name__)


class MemoryClassifier:
    """Orchestrates the hybrid memory NLU classification pipeline."""

    def __init__(
        self,
        ai_provider: AIProvider | None = None,
        gemini_service: Any | None = None,
    ) -> None:
        self._extractor = MemoryExtractor(ai_provider=ai_provider, gemini_service=gemini_service)

    def classify_utterance(self, utterance: str) -> ClassificationResult:
        """Process a user statement, screen it locally, or extract structured facts using AI.

        Returns:
            ClassificationResult detailing if/how the memory should be stored.
        """
        cleaned = (utterance or "").strip()
        if not cleaned:
            return ClassificationResult(
                should_save=False,
                reason="Empty utterance",
                source="rule",
            )

        logger.info("Classifying utterance: \"%s\"", cleaned)

        # 1. Check local pre-screening rules (gratitude, greetings, etc.)
        rule_result = pre_screen(cleaned)
        if rule_result is not None:
            logger.info("Rule Engine matched: %s", rule_result.reason)
            return rule_result

        # 2. Fall back to AI-assisted structured NLU extraction
        logger.info("Rule Engine passed — running AI structured extractor")
        return self._extractor.extract(cleaned)
