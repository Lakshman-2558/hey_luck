"""Google Gemini Flash Text-to-Speech client (reusing Gemini API key cleanly)."""

from __future__ import annotations

import io
import re
import wave
from typing import Any

from backend.core.config import get_settings
from backend.core.logging import get_logger
from backend.security import PrivacyBlackoutError, PrivacyMode, get_security_manager

logger = get_logger(__name__)

_RATE_RE = re.compile(r"rate=(\d+)", re.IGNORECASE)


class GeminiTTSError(Exception):
    """Raised when Gemini TTS synthesis fails or is unavailable."""


def _wrap_pcm_as_wav(pcm_bytes: bytes, *, mime_type: str = "") -> bytes:
    """Wrap raw 16-bit mono PCM audio in a standard RIFF/WAV container."""
    match = _RATE_RE.search(mime_type or "")
    sample_rate = int(match.group(1)) if match else 24000
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


class GeminiTTSService:
    """Synthesize speech audio bytes via Gemini TTS models (e.g. gemini-3.8-flash-tts, voice Fola)."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        voice_name: str | None = None,
    ) -> None:
        settings = get_settings()
        raw_key = (
            api_key
            if api_key is not None
            else (settings.gemini_tts_api_key or settings.cloud_api_key or settings.gemini_api_key or "")
        ).strip()
        self._api_key = raw_key
        self._model = (
            model
            if model is not None
            else (settings.gemini_tts_model or "gemini-3.8-flash-tts")
        ).strip()
        self._voice_name = (
            voice_name
            if voice_name is not None
            else (settings.gemini_tts_voice or "Fola")
        ).strip()

    @property
    def model(self) -> str:
        return self._model

    @property
    def voice_name(self) -> str:
        return self._voice_name

    def synthesize_bytes(self, text: str) -> tuple[bytes, str]:
        """Synthesize ``text`` to playable audio bytes and MIME type (``audio/wav``)."""
        cleaned = (text or "").strip()
        if not cleaned:
            raise GeminiTTSError("Cannot synthesize empty text.")

        sec = get_security_manager()
        if sec.privacy_mode == PrivacyMode.BLACKOUT or sec.is_blackout:
            raise PrivacyBlackoutError("Cloud Gemini TTS is blocked in BLACKOUT mode.")

        if not self._api_key or self._api_key == "your_gemini_api_key_here":
            raise GeminiTTSError(
                "GEMINI_API_KEY is missing or unconfigured. Provide GEMINI_API_KEY or GEMINI_TTS_API_KEY."
            )

        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:
            raise GeminiTTSError("google-genai package is not installed.") from exc

        logger.info(
            "TTS Gemini model=%s voice=%s chars=%d",
            self._model,
            self._voice_name,
            len(cleaned),
        )

        try:
            client = genai.Client(api_key=self._api_key)
            config = types.GenerateContentConfig(
                response_modalities=["AUDIO"],
                speech_config=types.SpeechConfig(
                    voice_config=types.VoiceConfig(
                        prebuilt_voice_config=types.PrebuiltVoiceConfig(
                            voice_name=self._voice_name,
                        )
                    )
                ),
            )
            response: Any = client.models.generate_content(
                model=self._model,
                contents=cleaned,
                config=config,
            )
        except Exception as exc:
            raise GeminiTTSError(f"Gemini TTS request failed: {exc}") from exc

        candidates = getattr(response, "candidates", None) or []
        for cand in candidates:
            content = getattr(cand, "content", None)
            parts = getattr(content, "parts", None) or []
            for part in parts:
                inline = getattr(part, "inline_data", None)
                data = getattr(inline, "data", None) if inline is not None else None
                if data:
                    mime = str(getattr(inline, "mime_type", "") or "audio/wav")
                    raw_bytes = bytes(data) if isinstance(data, (bytes, bytearray)) else data
                    if isinstance(raw_bytes, str):
                        import base64
                        raw_bytes = base64.b64decode(raw_bytes)
                    if not raw_bytes[:4] == b"RIFF" and (
                        "pcm" in mime.lower() or "l16" in mime.lower() or "wav" in mime.lower()
                    ):
                        raw_bytes = _wrap_pcm_as_wav(raw_bytes, mime_type=mime)
                        mime = "audio/wav"
                    elif raw_bytes[:4] == b"RIFF":
                        mime = "audio/wav"
                    return raw_bytes, mime

        raise GeminiTTSError("Gemini TTS response contained no audio data.")
