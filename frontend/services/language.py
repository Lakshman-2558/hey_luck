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
# Both English and Telugu are evaluated dynamically without hardcoding.
AUTO_STT_LANGUAGES = ("en-IN", "te-IN", "hi-IN", "ta-IN")

# Common English conversational, grammatical, and assistant command vocabulary
COMMON_ENGLISH_WORDS = frozenset({
    "a", "about", "above", "across", "after", "again", "against", "all", "almost",
    "alone", "along", "already", "also", "always", "am", "among", "an", "and",
    "another", "any", "anybody", "anyone", "anything", "anywhere", "are", "area",
    "around", "as", "ask", "at", "back", "bad", "be", "because", "become", "been",
    "before", "begin", "behind", "being", "below", "best", "better", "between",
    "big", "both", "browser", "but", "by", "call", "came", "can", "cannot", "cant",
    "case", "change", "check", "chrome", "clear", "click", "close", "come", "computer",
    "could", "day", "did", "different", "do", "does", "done", "dont", "down",
    "each", "early", "end", "english", "even", "every", "everyone", "everything",
    "face", "fact", "far", "fast", "few", "file", "find", "first", "folder", "for",
    "from", "get", "give", "go", "going", "good", "google", "great", "group",
    "had", "has", "have", "he", "hear", "help", "her", "here", "hey", "him", "his",
    "home", "how", "however", "i", "if", "in", "into", "is", "it", "its", "just",
    "keep", "kind", "know", "large", "last", "late", "later", "launch", "left",
    "let", "life", "like", "line", "listen", "little", "long", "look", "luck",
    "made", "make", "man", "many", "map", "maps", "may", "me", "mean", "media",
    "might", "more", "most", "move", "much", "music", "must", "my", "myself",
    "name", "need", "never", "new", "next", "night", "no", "not", "notepad",
    "nothing", "now", "number", "of", "off", "often", "ok", "okay", "old", "on",
    "once", "one", "only", "open", "or", "order", "other", "others", "our", "out",
    "over", "own", "part", "people", "per", "place", "play", "please", "point",
    "possible", "problem", "program", "put", "question", "quite", "read", "real",
    "really", "reminder", "right", "room", "run", "said", "same", "say", "screen",
    "scroll", "search", "second", "see", "seem", "seemed", "set", "several", "she",
    "should", "show", "shut", "side", "small", "so", "some", "someone", "something",
    "song", "sound", "spotify", "start", "state", "still", "stop", "system", "take",
    "talk", "tell", "than", "thank", "thanks", "that", "the", "their", "them",
    "then", "there", "these", "they", "thing", "things", "think", "this", "those",
    "though", "thought", "three", "through", "time", "timer", "to", "today",
    "together", "tomorrow", "too", "took", "top", "turn", "two", "type", "under",
    "until", "up", "upon", "us", "use", "used", "using", "very", "video", "view",
    "voice", "volume", "wait", "want", "wanted", "was", "watch", "water", "way",
    "we", "weather", "well", "went", "were", "what", "whats", "when", "where",
    "which", "while", "white", "who", "whole", "why", "will", "window", "windows",
    "with", "without", "word", "work", "world", "would", "write", "year", "yes",
    "yesterday", "yet", "you", "your", "youtube",
})

# Common Telugu markers (both in Telugu script and transliterated roman characters)
COMMON_TELUGU_SCRIPT_MARKERS = frozenset({
    "చేయి", "చేయ్", "చెయ్యి", "చేయండి", "చెప్పు", "చెప్పండి", "ఉంది", "ఉన్నాయి",
    "ఉన్నారు", "ఎలా", "ఏంటి", "ఎక్కడ", "ఎప్పుడు", "ఎందుకు", "ఎవరు", "కావాలి",
    "వద్దు", "చూడు", "చూడండి", "వినండి", "రాయి", "రాయండి", "తెరువు", "తెరవండి",
    "మూయి", "మూయండి", "ఆపు", "ఆపండి", "పెట్టు", "పెట్టండి", "తీయి", "తీయండి",
    "నమస్కారం", "ధన్యవాదాలు", "సహాయం", "బాగుంది", "ఈరోజు", "రేపు", "నిన్న",
    "ఇప్పుడు", "నాకు", "నువ్వు", "మీరు", "మనం", "అతను", "ఆమె", "ఇది", "అది",
    "కదా", "అవును", "కాదు", "వెళ్ళు", "రండి", "పో", "వస్తా", "చెయ్యలేను",
})

COMMON_TELUGU_ROMAN_MARKERS = frozenset({
    "cheyi", "chey", "cheyyi", "cheyandi", "cheppu", "cheppandi", "undi", "unnayi",
    "unnaru", "ela", "enti", "ekkada", "eppudu", "enduku", "evaru", "kavali",
    "vaddu", "chudu", "chudandi", "vinandi", "rayi", "rayandi", "teruvu", "teravandi",
    "muyu", "muyandi", "aapu", "aapandi", "pettu", "pettandi", "tii", "namaskaram",
    "dhanyavadalu", "sahayam", "bagundi", "eroju", "repu", "ninna", "ippudu",
    "naku", "nuvvu", "meeru", "manam", "atanu", "aame", "idi", "adi", "kada",
    "avunu", "kadu", "vellu", "randi", "vasta",
})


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


