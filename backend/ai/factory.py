"""Factory to build and retrieve configured AIProviderManager instances."""

from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING

from backend.ai.base import AIProvider
from backend.ai.manager import AIProviderManager
from backend.ai.providers.cloud_gemini import CloudGeminiProvider
from backend.ai.providers.generic_http import GenericHTTPProvider
from backend.ai.providers.local_ollama import LocalOllamaProvider
from backend.ai.routing import build_default_profiles
from backend.ai.types import AIMode, ProviderType
from backend.core.config import Settings, get_settings
from backend.core.logging import get_logger

logger = get_logger(__name__)


def create_ai_manager(settings: Settings | None = None) -> AIProviderManager:
    """Instantiate configured Local and Cloud AI providers and wire them into an AIProviderManager."""
    cfg = settings or get_settings()

    # 1. Build Local Provider
    local_provider: AIProvider | None = None
    local_name = (cfg.local_provider or "").lower().strip()
    if local_name == "ollama":
        local_provider = LocalOllamaProvider(
            base_url=cfg.local_base_url,
            model_name=cfg.local_model,
            assistant_name=cfg.assistant_name,
            timeout_sec=cfg.local_timeout_sec,
        )
    elif local_name in ("generic", "openai", "http"):
        local_provider = GenericHTTPProvider(
            base_url=cfg.local_base_url,
            model_name=cfg.local_model,
            provider_type=ProviderType.LOCAL,
            provider_name="local_http",
            assistant_name=cfg.assistant_name,
            timeout_sec=cfg.local_timeout_sec,
        )

    # 2. Build Cloud Provider
    cloud_provider: AIProvider | None = None
    cloud_name = (cfg.cloud_provider or "").lower().strip()
    cloud_key = cfg.cloud_api_key or cfg.gemini_api_key
    cloud_model_name = (
        getattr(cfg, "cloud_model", "") or ""
    ).strip() or (
        (getattr(cfg, "gemini_model", "") or "").strip() if cloud_name == "gemini" else ""
    ) or "gemini-3.5-flash-lite"

    if cloud_name == "gemini":
        cloud_provider = CloudGeminiProvider(
            api_key=cloud_key,
            model_name=cloud_model_name,
            assistant_name=cfg.assistant_name,
            timeout_sec=cfg.cloud_timeout_sec,
        )
    elif cloud_name in ("generic", "openai", "http"):
        cloud_provider = GenericHTTPProvider(
            base_url=getattr(cfg, "cloud_base_url", ""),
            api_key=cloud_key,
            model_name=cloud_model_name,
            provider_type=ProviderType.CLOUD,
            provider_name="cloud_http",
            assistant_name=cfg.assistant_name,
            timeout_sec=cfg.cloud_timeout_sec,
        )

    mode = getattr(cfg, "ai_mode", AIMode.AUTO)
    profiles = build_default_profiles(cfg)
    manager = AIProviderManager(
        local_provider=local_provider,
        cloud_provider=cloud_provider,
        mode=mode,
        profiles=profiles,
    )
    logger.info(
        "AIProviderManager initialized (mode=%s, local=%s, cloud=%s)",
        manager.mode.value,
        local_provider.provider_name if local_provider else "none",
        cloud_provider.provider_name if cloud_provider else "none",
    )
    return manager


@lru_cache
def get_ai_manager() -> AIProviderManager:
    """Return a cached, process-wide AIProviderManager."""
    return create_ai_manager()
