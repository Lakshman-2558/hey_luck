import unittest
from unittest.mock import MagicMock

from backend.voice.voice_state import VoiceState
from backend.voice.voice_engine import RealTimeVoiceEngine
from frontend.services.language import (
    AUTO_STT_LANGUAGES,
    EDGE_VOICE_BY_LANG,
    classify_transcript_language,
    detect_language_code,
    edge_voice_for_text,
)
from frontend.services.stt_service import STTService


class TestSTTLanguageAndVoices(unittest.TestCase):
    """Verify STT auto-detection, no forced Telugu, English/Telugu/Mixed handling, and per-turn resets."""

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
        mixed_text = "YouTube open చేసి ఒక video ప్లే చేయి"

        self.assertEqual(edge_voice_for_text(telugu_text), "te-IN-ShrutiNeural")
        self.assertEqual(edge_voice_for_text(english_text), "en-IN-NeerjaNeural")
        self.assertEqual(edge_voice_for_text(hindi_text), "hi-IN-SwaraNeural")
        self.assertEqual(edge_voice_for_text(mixed_text, language="mixed"), "te-IN-ShrutiNeural")

    def test_1_english_sentence_recognition(self) -> None:
        """English speech is transcribed as English and detected as 'en', NOT forced to Telugu."""
        stt = STTService()
        mock_audio = MagicMock()

        def fake_recognize(audio_data, language, show_all=False):
            if language == "en-IN":
                return {"alternative": [{"transcript": "open notepad and write hello", "confidence": 0.90}]}
            if language == "te-IN":
                # te-IN acoustic model trying to map English phonemes into Telugu characters
                return {"alternative": [{"transcript": "ఓపెన్ నోట్‌ప్యాడ్ అండ్ రైట్ హలో", "confidence": 0.70}]}
            return {}

        stt._recognizer.recognize_google = MagicMock(side_effect=fake_recognize)

        text, lang = stt._recognize_fast_auto(mock_audio)
        self.assertEqual(text, "open notepad and write hello")
        self.assertEqual(lang, "en")
        self.assertEqual(stt.last_detected_language, "en")
        self.assertGreaterEqual(stt.last_confidence, 0.70)

    def test_2_telugu_sentence_recognition(self) -> None:
        """Telugu speech is transcribed as Telugu and detected as 'te'."""
        stt = STTService()
        mock_audio = MagicMock()

        def fake_recognize(audio_data, language, show_all=False):
            if language == "en-IN":
                # en-IN receiving Telugu audio returns low confidence transliteration
                return {"alternative": [{"transcript": "namaskaram miru ela unnaru", "confidence": 0.45}]}
            if language == "te-IN":
                return {"alternative": [{"transcript": "నమస్కారం మీరు ఎలా ఉన్నారు", "confidence": 0.92}]}
            return {}

        stt._recognizer.recognize_google = MagicMock(side_effect=fake_recognize)

        text, lang = stt._recognize_fast_auto(mock_audio)
        self.assertEqual(text, "నమస్కారం మీరు ఎలా ఉన్నారు")
        self.assertEqual(lang, "te")
        self.assertEqual(stt.last_detected_language, "te")
        self.assertGreaterEqual(stt.last_confidence, 0.70)

    def test_3_mixed_telugu_english_recognition(self) -> None:
        """Mixed Telugu+English sentence preserves mixed speech naturally and detects 'mixed'."""
        stt = STTService()
        mock_audio = MagicMock()

        def fake_recognize(audio_data, language, show_all=False):
            if language == "en-IN":
                return {"alternative": [{"transcript": "YouTube video play chey", "confidence": 0.80}]}
            if language == "te-IN":
                return {"alternative": [{"transcript": "YouTube video ప్లే చేయ్", "confidence": 0.88}]}
            return {}

        stt._recognizer.recognize_google = MagicMock(side_effect=fake_recognize)

        text, lang = stt._recognize_fast_auto(mock_audio)
        self.assertEqual(lang, "mixed")
        self.assertEqual(stt.last_detected_language, "mixed")
        # Mixed speech preserves both English technical terms and Telugu script naturally
        self.assertIn("YouTube", text)
        self.assertIn("చేయ్", text)

    def test_4_english_after_telugu_resets(self) -> None:
        """Utterance 2 (English) immediately after Utterance 1 (Telugu) correctly resets and detects English."""
        stt = STTService()
        mock_audio_1 = MagicMock()
        mock_audio_2 = MagicMock()

        # Turn 1: Telugu speech
        stt._recognizer.recognize_google = MagicMock(side_effect=lambda a, language, show_all=False: (
            {"alternative": [{"transcript": "నమస్కారం", "confidence": 0.90}]}
            if language == "te-IN" else
            {"alternative": [{"transcript": "namaskaram", "confidence": 0.40}]}
        ))
        text_1, lang_1 = stt._recognize_fast_auto(mock_audio_1)
        self.assertEqual(lang_1, "te")
        self.assertEqual(stt.last_detected_language, "te")

        # Turn 2: English speech (must NOT stay stuck in Telugu!)
        stt._recognizer.recognize_google = MagicMock(side_effect=lambda a, language, show_all=False: (
            {"alternative": [{"transcript": "what is the time right now", "confidence": 0.92}]}
            if language == "en-IN" else
            {"alternative": [{"transcript": "వాట్ ఇస్ ది టైం రైట్ నౌ", "confidence": 0.65}]}
        ))
        text_2, lang_2 = stt._recognize_fast_auto(mock_audio_2)
        self.assertEqual(text_2, "what is the time right now")
        self.assertEqual(lang_2, "en")
        self.assertEqual(stt.last_detected_language, "en")

    def test_5_telugu_after_english_resets(self) -> None:
        """Utterance 2 (Telugu) immediately after Utterance 1 (English) correctly resets and detects Telugu."""
        stt = STTService()
        mock_audio_1 = MagicMock()
        mock_audio_2 = MagicMock()

        # Turn 1: English speech
        stt._recognizer.recognize_google = MagicMock(side_effect=lambda a, language, show_all=False: (
            {"alternative": [{"transcript": "search google for weather", "confidence": 0.95}]}
            if language == "en-IN" else
            {"alternative": [{"transcript": "సెర్చ్ గూగుల్ ఫర్ వెదర్", "confidence": 0.70}]}
        ))
        text_1, lang_1 = stt._recognize_fast_auto(mock_audio_1)
        self.assertEqual(lang_1, "en")
        self.assertEqual(stt.last_detected_language, "en")

        # Turn 2: Telugu speech
        stt._recognizer.recognize_google = MagicMock(side_effect=lambda a, language, show_all=False: (
            {"alternative": [{"transcript": "ఈరోజు వాతావరణం ఎలా ఉంది", "confidence": 0.91}]}
            if language == "te-IN" else
            {"alternative": [{"transcript": "eroju vatavaranam ela undi", "confidence": 0.35}]}
        ))
        text_2, lang_2 = stt._recognize_fast_auto(mock_audio_2)
        self.assertEqual(text_2, "ఈరోజు వాతావరణం ఎలా ఉంది")
        self.assertEqual(lang_2, "te")
        self.assertEqual(stt.last_detected_language, "te")

    def test_6_continuous_listening_restored_after_turn(self) -> None:
        """Voice engine transitions back to VoiceState.LISTENING after processing a turn."""
        mock_orchestrator = MagicMock()
        mock_orchestrator.handle = MagicMock(return_value="Opening Notepad.")
        engine = RealTimeVoiceEngine(orchestrator=mock_orchestrator)
        engine.set_listening_mode(True)

        res = engine.process_turn("open notepad", enable_tts=False, language="en")
        self.assertEqual(res["status"], "success")
        self.assertEqual(engine.state, VoiceState.LISTENING)

    def test_7_phonetic_normalization_for_presentation_slides(self) -> None:
        """Phonetically misheard 'trees lights' or 'three slides' maps accurately to numeric slide count."""
        from frontend.services.language import normalize_spoken_transcript

        raw_telugu = "ఓపెన్ పవర్ పాయింట్ ప్రజెంటేషన్ అండ్ క్రియేట్ ట్రీస్ లైట్స్ ఆన్ ఏ ఐ"
        normalized = normalize_spoken_transcript(raw_telugu)
        self.assertIn("3 slides", normalized)

        raw_3_slides = "క్రియేట్ త్రీ స్లైడ్స్ ఆన్ మెషిన్ లెర్నింగ్"
        self.assertIn("3 slides", normalize_spoken_transcript(raw_3_slides))

        raw_2_slides = "క్రియేట్ టూ స్లైడ్స్"
        self.assertIn("2 slides", normalize_spoken_transcript(raw_2_slides))


if __name__ == "__main__":
    unittest.main()

