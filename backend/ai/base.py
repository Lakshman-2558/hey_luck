"""Generic AI Provider base class / interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Iterator
from pydantic import BaseModel

from backend.ai.types import ModelCapability, ProviderMetadata, ProviderType


class AIProvider(ABC):
    """Abstract interface for all AI model providers (Local and Cloud)."""

    @property
    @abstractmethod
    def provider_type(self) -> ProviderType:
        """Indicates whether this provider runs locally or in the cloud."""
        ...

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Name of the provider implementation (e.g., 'gemini', 'ollama', 'openai')."""
        ...

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Model identifier being used (e.g., 'gemini-3.5-flash-lite', 'llama3.2:latest')."""
        ...

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if this provider is configured and available for requests."""
        ...

    @abstractmethod
    def generate_reply(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        memory_brief: str | None = None,
        tools: list[dict[str, Any]] | None = None,
    ) -> tuple[str | None, list[dict[str, Any]]] | str:
        """Generate a response or function call requests."""
        ...

    @abstractmethod
    def generate_reply_stream(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        memory_brief: str | None = None,
    ) -> Iterator[str]:
        """Yield text tokens or sentence chunks as they stream in."""
        ...

    @abstractmethod
    def generate_structured(
        self,
        prompt: str,
        response_schema: type[BaseModel],
    ) -> str:
        """Generate structured JSON conforming to a Pydantic response_schema."""
        ...

    @property
    def supports_tools(self) -> bool:
        """Whether this provider supports tool/function calling declarations."""
        return True

    @property
    def tool_schema_format(self) -> str:
        """Preferred tool schema format ('gemini' or 'openai')."""
        return "gemini"

    @property
    def supports_streaming(self) -> bool:
        """Whether this provider implements streaming generation."""
        return type(self).generate_reply_stream is not AIProvider.generate_reply_stream

    @property
    def supports_structured(self) -> bool:
        """Whether this provider implements structured JSON output."""
        return type(self).generate_structured is not AIProvider.generate_structured

    @property
    def supports_vision(self) -> bool:
        """Whether this provider natively supports multimodal image analysis."""
        return type(self).analyze_image is not AIProvider.analyze_image

    @property
    def supports_audio_transcription(self) -> bool:
        """Whether this provider natively supports audio-to-text transcription."""
        return False

    @property
    def supports_image_generation(self) -> bool:
        """Whether this provider natively supports raster image generation."""
        return type(self).generate_image is not AIProvider.generate_image

    def supports_capability(
        self,
        capability: ModelCapability | str,
        *,
        model_name: str | None = None,
    ) -> bool:
        """Check whether this provider (and optional model override) supports a capability."""
        _ = model_name
        cap = capability.value if isinstance(capability, ModelCapability) else str(capability).strip().lower()
        if cap == ModelCapability.VISION.value:
            return bool(self.supports_vision)
        if cap == ModelCapability.AUDIO.value:
            return bool(self.supports_audio_transcription)
        if cap == ModelCapability.TOOLS.value:
            return bool(self.supports_tools)
        if cap == ModelCapability.STREAMING.value:
            return bool(self.supports_streaming)
        if cap == ModelCapability.STRUCTURED.value:
            return bool(self.supports_structured)
        if cap in (
            ModelCapability.CHAT.value,
            ModelCapability.REASONING.value,
            ModelCapability.CODING.value,
        ):
            return True
        return False

    def transcribe_audio(
        self,
        audio_bytes: bytes,
        *,
        mime_type: str = "audio/wav",
        language: str | None = None,
    ) -> str:
        """Transcribe audio bytes using a multimodal provider (optional capability)."""
        raise NotImplementedError("This provider does not support audio transcription.")

    def analyze_image(
        self,
        image_bytes: bytes,
        prompt: str,
        *,
        mime_type: str = "image/jpeg",
    ) -> str:
        """Analyze an image using a multimodal model (optional capability)."""
        raise NotImplementedError("This provider does not support direct image analysis.")

    def generate_image(
        self,
        prompt: str,
        *,
        aspect_ratio: str = "16:9",
    ) -> tuple[bytes, str]:
        """Generate raster image bytes and MIME type (optional capability)."""
        raise NotImplementedError("This provider does not support raster image generation.")

    def get_metadata(
        self,
        latency: float = 0.0,
        fallback_used: bool = False,
        success: bool = True,
        error: str | None = None,
    ) -> ProviderMetadata:
        """Construct structured metadata for this provider."""
        return ProviderMetadata(
            provider_type=self.provider_type.value,
            provider_name=self.provider_name,
            model=self.model_name,
            latency=latency,
            fallback_used=fallback_used,
            success=success,
            error=error,
        )
