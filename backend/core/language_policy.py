"""Centralized language policy for Hey Luck.

Rule:
- Whenever Hey Luck responds in Telugu, the default output format is
  natural conversational Roman Telugu (Telugu written in English letters),
  retaining common English technical terms naturally.
- Telugu Unicode script is used ONLY when explicitly requested by the user
  or when the task genuinely requires Telugu script output (e.g. writing,
  reading, or translating explicitly into Telugu script).
- Explicit user instructions for English, Roman Telugu, or Telugu script
  for the current turn always override the default.
"""

from __future__ import annotations

import re
from typing import Literal

LanguageMode = Literal["en", "roman_te", "mixed_roman_te", "script_te"]

_TELUGU_UNICODE_RE = re.compile(r"[\u0C00-\u0C7F]")
_LATIN_RE = re.compile(r"[A-Za-z]")

_EXPLICIT_TELUGU_SCRIPT_RE = re.compile(
    r"(?:"
    r"\b(?:in\s+)?telugu\s+(?:script|letters?|alphabet|unicode|lipi|font)\b"
    r"|\btelugu\s+script\s+lo\b"
    r"|\btelugu\s+lo\s+rayi\b"
    r"|\bwrite\s+(?:this|it|that)?\s*in\s+telugu\s+script\b"
    r"|\btranslate\b.*\b(?:to|into)\s+telugu\s+script\b"
    r"|తెలుగు\s*(?:లిపిలో|లిపి|అక్షరాలలో|అక్షరాల్లో)"
    r"|తెలుగులో\s*రాయండి"
    r")",
    re.IGNORECASE,
)

_EXPLICIT_ROMAN_TELUGU_RE = re.compile(
    r"(?:"
    r"\broman\s+telugu\b"
    r"|\btelugu\s+in\s+english\s+(?:letters?|script)\b"
    r"|\btenglish\b"
    r")",
    re.IGNORECASE,
)

_EXPLICIT_ENGLISH_RE = re.compile(
    r"(?:"
    r"\b(?:reply|respond|answer|speak|write|explain)\s+(?:only\s+)?in\s+english\b"
    r"|\bin\s+english\s+(?:please|only)\b"
    r"|\benglish\s+lo\s+(?:cheppu|cheppandi|matladu|matladandi)\b"
    r"|ఇంగ్లీష్\s*లో\s*(?:చెప్పు|చెప్పండి|మాట్లాడండి)"
    r")",
    re.IGNORECASE,
)

_TELUGU_WORDS_IN_LATIN_RE = re.compile(
    r"\b(?:"
    r"nenu|nuvvu|meeru|manam|naku|meeku|manaku|mee|naa|"
    r"ela|enti|ekkada|eppudu|enduku|evaru|"
    r"cheppu|cheppandi|cheyi|cheyandi|chestunnanu|chesanu|"
    r"undi|unnayi|unnaru|unnanu|unna|kavali|vaddu|avunu|kadu|"
    r"konchem|ivvandi|chudu|chudandi|vinandi|eroju|repu|ninna|ippudu|"
    r"samayam|tarvata|bagundi|namaskaram|dhanyavadalu"
    r")\b",
    re.IGNORECASE,
)


def has_explicit_telugu_script_request(user_message: str) -> bool:
    """Return True when the user explicitly requests Telugu script output."""
    return bool(_EXPLICIT_TELUGU_SCRIPT_RE.search(user_message or ""))


def has_explicit_english_request(user_message: str) -> bool:
    """Return True when the user explicitly requests an English reply."""
    return bool(_EXPLICIT_ENGLISH_RE.search(user_message or ""))