def classify_transcript_language(text: str) -> tuple[str, float]:
    """Classify text into ('en', 'te', 'mixed', or other) with confidence score.

    Accurately identifies English, Telugu, and mixed Telugu+English code-switching.
    """
    sample = (text or "").strip()
    if not sample:
        return "en", 0.0

    te_count = len(_TELUGU.findall(sample))
    latin_count = len(_LATIN.findall(sample))
    hi_count = len(_DEVANAGARI.findall(sample))

    # Hindi script check
    if hi_count > 0 and te_count == 0 and hi_count >= latin_count:
        return "hi", 0.90

    # Words analysis
    words = [w.strip(".,!?;:\"'()[]{}").lower() for w in sample.split() if w.strip(".,!?;:\"'()[]{}")]
    if not words:
        if te_count > 0:
            return "te", 0.85
        return "en", 0.85

    en_word_matches = sum(1 for w in words if w in COMMON_ENGLISH_WORDS)
    te_roman_matches = sum(1 for w in words if w in COMMON_TELUGU_ROMAN_MARKERS)

    # 1. Mixed Telugu + English Code-Switching Detection
    # Case A: Telugu script characters present alongside English/Latin words
    if te_count > 0 and latin_count > 0:
        return "mixed", 0.90

    # Case B: Transliterated Roman Telugu words present alongside English words
    if te_roman_matches > 0 and en_word_matches > 0:
        return "mixed", 0.88

    # 2. Pure Telugu Detection
    if te_count > 0 and latin_count == 0:
        conf = min(0.98, 0.70 + 0.05 * len(words))
        return "te", conf

    # Case where Telugu words are written in Latin alphabet but contains no English intent
    if te_roman_matches > 0 and en_word_matches == 0:
        return "te", 0.85

    # 3. Pure English Detection
    if latin_count > 0 and te_count == 0:
        # Ratio of recognized English vocabulary
        ratio = en_word_matches / len(words)
        if ratio >= 0.35 or en_word_matches >= 2:
            conf = min(0.98, 0.70 + 0.25 * ratio)
            return "en", conf
        # Default Latin text without Telugu markers
        return "en", 0.75

    return "en", 0.50


def edge_voice_for_text(
    text: str,
    fallback_voice: str | None = None,
    language: str | None = None,
) -> str:
    """Pick an edge-tts female voice matching the reply script and detected utterance language."""
    # If explicit language is provided, check if it maps cleanly
    if language:
        norm_lang = language.strip().lower()
        if norm_lang in ("te", "te-in"):
            return EDGE_VOICE_BY_LANG["te"]
        if norm_lang in ("mixed", "te-en"):
            # ShrutiNeural handles mixed Telugu + English loanwords naturally
            return EDGE_VOICE_BY_LANG["te"]
        if norm_lang in ("en", "en-in"):
            # Only use English voice if reply doesn't have native Telugu script
            if len(_TELUGU.findall(text or "")) == 0:
                return EDGE_VOICE_BY_LANG["en"]
            return EDGE_VOICE_BY_LANG["te"]
        if norm_lang in EDGE_VOICE_BY_LANG:
            return EDGE_VOICE_BY_LANG[norm_lang]

    lang = detect_lang_from_text(text)
    if lang in EDGE_VOICE_BY_LANG:
        return EDGE_VOICE_BY_LANG[lang]
    if fallback_voice and fallback_voice.strip():
        return fallback_voice.strip()
    return EDGE_VOICE_BY_LANG.get("en", "en-IN-NeerjaNeural")


detect_language_code = detect_lang_from_text

# Common phonetic speech mishearings in Indian English / Telugu code-switching
PHONETIC_PHRASE_REPLACEMENTS = [
    (re.compile(r"(ట్రీస్|ట్రీ)\s*(లైట్స్|స్లైడ్స్|స్లైట్స్)", re.IGNORECASE), "3 slides"),
    (re.compile(r"త్రీ\s*(స్లైడ్స్|స్లైట్స్|లైట్స్)", re.IGNORECASE), "3 slides"),
    (re.compile(r"మూడు\s*(స్లైడ్స్|స్లైట్స్|లైట్స్)", re.IGNORECASE), "3 slides"),
    (re.compile(r"(టూ|రెండు)\s*(స్లైడ్స్|స్లైట్స్|లైట్స్)", re.IGNORECASE), "2 slides"),
    (re.compile(r"(ఫోర్|నాలుగు)\s*(స్లైడ్స్|స్లైట్స్|లైట్స్)", re.IGNORECASE), "4 slides"),
    (re.compile(r"(ఫైవ్|ఐదు)\s*(స్లైడ్స్|స్లైట్స్|లైట్స్)", re.IGNORECASE), "5 slides"),
    (re.compile(r"(వన్|ఒక)\s*(స్లైడ్|స్లైట్|లైట్)", re.IGNORECASE), "1 slide"),
]


def normalize_spoken_transcript(text: str) -> str:
    """Normalizes common phonetic mishearings from multilingual speech-to-text."""
    if not text:
        return ""
    res = text
    for pattern, replacement in PHONETIC_PHRASE_REPLACEMENTS:
        res = pattern.sub(replacement, res)
    return res
