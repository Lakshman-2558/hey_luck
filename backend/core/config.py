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

    # AI Engine Configuration: auto | local | cloud | local_only | cloud_only
    ai_mode: str = "auto"

    # Local AI Provider Configuration
    local_provider: str = "ollama"
    local_model: str = "llama3.2:latest"
    local_base_url: str = "http://127.0.0.1:11434"
    local_timeout_sec: float = 30.0

    # Cloud AI Provider Configuration
    cloud_provider: str = "gemini"
    cloud_model: str = "gemini-3.5-flash-lite"
    cloud_api_key: str = ""
    cloud_base_url: str = ""
    cloud_timeout_sec: float = 45.0

    # Host & Port Network Configuration (Wi-Fi / LAN)
    hey_luck_host: str = "127.0.0.1"
    hey_luck_port: int = 8000
    mobile_enabled: bool = True
    mobile_api_key: str = ""
    cors_origins: str = ""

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

    # Privacy and Security Configuration (Phase 9)
    privacy_mode: str = "NORMAL"
    allow_voice_recording: bool = False
    device_auth_required_for_high_risk: bool = False
    device_auth_pin_hash: str = ""

    # Camera Configuration
    camera_index: int = 0

    # Indian Railway Train Tracking Configuration
    rapidapi_key: str = ""
    rapidapi_host: str = "indian-railway-irctc.p.rapidapi.com"
    train_rapidapi_enabled: bool = True
    train_rappid_enabled: bool = False
    train_poll_interval_seconds: float = 600.0
    train_stale_threshold_seconds: float = 900.0
    train_expired_threshold_seconds: float = 2700.0
    train_provider_timeout_seconds: float = 4.0

    @property
    def gemini_configured(self) -> bool:
        """True when a non-placeholder API key is present."""
        key = (self.cloud_api_key or self.gemini_api_key or "").strip()
        return bool(key) and key != "your_gemini_api_key_here"

    @property
    def is_cloud_configured(self) -> bool:
        """True when cloud credentials are valid."""
        return self.gemini_configured

    @property
    def is_local_configured(self) -> bool:
        """True when local provider endpoint and model are specified."""
        return bool(self.local_base_url and self.local_model)


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance (one load per process)."""
    return Settings()