def resolve_language_mode(
    user_message: str,
    detected_language: str | None = None,
) -> LanguageMode:
    """Resolve authoritative output language mode for the current turn.

    Priority order:
    1. Explicit English instruction -> ``'en'``
    2. Explicit Telugu script requirement/request -> ``'script_te'``
    3. Explicit Roman Telugu request -> ``'roman_te'``
    4. Detected/inferred Telugu or Telugu+English -> ``'roman_te'`` / ``'mixed_roman_te'``
    5. Default -> ``'en'``
    """
    msg = (user_message or "").strip()

    if has_explicit_english_request(msg):
        return "en"
    if has_explicit_telugu_script_request(msg):
        return "script_te"
    if _EXPLICIT_ROMAN_TELUGU_RE.search(msg):
        return "roman_te"

    lang_norm = (detected_language or "").strip().lower()
    if lang_norm in ("mixed", "te-en"):
        return "mixed_roman_te"
    if lang_norm in ("te", "te-in"):
        return "roman_te"

    has_te_unicode = bool(_TELUGU_UNICODE_RE.search(msg))
    has_te_roman = bool(_TELUGU_WORDS_IN_LATIN_RE.search(msg))
    has_latin = bool(_LATIN_RE.search(msg))

    if has_te_unicode and has_latin:
        return "mixed_roman_te"
    if has_te_unicode:
        return "roman_te"
    if has_te_roman:
        return "mixed_roman_te" if lang_norm not in ("te", "te-in") else "roman_te"

    if lang_norm in ("en", "en-in"):
        return "en"
    return "en"


def build_system_language_policy() -> str:
    """Return the centralized system-level language policy shared across all AI providers."""
    return (
        "LANGUAGE POLICY (MANDATORY ACROSS ALL PROVIDERS): "
        "Whenever you respond in Telugu, you MUST use natural conversational Roman Telugu "
        "(Telugu written in English letters, e.g. 'Nenu mee request ni process chestunnanu. Konchem time ivvandi.') "
        "by default — NEVER use awkward literal translations, and retain common English technical terms "
        "(such as file, browser, app, error, task, reminder, search) naturally. "
        "Use Telugu Unicode script (తెలుగు లిపి) ONLY when the user explicitly requests Telugu script "
        "or the task genuinely requires Telugu-script output (such as writing, reading, or script-specific translation). "
        "If the user communicates in English or asks for English, respond in clear English. "
        "An explicit language instruction for the current turn always overrides the default. "
        "Apply this consistently to acknowledgements, progress updates, tool results, continuations, clarifications, errors, and final replies."
    )


def build_turn_language_directive(
    user_message: str,
    detected_language: str | None = None,
    *,
    concise_followup: bool = False,
) -> str:
    """Return a per-turn language directive matching the resolved LanguageMode."""
    mode = resolve_language_mode(user_message, detected_language)

    if mode == "script_te":
        if concise_followup:
            return "- Respond in Telugu Unicode script (తెలుగు లిపి) as explicitly requested by the user.\n"
        return (
            "CURRENT UTTERANCE LANGUAGE POLICY: Telugu Unicode script explicitly requested/required. "
            "Respond naturally in Telugu script (తెలుగు లిపి)."
        )

    if mode == "roman_te":
        if concise_followup:
            return (
                "- Respond ONLY in natural conversational Roman Telugu (Telugu in English letters, "
                "keeping common English technical terms naturally). Do NOT output Telugu Unicode script.\n"
            )
        return (
            "CURRENT UTTERANCE LANGUAGE POLICY: Telugu (DEFAULT ROMAN TELUGU). "
            "You MUST respond in natural, conversational Roman Telugu (Telugu written using English letters, "
            "e.g. 'Nenu mee request ni check chestunnanu. Konchem time ivvandi.'), keeping English technical words naturally. "
            "Do NOT write Telugu Unicode script unless the user explicitly asks for Telugu script."
        )

    if mode == "mixed_roman_te":
        if concise_followup:
            return (
                "- Respond in natural conversational Roman Telugu mixed with common English technical/everyday words. "
                "Do NOT output Telugu Unicode script.\n"
            )
        return (
            "CURRENT UTTERANCE LANGUAGE POLICY: Mixed Telugu+English (DEFAULT ROMAN TELUGU). "
            "Reply naturally in Roman Telugu + English code-switching using English letters "
            "(retaining technical terms in English). Do NOT use Telugu Unicode script unless explicitly requested."
        )

    if concise_followup:
        return "- Respond in clear, natural English matching the user's request.\n"
    return (
        "CURRENT UTTERANCE LANGUAGE POLICY: English. "
        "You MUST reply in clear English. Do NOT switch to Telugu unless the user asks."
    )


