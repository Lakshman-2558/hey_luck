"""Tests for Gemini 3.8 Flash TTS service (voice Fola), fallback behavior, and BLACKOUT enforcement."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from backend.core.config import get_settings
from backend.security import PrivacyBlackoutError, PrivacyMode, get_security_manager, reset_security_manager
from backend.voice.gemini_tts import GeminiTTSError, GeminiTTSService
from frontend.services.tts_service import TTSService


@pytest.fixture(autouse=True)
def _reset():
    reset_security_manager()
    get_settings.cache_clear()
    yield
    reset_security_manager()
    get_settings.cache_clear()


def test_gemini_tts_reuses_llm_key_and_wraps_pcm_into_wav():
    mock_inline = SimpleNamespace(data=b"\x01\x00\x02\x00" * 10, mime_type="audio/L16;rate=24000")
    mock_part = SimpleNamespace(inline_data=mock_inline)
    mock_resp = SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[mock_part]))])

    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = mock_resp

    with patch("google.genai.Client", return_value=mock_client) as client_cls:
        svc = GeminiTTSService(api_key="test-key-not-real", model="gemini-3.8-flash-tts", voice_name="Fola")
        audio_bytes, media_type = svc.synthesize_bytes("Hello from Hey Luck.")

    client_cls.assert_called_once_with(api_key="test-key-not-real")
    call_kwargs = mock_client.models.generate_content.call_args.kwargs
    assert call_kwargs["model"] == "gemini-3.8-flash-tts"
    assert call_kwargs["config"].response_modalities == ["AUDIO"]
    assert call_kwargs["config"].speech_config.voice_config.prebuilt_voice_config.voice_name == "Fola"
    assert media_type == "audio/wav"
    assert audio_bytes[:4] == b"RIFF"
    assert audio_bytes[8:12] == b"WAVE"


def test_gemini_tts_preserves_native_wav_and_blocks_blackout():
    get_security_manager().set_privacy_mode(PrivacyMode.BLACKOUT)
    svc = GeminiTTSService(api_key="test-key-not-real", model="gemini-3.8-flash-tts", voice_name="Fola")
    with pytest.raises(PrivacyBlackoutError):
        svc.synthesize_bytes("Blocked utterance")

    reset_security_manager()
    native_wav = b"RIFF\x24\x00\x00\x00WAVEfmt "
    mock_inline = SimpleNamespace(data=native_wav, mime_type="audio/wav")
    mock_resp = SimpleNamespace(
        candidates=[SimpleNamespace(content=SimpleNamespace(parts=[SimpleNamespace(inline_data=mock_inline)]))]
    )
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = mock_resp
    with patch("google.genai.Client", return_value=mock_client):
        out_bytes, media_type = svc.synthesize_bytes("Hi")
    assert out_bytes == native_wav
    assert media_type == "audio/wav"


def test_desktop_tts_service_uses_gemini_then_falls_back_to_edge():
    mock_settings = MagicMock(
        tts_engine="gemini",
        tts_voice="te-IN-ShrutiNeural",
        elevenlabs_api_key="",
        elevenlabs_voice_id="",
        elevenlabs_model_id="",
    )
    with patch("frontend.services.tts_service.get_settings", return_value=mock_settings):
        tts = TTSService()

    with patch.object(tts, "_speak_gemini", side_effect=GeminiTTSError("transient")) as m_gem, patch.object(
        tts, "_speak_edge"
    ) as m_edge:
        tts.speak("Hello world")
        m_gem.assert_called_once_with("Hello world")
        m_edge.assert_called_once_with("Hello world", language=None)
