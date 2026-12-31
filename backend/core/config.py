"""Application settings loaded from environment variables / .env file.

Companies never hardcode API keys in source. Configuration is injected
at runtime so the same code works on a laptop, CI, and production with
different secrets.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, model_validator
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
    gemini_image_model: str = Field(
        default="gemini-2.5-flash-image",
        validation_alias=AliasChoices("GEMINI_IMAGE_MODEL", "gemini_image_model"),
    )
    pollinations_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("POLLINATIONS_API_KEY", "pollinations_api_key"),
    )
    pollinations_timeout_sec: float = Field(
        default=20.0,
        validation_alias=AliasChoices("POLLINATIONS_TIMEOUT_SEC", "pollinations_timeout_sec"),
    )

    # AI Engine Configuration: auto | local | cloud | local_only | cloud_only
    ai_mode: str = "auto"

    # Local AI Provider Configuration
    local_provider: str = "ollama"
    local_model: str = "llama3.2:latest"
    local_base_url: str = "http://127.0.0.1:11434"
    local_timeout_sec: float = 30.0

    # Cloud AI Provider Configuration
    cloud_provider: str = "gemini"
    cloud_model: str = ""
    cloud_api_key: str = ""
    cloud_base_url: str = ""
    cloud_timeout_sec: float = 45.0

    # Capability-Based Model Profile Configuration (Phase 1)
    fast_chat_provider: str = "auto"
    fast_chat_model: str = ""
    fast_chat_temperature: float = 0.7
    fast_chat_timeout_sec: float = 20.0
    fast_chat_max_tokens: int | None = None

    reasoning_provider: str = "cloud"
    reasoning_model: str = ""
    reasoning_temperature: float = 0.2
    reasoning_timeout_sec: float = 45.0
    reasoning_max_tokens: int | None = None

    coding_provider: str = "cloud"
    coding_model: str = ""
    coding_temperature: float = 0.1
    coding_timeout_sec: float = 45.0
    coding_max_tokens: int | None = None

    vision_provider: str = "cloud"
    vision_model: str = ""
    vision_temperature: float = 0.2
    vision_timeout_sec: float = 45.0
    vision_max_tokens: int | None = None

    general_provider: str = "auto"
    general_model: str = ""
    general_temperature: float = 0.5
    general_timeout_sec: float = 30.0
    general_max_tokens: int | None = None

    # Storage & Workspace Configuration
    data_dir: str = "data"
    ssl_dir: str = "data/ssl"

    # Host & Port Network Configuration (Wi-Fi / LAN / HTTPS)
    hey_luck_host: str = "127.0.0.1"
    hey_luck_port: int = 8000
    hey_luck_ssl: bool = False
    ssl_certfile: str = ""
    ssl_keyfile: str = ""
    mobile_enabled: bool = True
    mobile_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("HEY_LUCK_API_KEY", "MOBILE_API_KEY", "mobile_api_key"),
    )
    cors_origins: str = ""

    api_host: str = "127.0.0.1"
    api_port: int = 8000
    api_base_url: str = "http://127.0.0.1:8000"

    log_level: str = "INFO"
    assistant_name: str = "Hey Luck"

    # Speech — BCP-47 tag, or "auto" for multilingual STT (te/en/hi/ta)
    stt_language: str = "auto"
    # Wake word ("Hey Luck") gating and idle standby timeout
    wake_word_enabled: bool = True
    wake_word_idle_timeout_sec: float = 30.0
    wake_word_model_path: str = Field(
        default="",
        validation_alias=AliasChoices("WAKE_WORD_MODEL_PATH", "wake_word_model_path"),
    )
    wake_word_threshold: float = Field(
        default=0.5,
        validation_alias=AliasChoices("WAKE_WORD_THRESHOLD", "wake_word_threshold"),
    )
    wake_word_cooldown_sec: float = Field(
        default=2.0,
        validation_alias=AliasChoices("WAKE_WORD_COOLDOWN_SEC", "wake_word_cooldown_sec"),
    )
    # Preferred TTS language hint: auto | en | hi | te | ta | mr
    tts_voice_lang: str = "auto"
    # pyttsx3 (offline) | edge (neural multilingual voices, needs internet) | elevenlabs | gemini
    tts_engine: str = "edge"
    # Fallback edge voice when script detection is unclear
    tts_voice: str = "en-US-AvaMultilingualNeural"

    # Google Gemini TTS config (reuses cloud_api_key / gemini_api_key unless gemini_tts_api_key is set)
    gemini_tts_model: str = "gemini-3.8-flash-tts"
    gemini_tts_voice: str = "Fola"
    gemini_tts_api_key: str = ""

    # ElevenLabs Premium TTS config
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = "21m00Tcm4TlvDq8ikWAM"
    elevenlabs_model_id: str = "eleven_multilingual_v2"

    # Privacy and Security Configuration (Phase 9 & Phase 1 Task 1.1)
    privacy_mode: str = "NORMAL"
    allow_voice_recording: bool = False
    device_auth_required_for_high_risk: bool = False
    device_auth_pin_hash: str = ""
    auth_token_ttl_seconds: int = 86400
    auth_pairing_ttl_seconds: int = 300
    auth_local_key_path: str = "data/auth/local_api.key"
    rate_limit_enabled: bool = True
    rate_limit_chat_per_minute: int = 60
    rate_limit_mobile_per_minute: int = 120
    rate_limit_auth_per_minute: int = 15
    rate_limit_ws_messages_per_second: int = 30

    # Device Identity, Pairing & Heartbeat Configuration (Phase 2 Task 2.2)
    device_heartbeat_interval_seconds: int = 30
    device_offline_timeout_seconds: int = 90
    desktop_device_identity_path: str = "data/auth/desktop_device.json"

    # Camera Configuration
    camera_index: int = 0

    # Persistent Browser Agent Configuration (Priority Task 2.2)
    browser_channel: str = Field(
        default="msedge",
        validation_alias=AliasChoices("HEY_LUCK_BROWSER_CHANNEL", "BROWSER_CHANNEL", "browser_channel"),
    )  # msedge | chrome | chromium
    browser_user_data_dir: str = Field(
        default="",
        validation_alias=AliasChoices("HEY_LUCK_BROWSER_USER_DATA_DIR", "BROWSER_USER_DATA_DIR", "browser_user_data_dir"),
    )  # Optional custom user data dir; defaults to data/browser_profile/<owner>
    browser_profile_dir: str = Field(
        default="",
        validation_alias=AliasChoices("HEY_LUCK_BROWSER_PROFILE_DIR", "BROWSER_PROFILE_DIR", "browser_profile_dir"),
    )  # Optional profile subfolder inside user_data_dir (e.g. Default, Profile 1)
    browser_cdp_url: str = Field(
        default="",
        validation_alias=AliasChoices("HEY_LUCK_BROWSER_CDP_URL", "BROWSER_CDP_URL", "browser_cdp_url"),
    )  # Optional CDP endpoint (e.g. http://127.0.0.1:9222) to attach to open browser
    browser_headless: bool = Field(
        default=False,
        validation_alias=AliasChoices("HEY_LUCK_BROWSER_HEADLESS", "BROWSER_HEADLESS", "browser_headless"),
    )

    # Indian Railway Train Tracking Configuration
    rapidapi_key: str = ""
    rapidapi_host: str = "indian-railway-irctc.p.rapidapi.com"
    train_rapidapi_enabled: bool = True
    train_rappid_enabled: bool = False
    train_poll_interval_seconds: float = 600.0
    train_stale_threshold_seconds: float = 900.0
    train_expired_threshold_seconds: float = 2700.0
    train_provider_timeout_seconds: float = 4.0

    # Hybrid MCP (Model Context Protocol) Integration Configuration
    mcp_enabled: bool = True
    mcp_servers_config_path: str = "data/mcp_servers.json"
    mcp_server_enabled: bool = True
    mcp_default_timeout_seconds: float = 15.0

    @model_validator(mode="after")
    def _sync_single_env_defaults(self) -> "Settings":
        """Keep GEMINI_MODEL and CLOUD_MODEL consistent when only one is set in .env."""
        cloud_name = (self.cloud_provider or "gemini").strip().lower()
        clean_cloud = (self.cloud_model or "").strip()
        clean_gemini = (self.gemini_model or "").strip()
        if cloud_name == "gemini":
            if not clean_cloud:
                self.cloud_model = clean_gemini or "gemini-3.5-flash-lite"
            elif "gemini_model" not in self.model_fields_set and clean_cloud:
                self.gemini_model = clean_cloud
        return self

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
