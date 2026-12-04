"""Provider-agnostic types, enumerations, error classes, and metadata models."""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal
from pydantic import BaseModel, Field


class ProviderType(str, Enum):
    """Core classification of provider execution environment."""
    LOCAL = "LOCAL"
    CLOUD = "CLOUD"


class AIMode(str, Enum):
    """Routing modes for AIProviderManager."""
    AUTO = "auto"
    LOCAL = "local"
    CLOUD = "cloud"
    LOCAL_ONLY = "local_only"
    CLOUD_ONLY = "cloud_only"


class AIProviderError(Exception):
    """Base exception for all AI provider and model execution errors."""
    pass


class ProviderUnavailableError(AIProviderError):
    """Raised when an AI provider is unreachable or unconfigured."""
    pass


class ProviderQuotaExceededError(AIProviderError):
    """Raised when an AI provider runs out of quota or hits rate limits."""
    pass


class ProviderTimeoutError(AIProviderError):
    """Raised when an AI provider times out."""
    pass


class ProviderMetadata(BaseModel):
    """Structured telemetry metadata for an AI operation."""
    provider_type: Literal["LOCAL", "CLOUD"]
    provider_name: str
    model: str
    latency: float = Field(default=0.0, description="Latency in seconds")
    fallback_used: bool = False
    success: bool = True
    error: str | None = None


class AIResponse(BaseModel):
    """Encapsulated response payload from an AIProvider."""
    text: str | None = None
    function_calls: list[dict[str, Any]] = Field(default_factory=list)
    metadata: ProviderMetadata | None = None
