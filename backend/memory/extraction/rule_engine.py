"""Rule Engine for local NLU pre-screening.

Screens obvious, non-memorable utterances (greetings, gratitude, ephemeral queries)
locally without hitting the Gemini API, saving latency and cost.
"""

from __future__ import annotations

import re

from backend.memory.models.schemas import ClassificationResult

# Greetings (case-insensitive, exact matches with optional trailing punctuation/assistant name)
_GREETINGS = re.compile(
    r"^(hello|hi|hey|good\s+(morning|afternoon|evening)|howdy|hola|yo)(\s+(hey\s+)?luck)?[\s.,!?]*$",
    re.IGNORECASE,
)

# Gratitude
_GRATITUDE = re.compile(
    r"^(thanks|thank\s+you|thank\s+you\s+very\s+much|tanks)[\s.,!?]*$",
    re.IGNORECASE,
)

# Simple acknowledgements or short affirmations
_SIMPLE_ACK = re.compile(
    r"^(ok|okay|yes|no|sure|fine|cool|great)[\s.,!?]*$",
    re.IGNORECASE,
)

# Ephemeral/temporary queries or standard commands
_TEMP_QUERIES = re.compile(
    r"^(what\s+time\s+is\s+it|tell\s+me\s+a\s+joke|what\s+is\s+the\s+date|what\s+day\s+is\s+it)[\s.,!?]*$",
    re.IGNORECASE,
)


def pre_screen(utterance: str) -> ClassificationResult | None:
    """Check if an utterance can be confidently ignored without AI extraction.

    Returns:
        ClassificationResult with should_save=False if matched.
        None if the sentence is ambiguous and needs AI processing.
    """
    text = (utterance or "").strip()
    if not text:
        return ClassificationResult(
            should_save=False,
            reason="Empty utterance ignored",
            source="rule",
        )

    if _GREETINGS.match(text):
        return ClassificationResult(
            should_save=False,
            reason="Greeting ignored",
            source="rule",
        )

    if _GRATITUDE.match(text):
        return ClassificationResult(
            should_save=False,
            reason="Gratitude statement ignored",
            source="rule",
        )

    if _SIMPLE_ACK.match(text):
        return ClassificationResult(
            should_save=False,
            reason="Simple acknowledgement ignored",
            source="rule",
        )

    if _TEMP_QUERIES.match(text):
        return ClassificationResult(
            should_save=False,
            reason="Temporary query ignored",
            source="rule",
        )

    return None
