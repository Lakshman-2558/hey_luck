"""Rule-based extraction of durable profile facts from a user utterance.

Phase 2 early approach: keywords/regex — no LLM required to save a name.
Later lessons can upgrade extraction with Gemini classification.
"""

from __future__ import annotations

import re

# "my name is Lakshman", "I am called Ravi", "myself Lakshman"
_NAME_PATTERNS = [
    re.compile(
        r"\b(?:my name is|i am called|i'm called|this is|myself)\s+([A-Za-z][A-Za-z.'-]{1,40})\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:i am|i'm)\s+([A-Za-z][A-Za-z.'-]{1,40})\b",
        re.IGNORECASE,
    ),
]

# Words that are not names after "I am ..."
_NAME_BLOCKLIST = {
    "a",
    "an",
    "the",
    "here",
    "there",
    "going",
    "trying",
    "looking",
    "feeling",
    "fine",
    "good",
    "okay",
    "ok",
    "ready",
    "back",
    "from",
    "not",
    "just",
    "called",
}


def extract_display_name(utterance: str) -> str | None:
    """Return a display name if the utterance clearly states one."""
    text = (utterance or "").strip()
    if not text:
        return None
    for pattern in _NAME_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        candidate = match.group(1).strip(" .,!?:;")
        if candidate.lower() in _NAME_BLOCKLIST:
            continue
        if len(candidate) < 2:
            continue
        return candidate.title()
    return None