_LOCALIZED_MESSAGES: dict[str, dict[str, str]] = {
    "task_cancelled": {
        "en": "Okay, I cancelled that task.",
        "roman_te": "Sare, nenu aa task ni cancel chesanu.",
        "script_te": "సరే, నేను ఆ టాస్క్‌ను రద్దు చేశాను.",
    },
    "task_interrupted": {
        "en": "Task execution was interrupted by the user.",
        "roman_te": "Task madhyalo aagipoindi, meeru interrupt chesaru.",
        "script_te": "మీరు మధ్యలో ఆపడం వల్ల పని నిలిచిపోయింది.",
    },
    "max_steps_stopped": {
        "en": "Stopped after {steps} steps before all requested actions finished. Progress: {progress}",
        "roman_te": "{steps} steps tarvata task ni aapesanu, anni actions inka complete avvaledu. Ipudu varaku jarigindi: {progress}",
        "script_te": "{steps} దశల తర్వాత పని ఆపబడింది. ఇప్పటివరకు జరిగినది: {progress}",
    },
    "ack_uncompleted": {
        "en": "I acknowledged your request ('{req}'), but could not execute the necessary action or retrieve a complete answer.",
        "roman_te": "Mee request ('{req}') process cheyadaniki try chesanu, kani complete answer raledu mariyu tool execution kuda jaragaledu.",
        "script_te": "మీ అభ్యర్థనను పూర్తి చేయడానికి ప్రయత్నించాను, కానీ పూర్తి సమాధానం లేదా యాక్షన్ లభించలేదు.",
    },
    "task_error": {
        "en": "Task encountered errors: {details}",
        "roman_te": "Ee task lo konni errors vachayi: {details}",
        "script_te": "ఈ పనిలో లోపాలు ఎదురయ్యాయి: {details}",
    },
    "time_reply": {
        "en": "{value}.",
        "roman_te": "Ippudu samayam {value}.",
        "script_te": "ఇప్పుడు సమయం {value}.",
    },
    "date_reply": {
        "en": "{value}.",
        "roman_te": "Eroju date {value}.",
        "script_te": "ఈరోజు తేదీ {value}.",
    },
    "media_pause": {"en": "Paused playback.", "roman_te": "Playback pause chesanu.", "script_te": "ప్లేబ్యాక్ ఆపాను."},
    "media_resume": {"en": "Resumed playback.", "roman_te": "Playback malli start chesanu.", "script_te": "ప్లేబ్యాక్ కొనసాగించాను."},
    "media_stop": {"en": "Stopped playback.", "roman_te": "Playback stop chesanu.", "script_te": "ప్లేబ్యాక్ పూర్తిగా ఆపాను."},
    "media_next": {"en": "Playing next track.", "roman_te": "Next song play chestunnanu.", "script_te": "తర్వాతి పాట ప్లే చేస్తున్నాను."},
    "media_previous": {"en": "Playing previous track.", "roman_te": "Previous song play chestunnanu.", "script_te": "మునుపటి పాట ప్లే చేస్తున్నాను."},
    "media_volume_up": {"en": "Volume increased.", "roman_te": "Volume penchanu.", "script_te": "వాల్యూమ్ పెంచాను."},
    "media_volume_down": {"en": "Volume decreased.", "roman_te": "Volume tagginchanu.", "script_te": "వాల్యూమ్ తగ్గించాను."},
    "media_mute": {"en": "Audio muted.", "roman_te": "Audio mute chesanu.", "script_te": "ఆడియో మ్యూట్ చేశాను."},
    "win_show_desktop": {"en": "Showing desktop.", "roman_te": "Desktop chupistunnanu.", "script_te": "డెస్క్‌టాప్ చూపిస్తున్నాను."},
    "win_minimize": {"en": "Minimized window.", "roman_te": "Window minimize chesanu.", "script_te": "విండో మినిమైజ్ చేశాను."},
    "win_maximize": {"en": "Maximized window.", "roman_te": "Window maximize chesanu.", "script_te": "విండో మాక్సిమైజ్ చేశాను."},
}


def format_policy_message(
    key: str,
    *,
    user_message: str = "",
    detected_language: str | None = None,
    **kwargs: object,
) -> str:
    """Format a deterministic system/status/tool message adhering to LanguageMode."""
    mode = resolve_language_mode(user_message, detected_language)
    lang_bucket = "roman_te" if mode in ("roman_te", "mixed_roman_te") else mode
    templates = _LOCALIZED_MESSAGES.get(key, {})
    template = templates.get(lang_bucket) or templates.get("en") or ""
    return template.format(**kwargs) if kwargs else template
