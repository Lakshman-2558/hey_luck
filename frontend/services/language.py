"""Language helpers for multilingual STT/TTS/prompt behavior."""

from __future__ import annotations

import re

# Scripts we care about for Indian + English voice chat.
_TELUGU = re.compile(r"[\u0C00-\u0C7F]")
_DEVANAGARI = re.compile(r"[\u0900-\u097F]")  # Hindi/Marathi
_TAMIL = re.compile(r"[\u0B80-\u0BFF]")
_LATIN = re.compile(r"[A-Za-z]")

EDGE_VOICE_BY_LANG = {
    "te": "te-IN-ShrutiNeural",
    "hi": "te-IN-ShrutiNeural",
    "ta": "te-IN-ShrutiNeural",
    "mr": "te-IN-ShrutiNeural",
    "en": "te-IN-ShrutiNeural",
}

# Tried in order when STT_LANGUAGE=auto
# Prefer English first to reduce accidental Tamil/Telugu misclassification
# for users speaking in English.
AUTO_STT_LANGUAGES = ("en-IN", "te-IN", "hi-IN", "ta-IN")


def detect_lang_from_text(text: str) -> str:
    """Return a short lang code from written script (te/hi/ta/en)."""
    sample = text or ""
    counts = {
        "te": len(_TELUGU.findall(sample)),
        "hi": len(_DEVANAGARI.findall(sample)),
        "ta": len(_TAMIL.findall(sample)),
        "en": len(_LATIN.findall(sample)),
    }
    # Prefer native scripts over Latin when both appear (code-mix).
    script_scores = {k: v for k, v in counts.items() if k != "en"}
    best_script = max(script_scores, key=script_scores.get)
    if script_scores[best_script] > 0:
        return best_script
    if counts["en"] > 0:
        return "en"
    return "en"


def edge_voice_for_text(text: str, fallback_voice: str | None = None) -> str:
    """Pick an edge-tts voice that matches the reply script (defaults to ShrutiNeural for all)."""
    return "te-IN-ShrutiNeural"
