import unittest
from unittest.mock import MagicMock

from frontend.services.language import (
    AUTO_STT_LANGUAGES,
    EDGE_VOICE_BY_LANG,
    detect_language_code,
    edge_voice_for_text,
)
from frontend.services.stt_service import STTService


class TestSTTLanguageAndVoices(unittest.TestCase):
    """Verify STT language ordering, Telugu script preservation, and female voice selection."""

    def test_auto_stt_languages_order(self) -> None:
        self.assertEqual(AUTO_STT_LANGUAGES[0], "en-IN")
        self.assertIn("te-IN", AUTO_STT_LANGUAGES)

    def test_female_voices_per_language(self) -> None:
        """Every language must map to its specific natural female voice."""
        self.assertEqual(EDGE_VOICE_BY_LANG["te-IN"], "te-IN-ShrutiNeural")
        self.assertEqual(EDGE_VOICE_BY_LANG["en-IN"], "en-IN-NeerjaNeural")
        self.assertEqual(EDGE_VOICE_BY_LANG["hi-IN"], "hi-IN-SwaraNeural")
        self.assertEqual(EDGE_VOICE_BY_LANG["ta-IN"], "ta-IN-PallaviNeural")
        self.assertEqual(EDGE_VOICE_BY_LANG["kn-IN"], "kn-IN-SapnaNeural")
        self.assertEqual(EDGE_VOICE_BY_LANG["mr-IN"], "mr-IN-AarohiNeural")

    def test_edge_voice_for_text_detection(self) -> None:
        """Voice selection must match text script and never fallback to male or wrong language."""
        telugu_text = "నమస్కారం, మీరు ఎలా ఉన్నారు?"
        english_text = "Hello, what is the weather today?"
        hindi_text = "नमस्ते, आप कैसे हैं?"

        self.assertEqual(edge_voice_for_text(telugu_text), "te-IN-ShrutiNeural")
        self.assertEqual(edge_voice_for_text(english_text), "en-IN-NeerjaNeural")
        self.assertEqual(edge_voice_for_text(hindi_text), "hi-IN-SwaraNeural")

    def test_telugu_stt_prioritization_over_low_conf_english(self) -> None:
        """When Telugu script is detected, STTService preserves Telugu without English cutoff."""
        stt = STTService()
        mock_audio = MagicMock()

        # Simulate en-IN returning mangled ascii and te-IN returning native Telugu script
        def fake_recognize(audio_data, language, show_all=False):
            if language == "en-IN":
                return {"alternative": [{"transcript": "namaskaram ela", "confidence": 0.50}]}
            if language == "te-IN":
                return {"alternative": [{"transcript": "నమస్కారం ఎలా ఉన్నారు", "confidence": 0.85}]}
            return {}

        stt._recognizer.recognize_google = MagicMock(side_effect=fake_recognize)

        text, lang = stt._recognize_fast_auto(mock_audio)
        self.assertEqual(text, "నమస్కారం ఎలా ఉన్నారు")
        self.assertEqual(lang, "te-IN")


if __name__ == "__main__":
    unittest.main()
