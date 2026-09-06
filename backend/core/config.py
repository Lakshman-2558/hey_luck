"""Application settings loaded from environment variables / .env file.

Companies never hardcode API keys in source. Configuration is injected
at runtime so the same code works on a laptop, CI, and production with
different secrets.
"""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Project root: Hey Luck/  (backend/core/config.py → parents[2])
PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Typed, validated configuration for Hey Luck Phase 1."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"

    api_host: str = "127.0.0.1"
    api_port: int = 8000
    api_base_url: str = "http://127.0.0.1:8000"

    log_level: str = "INFO"
    assistant_name: str = "Hey Luck"

    # Speech — BCP-47 tag, or "auto" for multilingual STT (te/en/hi/ta)
    stt_language: str = "auto"
    # Preferred TTS language hint: auto | en | hi | te | ta | mr
    tts_voice_lang: str = "auto"
    # pyttsx3 (offline) | edge (neural multilingual voices, needs internet) | elevenlabs (premium human voice)
    tts_engine: str = "edge"
    # Fallback edge voice when script detection is unclear
    tts_voice: str = "te-IN-ShrutiNeural"

    # ElevenLabs Premium TTS config
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = "21m00Tcm4TlvDq8ikWAM"
    elevenlabs_model_id: str = "eleven_multilingual_v2"

    @property
    def gemini_configured(self) -> bool:
        """True when a non-placeholder API key is present."""
        key = (self.gemini_api_key or "").strip()
        return bool(key) and key != "your_gemini_api_key_here"


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance (one load per process)."""
    return Settings()
