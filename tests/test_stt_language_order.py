from frontend.services.language import AUTO_STT_LANGUAGES


def test_auto_stt_prefers_english_before_indic_languages() -> None:
    assert AUTO_STT_LANGUAGES[0] == "en-IN"
