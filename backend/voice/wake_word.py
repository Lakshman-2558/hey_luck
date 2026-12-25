"""Wake Word Detector & Keyword Spotting (KWS) for 'Hey Luck' (Phase 3 - Lesson 3).

Monitors background audio streams locally using zero cloud LLM bandwidth during idle state.
Triggers listening mode upon detecting 'Hey Luck' or embedded wake phrase commands.
"""

from __future__ import annotations

import re
from typing import NamedTuple

from backend.core.logging import get_logger

logger = get_logger(__name__)

# Primary wake word variations and common phonetic / multilingual STT near-matches
WAKE_WORD_PATTERNS = (
    r"\bhey[\s,.\-!?]*luck\b",
    r"\bhi[\s,.\-!?]*luck\b",
    r"\bhello[\s,.\-!?]*luck\b",
    r"\bhay[\s,.\-!?]*luck\b",
    r"\bhe[\s,.\-!?]*luck\b",
    r"\ba[\s,.\-!?]*luck\b",
    r"\bok(?:ay)?[\s,.\-!?]*luck\b",
    r"\bhey[\s,.\-!?]*look\b",
    r"\bhey[\s,.\-!?]*luke\b",
    r"\bhey[\s,.\-!?]*lak(?:h)?\b",
    r"\bhey[\s,.\-!?]*lock\b",
    r"\bhey[\s,.\-!?]*lug\b",
    r"హే[\s,.\-!?]*లక్",
    r"హే[\s,.\-!?]*లాక్",
    r"हे[\s,.\-!?]*ल[कख]",
)

SLEEP_COMMAND_PATTERNS = (
    r"^(?:hey[\s,.\-!?]*luck[,\s]+)?(?:go\s+to\s+sleep|sleep\s+mode|stop\s+listening|stand\s*by|pause\s+listening)$",
    r"^bye\s+(?:hey\s+)?luck$",
)


class WakeWordResult(NamedTuple):
    """Result of wake word detection analysis."""

    detected: bool
    wake_phrase: str
    remaining_command: str


class WakeWordDetector:
    """Local Keyword Spotter analyzing text/phonetic streams for 'Hey Luck'."""

    def __init__(self, wake_word: str = "Hey Luck") -> None:
        self._wake_word = wake_word.strip().lower()
        self._patterns = [re.compile(p, re.IGNORECASE) for p in WAKE_WORD_PATTERNS]
        self._sleep_patterns = [re.compile(p, re.IGNORECASE) for p in SLEEP_COMMAND_PATTERNS]

    def is_sleep_command(self, transcript: str) -> bool:
        """Return True if transcript asks Hey Luck to return to wake-word standby."""
        cleaned = (transcript or "").strip(" ,.!?")
        if not cleaned:
            return False
        return any(p.match(cleaned) for p in self._sleep_patterns)

    def detect(self, transcript: str) -> WakeWordResult:
        """Analyze transcript for 'Hey Luck' wake word.

        Returns WakeWordResult indicating if detected, matched phrase, and any remaining command text.
        Example: "Hey Luck, what is FastAPI?" -> detected=True, command="what is FastAPI?"
        """
        cleaned = (transcript or "").strip()
        if not cleaned:
            return WakeWordResult(detected=False, wake_phrase="", remaining_command="")

        for pattern in self._patterns:
            match = pattern.search(cleaned)
            if match:
                matched_phrase = match.group(0)
                # Extract text after the wake word if user spoke wake word + command in single turn
                remaining = cleaned[match.end() :].strip(" ,.!?")
                logger.info(
                    "Wake word detected! Phrase='%s', Remaining command='%s'",
                    matched_phrase,
                    remaining,
                )
                return WakeWordResult(
                    detected=True,
                    wake_phrase=matched_phrase,
                    remaining_command=remaining,
                )

        return WakeWordResult(detected=False, wake_phrase="", remaining_command="")
