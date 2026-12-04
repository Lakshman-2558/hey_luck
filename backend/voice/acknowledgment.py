"""Immediate In-Progress Task Acknowledgment for Voice Interactions (Phase 11).

Provides immediate feedback for consequential or long-running tasks.
IMPORTANT: Acknowledgment indicates IN PROGRESS only; it never claims success or completion.
"""

from __future__ import annotations

import re


_LONG_RUNNING_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(?:search|find|play|look up)\b.*?\b(?:on youtube|in youtube|youtube)\b", re.IGNORECASE), "Searching YouTube..."),
    (re.compile(r"\b(?:open|launch|start)\b.*?\b(?:word|winword|document)\b", re.IGNORECASE), "Opening Word..."),
    (re.compile(r"\b(?:open|launch|start)\b.*?\b(?:chrome|browser|edge|firefox)\b", re.IGNORECASE), "Opening browser..."),
    (re.compile(r"\b(?:check|read|open)\b.*?\b(?:email|emails|gmail|inbox)\b", re.IGNORECASE), "Checking your emails..."),
    (re.compile(r"\b(?:check|show|open)\b.*?\b(?:calendar|events|schedule)\b", re.IGNORECASE), "Checking your calendar..."),
    (re.compile(r"\b(?:create|make|generate)\b.*?\b(?:presentation|slides|powerpoint)\b", re.IGNORECASE), "Preparing presentation..."),
    (re.compile(r"\b(?:search|browse|look up)\b.*?\b(?:the web|google|online)\b", re.IGNORECASE), "Searching the web..."),
]


def get_in_progress_acknowledgment(query: str, tool_name: str | None = None) -> str | None:
    """Return a short in-progress acknowledgment for long-running/consequential operations.

    Returns None for simple, local, or fast-path queries.
    """
    if not query:
        return None

    q = query.strip()

    # Check tool name first if provided
    if tool_name:
        tl = tool_name.lower()
        if "youtube" in tl:
            return "Searching YouTube..."
        if "browser" in tl or "web" in tl:
            return "Checking online..."
        if "mail" in tl:
            return "Checking your emails..."
        if "calendar" in tl:
            return "Checking your calendar..."
        if "reminder" in tl:
            return "Setting that reminder..."

    # Check query regex patterns
    for pattern, ack in _LONG_RUNNING_PATTERNS:
        if pattern.search(q):
            return ack

    return None
