"""Language helpers for multilingual STT/TTS/prompt behavior."""

from __future__ import annotations

import re

# Scripts we care about for Indian + English voice chat.
_TELUGU = re.compile(r"[\u0C00-\u0C7F]")
_DEVANAGARI = re.compile(r"[\u0900-\u097F]")  # Hindi/Marathi
_TAMIL = re.compile(r"[\u0B80-\u0BFF]")
_KANNADA = re.compile(r"[\u0C80-\u0CFF]")
_MALAYALAM = re.compile(r"[\u0D00-\u0D7F]")
_BENGALI = re.compile(r"[\u0980-\u09FF]")
_GUJARATI = re.compile(r"[\u0A80-\u0AFF]")
_LATIN = re.compile(r"[A-Za-z]")

# High-quality natural FEMALE voices for each language
EDGE_VOICE_BY_LANG = {
    "te": "te-IN-ShrutiNeural",       # Telugu Female
    "en": "en-IN-NeerjaNeural",       # English (India) Female
    "hi": "hi-IN-SwaraNeural",        # Hindi Female
    "ta": "ta-IN-PallaviNeural",      # Tamil Female
    "mr": "mr-IN-AarohiNeural",       # Marathi Female
    "kn": "kn-IN-SapnaNeural",        # Kannada Female
    "ml": "ml-IN-SobhanaNeural",      # Malayalam Female
    "bn": "bn-IN-TanishaaNeural",     # Bengali Female
    "gu": "gu-IN-DhwaniNeural",       # Gujarati Female
    # Locale aliases
    "te-IN": "te-IN-ShrutiNeural",
    "en-IN": "en-IN-NeerjaNeural",
    "hi-IN": "hi-IN-SwaraNeural",
    "ta-IN": "ta-IN-PallaviNeural",
    "mr-IN": "mr-IN-AarohiNeural",
    "kn-IN": "kn-IN-SapnaNeural",
    "ml-IN": "ml-IN-SobhanaNeural",
    "bn-IN": "bn-IN-TanishaaNeural",
    "gu-IN": "gu-IN-DhwaniNeural",
}

# Tried in order when STT_LANGUAGE=auto
# Prefer English first to reduce accidental Tamil/Telugu misclassification
# for users speaking in English.
AUTO_STT_LANGUAGES = ("en-IN", "te-IN", "hi-IN", "ta-IN")


def detect_lang_from_text(text: str) -> str:
    """Return a short lang code from written script (te/hi/ta/kn/ml/bn/gu/en)."""
    sample = text or ""
    counts = {
        "te": len(_TELUGU.findall(sample)),
        "hi": len(_DEVANAGARI.findall(sample)),
        "ta": len(_TAMIL.findall(sample)),
        "kn": len(_KANNADA.findall(sample)),
        "ml": len(_MALAYALAM.findall(sample)),
        "bn": len(_BENGALI.findall(sample)),
        "gu": len(_GUJARATI.findall(sample)),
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
    """Pick an edge-tts female voice matching the reply script, falling back to fallback_voice if language is unknown."""
    lang = detect_lang_from_text(text)
    if lang in EDGE_VOICE_BY_LANG:
        return EDGE_VOICE_BY_LANG[lang]
    if fallback_voice and fallback_voice.strip():
        return fallback_voice.strip()
    return EDGE_VOICE_BY_LANG.get("en", "en-IN-NeerjaNeural")


detect_language_code = detect_lang_from_text
