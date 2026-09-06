"""ElevenLabs Streaming Text-to-Speech service with mid-stream cancellation (Phase 3 - Lesson 2).

Streams audio chunks directly over HTTP chunked transfer encoding, checking for
cancel events between byte chunks to abort network streams immediately on barge-in.
"""

from __future__ import annotations

import threading
from typing import Iterator

import httpx

from backend.core.config import get_settings
from backend.core.logging import get_logger

logger = get_logger(__name__)


class ElevenLabsStreamingTTSError(Exception):
    """Raised when streaming TTS fails."""


class ElevenLabsStreamingTTS:
    """Streams synthesized audio byte chunks from ElevenLabs API with cancellation support."""

    def __init__(self) -> None:
        settings = get_settings()
        self._api_key = (settings.elevenlabs_api_key or "").strip()
        self._voice_id = (settings.elevenlabs_voice_id or "").strip() or "21m00Tcm4TlvDq8ikWAM"
        self._model_id = (settings.elevenlabs_model_id or "").strip() or "eleven_multilingual_v2"

    def stream_text(
        self,
        text: str,
        *,
        chunk_size: int = 1024,
        cancel_event: threading.Event | None = None,
    ) -> Iterator[bytes]:
        """Yield raw audio chunks (bytes) as they arrive from ElevenLabs, aborting if cancel_event is set."""
        cleaned = (text or "").strip()
        if not cleaned:
            return

        if not self._api_key or self._api_key == "your_elevenlabs_api_key_here":
            raise ElevenLabsStreamingTTSError(
                "ELEVENLABS_API_KEY is missing or unconfigured. Falling back to text display."
            )

        url = f"https://api.elevenlabs.io/v1/text-to-speech/{self._voice_id}/stream"
        headers = {
            "Accept": "audio/mpeg",
            "Content-Type": "application/json",
            "xi-api-key": self._api_key,
        }
        payload = {
            "text": cleaned,
            "model_id": self._model_id,
            "voice_settings": {
                "stability": 0.5,
                "similarity_boost": 0.75,
            },
        }

        logger.info(
            "Streaming TTS request to ElevenLabs (voice=%s, chars=%s)",
            self._voice_id,
            len(cleaned),
        )

        try:
            with httpx.Client(timeout=30.0) as client:
                with client.stream("POST", url, json=payload, headers=headers) as response:
                    if response.status_code != 200:
                        err_text = response.read().decode("utf-8", errors="replace")
                        raise ElevenLabsStreamingTTSError(
                            f"ElevenLabs streaming API error (HTTP {response.status_code}): {err_text}"
                        )
                    for chunk in response.iter_bytes(chunk_size=chunk_size):
                        if cancel_event and cancel_event.is_set():
                            logger.info("ElevenLabs TTS stream aborted mid-sentence due to cancellation event.")
                            break
                        if chunk:
                            yield chunk
        except httpx.HTTPError as exc:
            raise ElevenLabsStreamingTTSError(f"ElevenLabs network/stream error: {exc}") from exc
        except Exception as exc:
            if isinstance(exc, ElevenLabsStreamingTTSError):
                raise
            raise ElevenLabsStreamingTTSError(f"Unexpected streaming TTS error: {exc}") from exc
