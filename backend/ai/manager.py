"""AIProviderManager: intelligent router and fallback orchestrator for Local and Cloud AI models."""

from __future__ import annotations

import time
from typing import Any, Iterator
from pydantic import BaseModel

from backend.ai.base import AIProvider
from backend.ai.types import (
    AIMode,
    AIProviderError,
    ProviderMetadata,
    ProviderType,
    ProviderUnavailableError,
)
from backend.core.logging import get_logger

logger = get_logger(__name__)


class AIProviderManager(AIProvider):
    """Hybrid Local + Cloud provider manager.

    Implements AIProvider so any component expecting an AIProvider can use the manager directly.
    """

    def __init__(
        self,
        local_provider: AIProvider | None = None,
        cloud_provider: AIProvider | None = None,
        mode: AIMode | str = AIMode.AUTO,
    ) -> None:
        self._local = local_provider
        self._cloud = cloud_provider
        self._mode = AIMode(mode) if isinstance(mode, str) else mode
        self._last_metadata: ProviderMetadata | None = None

    @property
    def local_provider(self) -> AIProvider | None:
        return self._local

    @property
    def cloud_provider(self) -> AIProvider | None:
        return self._cloud

    @property
    def mode(self) -> AIMode:
        return self._mode

    @mode.setter
    def mode(self, new_mode: AIMode | str) -> None:
        self._mode = AIMode(new_mode) if isinstance(new_mode, str) else new_mode

    @property
    def provider_type(self) -> ProviderType:
        if self._last_metadata and self._last_metadata.provider_type == ProviderType.LOCAL.value:
            return ProviderType.LOCAL
        return ProviderType.CLOUD

    @property
    def provider_name(self) -> str:
        return self._last_metadata.provider_name if self._last_metadata else "hybrid_manager"

    @property
    def model_name(self) -> str:
        return self._last_metadata.model if self._last_metadata else "hybrid_model"

    @property
    def last_metadata(self) -> ProviderMetadata | None:
        """Return structured telemetry metadata from the most recent generation."""
        return self._last_metadata

    def is_available(self) -> bool:
        """True if at least one usable provider is available for the current mode."""
        try:
            from backend.security.manager import get_security_manager
            if get_security_manager().is_blackout:
                return bool(self._local and self._local.is_available())
        except Exception:
            pass

        if self._mode == AIMode.LOCAL_ONLY:
            return bool(self._local and self._local.is_available())
        if self._mode == AIMode.CLOUD_ONLY:
            return bool(self._cloud and self._cloud.is_available())
        return bool(
            (self._local and self._local.is_available())
            or (self._cloud and self._cloud.is_available())
        )

    def _select_primary_and_fallback(
        self,
        operation: str = "reply",
        tools: list[dict[str, Any]] | None = None,
        is_structured: bool = False,
    ) -> tuple[AIProvider | None, AIProvider | None]:
        """Determine primary and optional fallback provider based on mode, task complexity, and health."""
        try:
            from backend.security.manager import get_security_manager
            is_blackout = get_security_manager().is_blackout
        except Exception:
            is_blackout = False

        local_avail = bool(self._local and self._local.is_available())
        cloud_avail = False if is_blackout else bool(self._cloud and self._cloud.is_available())

        if is_blackout:
            logger.info("[AI] BLACKOUT mode active: cloud AI is blocked.")
            if self._mode == AIMode.CLOUD_ONLY:
                return None, None
            return (self._local if local_avail else None), None

        if self._mode == AIMode.LOCAL_ONLY:
            return (self._local if local_avail else None), None

        if self._mode == AIMode.CLOUD_ONLY:
            return (self._cloud if cloud_avail else None), None

        if self._mode == AIMode.LOCAL:
            primary = self._local if local_avail else None
            fallback = self._cloud if cloud_avail else None
            return primary, fallback

        if self._mode == AIMode.CLOUD:
            primary = self._cloud if cloud_avail else None
            fallback = self._local if local_avail else None
            return primary, fallback

        # AUTO mode:
        # Complex tool calls, multi-step planning, multimodal vision or audio transcription prefer CLOUD if available
        is_complex = bool(tools) or operation in ("plan", "vision", "audio")
        if is_complex:
            if cloud_avail:
                return self._cloud, (self._local if local_avail else None)
            return (self._local if local_avail else None), None

        # Simple classification, memory extraction, or direct conversational chat:
        # Prefer LOCAL if available for fast local inference; fallback to CLOUD
        if local_avail:
            return self._local, (self._cloud if cloud_avail else None)
        if cloud_avail:
            return self._cloud, None

        return None, None

    def generate_reply(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        memory_brief: str | None = None,
        tools: list[dict[str, Any]] | None = None,
    ) -> tuple[str | None, list[dict[str, Any]]] | str:
        primary, fallback = self._select_primary_and_fallback(
            operation="reply", tools=tools, is_structured=False
        )

        if not primary and not fallback:
            try:
                from backend.security.manager import get_security_manager
                from backend.security.types import PrivacyBlackoutError
                if get_security_manager().is_blackout:
                    raise PrivacyBlackoutError("Cloud AI requests are strictly prohibited in BLACKOUT mode.")
            except ImportError:
                pass

            # Degraded mode
            self._last_metadata = ProviderMetadata(
                provider_type=ProviderType.LOCAL.value,
                provider_name="degraded",
                model="none",
                latency=0.0,
                fallback_used=False,
                success=False,
                error="No AI provider is available.",
            )
            logger.warning("No local or cloud AI provider is available. Operating in degraded mode.")
            return "I am currently in offline degraded mode. Please configure or start an AI provider.", []

        # Attempt primary provider
        t0 = time.perf_counter()
        if primary:
            try:
                res = primary.generate_reply(message, history=history, memory_brief=memory_brief, tools=tools)
                latency = time.perf_counter() - t0
                self._last_metadata = primary.get_metadata(latency=latency, fallback_used=False, success=True)
                return res
            except Exception as exc:
                latency = time.perf_counter() - t0
                logger.warning("Primary provider %s failed (%.2fs): %s", primary.provider_name, latency, exc)
                if not fallback:
                    self._last_metadata = primary.get_metadata(
                        latency=latency, fallback_used=False, success=False, error=str(exc)
                    )
                    raise

        # Attempt fallback provider if allowed
        if fallback:
            logger.info("Engaging fallback provider: %s", fallback.provider_name)
            t0 = time.perf_counter()
            try:
                res = fallback.generate_reply(message, history=history, memory_brief=memory_brief, tools=tools)
                latency = time.perf_counter() - t0
                self._last_metadata = fallback.get_metadata(latency=latency, fallback_used=True, success=True)
                return res
            except Exception as exc:
                latency = time.perf_counter() - t0
                logger.exception("Fallback provider %s failed (%.2fs): %s", fallback.provider_name, latency, exc)
                self._last_metadata = fallback.get_metadata(
                    latency=latency, fallback_used=True, success=False, error=str(exc)
                )
                raise

        raise ProviderUnavailableError("All configured AI providers failed.")

    def generate_reply_stream(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        memory_brief: str | None = None,
    ) -> Iterator[str]:
        primary, fallback = self._select_primary_and_fallback(operation="stream")

        if not primary and not fallback:
            try:
                from backend.security.manager import get_security_manager
                from backend.security.types import PrivacyBlackoutError
                if get_security_manager().is_blackout:
                    raise PrivacyBlackoutError("Cloud AI requests are strictly prohibited in BLACKOUT mode.")
            except ImportError:
                pass

            self._last_metadata = ProviderMetadata(
                provider_type=ProviderType.LOCAL.value,
                provider_name="degraded",
                model="none",
                latency=0.0,
                fallback_used=False,
                success=False,
                error="No AI provider is available.",
            )
            yield "I am currently in offline degraded mode. Please configure an AI provider."
            return

        t0 = time.perf_counter()
        if primary:
            try:
                yielded_any = False
                for chunk in primary.generate_reply_stream(message, history=history, memory_brief=memory_brief):
                    yielded_any = True
                    yield chunk
                latency = time.perf_counter() - t0
                self._last_metadata = primary.get_metadata(latency=latency, fallback_used=False, success=True)
                return
            except Exception as exc:
                latency = time.perf_counter() - t0
                logger.warning("Primary streaming provider %s failed: %s", primary.provider_name, exc)
                # If we already yielded chunks to TTS, we cannot cleanly restart from beginning on fallback
                if yielded_any or not fallback:
                    self._last_metadata = primary.get_metadata(
                        latency=latency, fallback_used=False, success=False, error=str(exc)
                    )
                    raise

        if fallback:
            logger.info("Engaging fallback streaming provider: %s", fallback.provider_name)
            t0 = time.perf_counter()
            try:
                for chunk in fallback.generate_reply_stream(message, history=history, memory_brief=memory_brief):
                    yield chunk
                latency = time.perf_counter() - t0
                self._last_metadata = fallback.get_metadata(latency=latency, fallback_used=True, success=True)
                return
            except Exception as exc:
                latency = time.perf_counter() - t0
                self._last_metadata = fallback.get_metadata(
                    latency=latency, fallback_used=True, success=False, error=str(exc)
                )
                raise

        raise ProviderUnavailableError("No streaming provider available.")

    def generate_structured(
        self,
        prompt: str,
        response_schema: type[BaseModel],
    ) -> str:
        primary, fallback = self._select_primary_and_fallback(operation="structured", is_structured=True)

        if not primary and not fallback:
            try:
                from backend.security.manager import get_security_manager
                from backend.security.types import PrivacyBlackoutError
                if get_security_manager().is_blackout:
                    raise PrivacyBlackoutError("Cloud AI requests are strictly prohibited in BLACKOUT mode.")
            except ImportError:
                pass

            self._last_metadata = ProviderMetadata(
                provider_type=ProviderType.LOCAL.value,
                provider_name="degraded",
                model="none",
                latency=0.0,
                fallback_used=False,
                success=False,
                error="No AI provider is available.",
            )
            raise ProviderUnavailableError("Cannot generate structured response: no AI provider available.")

        t0 = time.perf_counter()
        if primary:
            try:
                res = primary.generate_structured(prompt, response_schema)
                latency = time.perf_counter() - t0
                self._last_metadata = primary.get_metadata(latency=latency, fallback_used=False, success=True)
                return res
            except Exception as exc:
                latency = time.perf_counter() - t0
                logger.warning("Primary structured provider %s failed: %s", primary.provider_name, exc)
                if not fallback:
                    self._last_metadata = primary.get_metadata(
                        latency=latency, fallback_used=False, success=False, error=str(exc)
                    )
                    raise

        if fallback:
            logger.info("Engaging fallback structured provider: %s", fallback.provider_name)
            t0 = time.perf_counter()
            try:
                res = fallback.generate_structured(prompt, response_schema)
                latency = time.perf_counter() - t0
                self._last_metadata = fallback.get_metadata(latency=latency, fallback_used=True, success=True)
                return res
            except Exception as exc:
                latency = time.perf_counter() - t0
                self._last_metadata = fallback.get_metadata(
                    latency=latency, fallback_used=True, success=False, error=str(exc)
                )
                raise

        raise ProviderUnavailableError("All structured providers failed.")

    def analyze_image(
        self,
        image_bytes: bytes,
        prompt: str,
        *,
        mime_type: str = "image/jpeg",
    ) -> str:
        """Analyze image with multimodal provider, enforcing BLACKOUT and automatic fallback."""
        try:
            from backend.security.manager import get_security_manager
            from backend.security.types import PrivacyBlackoutError
            if get_security_manager().is_blackout:
                raise PrivacyBlackoutError("Visual analysis and cloud AI are prohibited in BLACKOUT mode.")
        except ImportError:
            pass

        primary, fallback = self._select_primary_and_fallback(operation="vision")
        if not primary and not fallback:
            raise ProviderUnavailableError("No AI provider is available for image analysis.")

        t0 = time.perf_counter()
        if primary:
            try:
                res = primary.analyze_image(image_bytes, prompt, mime_type=mime_type)
                latency = time.perf_counter() - t0
                self._last_metadata = primary.get_metadata(latency=latency, fallback_used=False, success=True)
                return res
            except Exception as exc:
                latency = time.perf_counter() - t0
                logger.warning("Primary vision provider %s failed: %s", primary.provider_name, exc)
                if not fallback:
                    self._last_metadata = primary.get_metadata(
                        latency=latency, fallback_used=False, success=False, error=str(exc)
                    )
                    raise

        if fallback:
            logger.info("Engaging fallback vision provider: %s", fallback.provider_name)
            t0 = time.perf_counter()
            try:
                res = fallback.analyze_image(image_bytes, prompt, mime_type=mime_type)
                latency = time.perf_counter() - t0
                self._last_metadata = fallback.get_metadata(latency=latency, fallback_used=True, success=True)
                return res
            except Exception as exc:
                latency = time.perf_counter() - t0
                self._last_metadata = fallback.get_metadata(
                    latency=latency, fallback_used=True, success=False, error=str(exc)
                )
                raise

        raise ProviderUnavailableError("All vision providers failed.")

    def transcribe_audio(
        self,
        audio_bytes: bytes,
        *,
        mime_type: str = "audio/wav",
        language: str | None = None,
    ) -> str:
        """Transcribe audio through a capability-checked AIProvider, respecting BLACKOUT & mode."""
        try:
            from backend.security.manager import get_security_manager
            from backend.security.types import PrivacyBlackoutError
            if get_security_manager().is_blackout:
                raise PrivacyBlackoutError("Audio transcription via cloud AI is prohibited in BLACKOUT mode.")
        except ImportError:
            pass

        primary, fallback = self._select_primary_and_fallback(operation="audio")
        if not primary and not fallback:
            raise ProviderUnavailableError("No AI provider is configured or available for audio transcription.")

        candidates: list[tuple[AIProvider, bool]] = []
        if primary:
            candidates.append((primary, False))
        if fallback and fallback is not primary:
            candidates.append((fallback, True))

        unsupported_only = True
        last_exc: Exception | None = None

        for provider, is_fb in candidates:
            if not getattr(provider, "supports_audio_transcription", False):
                logger.info(
                    "Provider '%s' does not support audio transcription; evaluating fallback.",
                    getattr(provider, "provider_name", "unknown"),
                )
                continue

            unsupported_only = False
            t0 = time.perf_counter()
            try:
                transcript = provider.transcribe_audio(
                    audio_bytes, mime_type=mime_type, language=language
                )
                latency = time.perf_counter() - t0
                self._last_metadata = provider.get_metadata(
                    latency=latency, fallback_used=is_fb, success=True
                )
                return transcript
            except NotImplementedError as exc:
                logger.warning("Provider '%s' raised NotImplementedError on audio transcription.", provider.provider_name)
                last_exc = exc
                unsupported_only = True
            except Exception as exc:
                latency = time.perf_counter() - t0
                self._last_metadata = provider.get_metadata(
                    latency=latency, fallback_used=is_fb, success=False, error=str(exc)
                )
                logger.warning(
                    "Audio transcription failed on provider '%s': %s",
                    provider.provider_name,
                    exc,
                )
                last_exc = exc

        if unsupported_only and last_exc is None:
            raise NotImplementedError("Selected AI provider(s) do not support audio transcription.")
        if last_exc is not None:
            raise last_exc
        raise ProviderUnavailableError("No supported AI provider succeeded for audio transcription.")
