"""AIProviderManager: capability-based model router and fallback orchestrator."""

from __future__ import annotations

import inspect
import time
from typing import Any, Callable, Iterator
from pydantic import BaseModel

from backend.ai.base import AIProvider
from backend.ai.routing import TaskClassification, TaskRouter, build_default_profiles
from backend.ai.types import (
    AIMode,
    AIProviderError,
    ModelCapability,
    ModelProfileConfig,
    ModelProfileName,
    ProviderCapabilityError,
    ProviderMetadata,
    ProviderType,
    ProviderUnavailableError,
    RoutingDecision,
)
from backend.core.logging import get_logger

logger = get_logger(__name__)


def _accepts_routing_kwargs(fn: Any) -> bool:
    """Return True if a provider method explicitly accepts ``model_override``."""
    try:
        sig = inspect.signature(fn)
        return "model_override" in sig.parameters
    except Exception:
        return False


def _sanitize_error_text(err: Exception | str) -> str:
    raw = str(err)
    try:
        from backend.security.sanitizer import SecretSanitizer
        return SecretSanitizer.sanitize_text(raw)
    except Exception:
        return raw


def _provider_is_available(provider: AIProvider | None) -> bool:
    if provider is None:
        return False
    try:
        return bool(provider.is_available())
    except Exception:
        return False


def _provider_supports_capability(
    provider: AIProvider,
    capability: ModelCapability,
    *,
    model_name: str | None = None,
) -> bool:
    """Safely check capability across real providers, custom subclasses, and mocks."""
    supports_cap_fn = getattr(provider, "supports_capability", None)
    if callable(supports_cap_fn):
        try:
            res = supports_cap_fn(capability, model_name=model_name)
            if isinstance(res, bool):
                return res
        except TypeError:
            try:
                res = supports_cap_fn(capability)
                if isinstance(res, bool):
                    return res
            except Exception:
                pass
        except Exception:
            pass

    if capability == ModelCapability.VISION:
        val = getattr(provider, "supports_vision", None)
        if isinstance(val, bool):
            return val
        return callable(getattr(provider, "analyze_image", None))

    if capability == ModelCapability.AUDIO:
        val = getattr(provider, "supports_audio_transcription", None)
        return val is True

    if capability == ModelCapability.TOOLS:
        val = getattr(provider, "supports_tools", None)
        return False if val is False else True

    if capability == ModelCapability.STREAMING:
        val = getattr(provider, "supports_streaming", None)
        if isinstance(val, bool):
            return val
        return callable(getattr(provider, "generate_reply_stream", None))

    if capability == ModelCapability.STRUCTURED:
        val = getattr(provider, "supports_structured", None)
        if isinstance(val, bool):
            return val
        return callable(getattr(provider, "generate_structured", None))

    return True


def _is_model_compatible_with_provider(provider: AIProvider, model_name: str) -> bool:
    """Prevent sending vendor-specific model IDs to an incompatible provider."""
    clean = (model_name or "").strip().lower()
    if not clean:
        return True
    p_name = (getattr(provider, "provider_name", "") or "").strip().lower()
    p_type = getattr(provider, "provider_type", None)

    if clean.startswith("gemini"):
        return p_name in ("gemini", "test_gemini", "cloud_gemini") or p_type == ProviderType.CLOUD
    if p_type == ProviderType.LOCAL or p_name in ("ollama", "test_ollama", "local_ollama"):
        # Never send Gemini IDs to Ollama
        return not clean.startswith("gemini")
    return True


class AIProviderManager(AIProvider):
    """Hybrid Local + Cloud provider manager with capability-based model profiles.

    Implements AIProvider so any existing component expecting an AIProvider can use it
    without changes, while exposing profile-based routing and observability.
    """

    supports_model_routing: bool = True

    def __init__(
        self,
        local_provider: AIProvider | None = None,
        cloud_provider: AIProvider | None = None,
        mode: AIMode | str = AIMode.AUTO,
        profiles: dict[ModelProfileName, ModelProfileConfig] | None = None,
    ) -> None:
        self._local = local_provider
        self._cloud = cloud_provider
        self._mode = AIMode(mode) if isinstance(mode, str) else mode
        self._profiles: dict[ModelProfileName, ModelProfileConfig] = (
            dict(profiles) if profiles is not None else build_default_profiles()
        )
        self._last_metadata: ProviderMetadata | None = None
        self._last_routing_decision: RoutingDecision | None = None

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
    def profiles(self) -> dict[ModelProfileName, ModelProfileConfig]:
        return dict(self._profiles)

    def get_profile(self, name: ModelProfileName | str) -> ModelProfileConfig:
        prof_name = name if isinstance(name, ModelProfileName) else ModelProfileName(str(name).strip().lower())
        return self._profiles[prof_name]

    def set_profile(self, config: ModelProfileConfig) -> None:
        self._profiles[config.name] = config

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

    @property
    def last_routing_decision(self) -> RoutingDecision | None:
        """Return structured routing telemetry from the most recent request."""
        return self._last_routing_decision

    def get_metadata(
        self,
        latency: float | None = None,
        fallback_used: bool | None = None,
        success: bool | None = None,
        error: str | None = None,
    ) -> ProviderMetadata:
        """Return telemetry metadata from the most recent routed call (or defaults)."""
        if self._last_metadata is not None:
            updates: dict[str, Any] = {}
            if latency is not None:
                updates["latency"] = latency
            if fallback_used is not None:
                updates["fallback_used"] = fallback_used
            if success is not None:
                updates["success"] = success
            if error is not None:
                updates["error"] = error
            return self._last_metadata.model_copy(update=updates) if updates else self._last_metadata
        return super().get_metadata(
            latency=0.0 if latency is None else latency,
            fallback_used=False if fallback_used is None else fallback_used,
            success=True if success is None else success,
            error=error,
        )

    @property
    def supports_vision(self) -> bool:
        return any(
            _provider_is_available(p) and _provider_supports_capability(p, ModelCapability.VISION)
            for p in (self._cloud, self._local)
        )

    @property
    def supports_audio_transcription(self) -> bool:
        return any(
            _provider_is_available(p) and _provider_supports_capability(p, ModelCapability.AUDIO)
            for p in (self._cloud, self._local)
        )

    def is_available(self) -> bool:
        """True if at least one usable provider is available for the current mode."""
        try:
            from backend.security.manager import get_security_manager
            if get_security_manager().is_blackout:
                return _provider_is_available(self._local)
        except Exception:
            pass

        if self._mode == AIMode.LOCAL_ONLY:
            return _provider_is_available(self._local)
        if self._mode == AIMode.CLOUD_ONLY:
            return _provider_is_available(self._cloud)
        return _provider_is_available(self._local) or _provider_is_available(self._cloud)

    def _is_blackout(self) -> bool:
        try:
            from backend.security.manager import get_security_manager
            return bool(get_security_manager().is_blackout)
        except Exception:
            return False

    def _resolve_model_override(
        self,
        provider: AIProvider,
        profile_cfg: ModelProfileConfig,
        *,
        is_fallback: bool,
    ) -> str | None:
        p_type = getattr(provider, "provider_type", ProviderType.CLOUD)
        candidate_model = profile_cfg.fallback_model if is_fallback else profile_cfg.preferred_model

        if not is_fallback:
            if profile_cfg.preferred_provider == "cloud" and p_type != ProviderType.CLOUD:
                candidate_model = ""
            elif profile_cfg.preferred_provider == "local" and p_type != ProviderType.LOCAL:
                candidate_model = ""

        clean = (candidate_model or "").strip()
        if clean and _is_model_compatible_with_provider(provider, clean):
            return clean
        return None

    def _required_capabilities(
        self,
        *,
        operation: str,
        profile_cfg: ModelProfileConfig,
        classification: TaskClassification,
        tools: list[dict[str, Any]] | None,
    ) -> list[ModelCapability]:
        reqs = list(profile_cfg.required_capabilities)
        if operation == "vision" and ModelCapability.VISION not in reqs:
            reqs.append(ModelCapability.VISION)
        elif operation == "audio" and ModelCapability.AUDIO not in reqs:
            reqs.append(ModelCapability.AUDIO)
        elif operation == "stream" and ModelCapability.STREAMING not in reqs:
            reqs.append(ModelCapability.STREAMING)
        elif operation == "structured" and ModelCapability.STRUCTURED not in reqs:
            reqs.append(ModelCapability.STRUCTURED)
        if tools and classification.tools_required and ModelCapability.TOOLS not in reqs:
            reqs.append(ModelCapability.TOOLS)
        return reqs

    def _plan_candidates(
        self,
        *,
        operation: str,
        text: str = "",
        tools: list[dict[str, Any]] | None = None,
        tools_required: bool | None = None,
        profile: ModelProfileName | str | None = None,
        task_category: str | None = None,
    ) -> tuple[
        list[tuple[AIProvider, str | None, bool]],
        TaskClassification,
        ModelProfileConfig,
        list[ModelCapability],
        str,
        bool,
        bool,
    ]:
        """Select ordered, capability-verified (provider, model_override, is_fallback) candidates."""
        classification = TaskRouter.classify(
            text,
            operation=operation,
            tools=tools,
            tools_required=tools_required,
            explicit_profile=profile,
            task_category=task_category,
            has_image=(operation == "vision"),
        )
        profile_cfg = self._profiles.get(
            classification.profile,
            self._profiles[ModelProfileName.GENERAL],
        )
        required_caps = self._required_capabilities(
            operation=operation,
            profile_cfg=profile_cfg,
            classification=classification,
            tools=tools,
        )

        is_blackout = self._is_blackout()
        local_avail = _provider_is_available(self._local)
        cloud_avail = False if is_blackout else _provider_is_available(self._cloud)

        # Ordered candidate providers based on BLACKOUT, AIMode, profile preference, and task complexity
        ordered_providers: list[AIProvider] = []
        reason = classification.reason
        skipped_primary_reason: str | None = None

        if is_blackout:
            reason = "BLACKOUT mode active; restricting to local provider only."
            if self._mode != AIMode.CLOUD_ONLY and local_avail and self._local is not None:
                ordered_providers = [self._local]
        elif self._mode == AIMode.LOCAL_ONLY:
            reason = f"AIMode.LOCAL_ONLY ({classification.profile.value})"
            if local_avail and self._local is not None:
                ordered_providers = [self._local]
        elif self._mode == AIMode.CLOUD_ONLY:
            reason = f"AIMode.CLOUD_ONLY ({classification.profile.value})"
            if cloud_avail and self._cloud is not None:
                ordered_providers = [self._cloud]
        elif self._mode == AIMode.LOCAL:
            reason = f"AIMode.LOCAL ({classification.profile.value})"
            if local_avail and self._local is not None:
                ordered_providers.append(self._local)
            elif self._local is not None:
                skipped_primary_reason = f"{getattr(self._local, 'provider_name', 'local')}:unavailable"
            if cloud_avail and self._cloud is not None:
                ordered_providers.append(self._cloud)
        elif self._mode == AIMode.CLOUD:
            reason = f"AIMode.CLOUD ({classification.profile.value})"
            if cloud_avail and self._cloud is not None:
                ordered_providers.append(self._cloud)
            elif self._cloud is not None:
                skipped_primary_reason = f"{getattr(self._cloud, 'provider_name', 'cloud')}:unavailable"
            if local_avail and self._local is not None:
                ordered_providers.append(self._local)
        else:
            # AIMode.AUTO: profile preference + actual tool/task complexity (NOT bare bool(tools))
            prefer_cloud = (
                profile_cfg.preferred_provider == "cloud"
                or operation in ("plan", "vision", "audio", "image")
                or (profile_cfg.preferred_provider == "auto" and classification.tools_required)
            )
            if prefer_cloud:
                if cloud_avail and self._cloud is not None:
                    ordered_providers.append(self._cloud)
                else:
                    if self._cloud is not None:
                        skipped_primary_reason = f"{getattr(self._cloud, 'provider_name', 'cloud')}:unavailable"
                if local_avail and self._local is not None:
                    ordered_providers.append(self._local)
            else:
                if local_avail and self._local is not None:
                    ordered_providers.append(self._local)
                else:
                    if self._local is not None:
                        skipped_primary_reason = f"{getattr(self._local, 'provider_name', 'local')}:unavailable"
                if cloud_avail and self._cloud is not None:
                    ordered_providers.append(self._cloud)

        any_available = bool(ordered_providers)
        compatible: list[tuple[AIProvider, str | None, bool]] = []
        rejected_reasons: list[str] = []

        for idx, prov in enumerate(ordered_providers):
            is_fb = idx > 0 or bool(skipped_primary_reason)
            model_override = self._resolve_model_override(prov, profile_cfg, is_fallback=is_fb)
            effective_model = model_override or getattr(prov, "model_name", "unknown")

            missing_caps = [
                cap.value
                for cap in required_caps
                if not _provider_supports_capability(prov, cap, model_name=effective_model)
            ]
            if missing_caps:
                rejected_reasons.append(
                    f"{getattr(prov, 'provider_name', 'provider')}:{effective_model} lacks {missing_caps}"
                )
                continue

            # Deduplicate provider+model pairs to prevent redundant retries
            if any(p is prov and m == model_override for p, m, _ in compatible):
                continue
            compatible.append((prov, model_override, len(compatible) > 0 or is_fb or bool(rejected_reasons)))

        if skipped_primary_reason and compatible:
            reason = f"{reason}; fallback ({skipped_primary_reason})"
        elif rejected_reasons and compatible:
            reason = f"{reason}; skipped incompatible ({'; '.join(rejected_reasons)})"
        elif rejected_reasons and not compatible:
            reason = f"No compatible provider available ({'; '.join(rejected_reasons)})"

        return compatible, classification, profile_cfg, required_caps, reason, is_blackout, any_available

    def _select_primary_and_fallback(
        self,
        operation: str = "reply",
        tools: list[dict[str, Any]] | None = None,
        is_structured: bool = False,
        message: str = "",
        tools_required: bool | None = None,
        profile: ModelProfileName | str | None = None,
        task_category: str | None = None,
    ) -> tuple[AIProvider | None, AIProvider | None]:
        """Determine primary and optional fallback provider based on mode, profile, and capabilities."""
        _ = is_structured
        compatible, *_ = self._plan_candidates(
            operation=operation,
            text=message,
            tools=tools,
            tools_required=tools_required,
            profile=profile,
            task_category=task_category,
        )
        primary = compatible[0][0] if len(compatible) >= 1 else None
        fallback = compatible[1][0] if len(compatible) >= 2 else None
        return primary, fallback

    def _record_and_log(
        self,
        *,
        classification: TaskClassification,
        provider: AIProvider | None,
        model_used: str,
        selection_reason: str,
        latency: float,
        fallback_used: bool,
        fallback_reason: str | None,
        success: bool,
        error: str | None = None,
        tools_required: bool = False,
        tool_count: int = 0,
    ) -> None:
        if provider is not None:
            p_type = getattr(provider, "provider_type", ProviderType.CLOUD)
            p_type_val = p_type.value if isinstance(p_type, ProviderType) else str(p_type)
            p_name = getattr(provider, "provider_name", "unknown")
            try:
                meta = provider.get_metadata(
                    latency=latency,
                    fallback_used=fallback_used,
                    success=success,
                    error=error,
                )
            except TypeError:
                meta = provider.get_metadata()
            # Preserve actual resolved model if provider uses a generic get_metadata()
            actual_model = meta.model or model_used
            if model_used and model_used != "unknown" and getattr(provider, "model_name", None) != model_used:
                if getattr(provider, "last_used_model", None):
                    actual_model = getattr(provider, "last_used_model")
                elif getattr(meta, "model", None) == getattr(provider, "model_name", None):
                    actual_model = model_used

            self._last_metadata = ProviderMetadata(
                provider_type=meta.provider_type,
                provider_name=meta.provider_name,
                model=actual_model,
                latency=latency,
                fallback_used=bool(meta.fallback_used or fallback_used),
                success=success,
                error=error,
                profile=classification.profile.value,
                task_category=classification.task_category,
                selection_reason=selection_reason,
                fallback_reason=meta.fallback_reason or fallback_reason,
            )
            intent_route = getattr(classification, "intent_route", None)
            intent_val = intent_route.primary_intent.value if intent_route is not None else None
            caps_vals = [c.value for c in intent_route.required_capabilities] if intent_route is not None else []
            self._last_routing_decision = RoutingDecision(
                task_category=classification.task_category,
                intent=intent_val,
                required_capabilities=caps_vals,
                profile=classification.profile,
                selected_provider_type=p_type_val,  # type: ignore[arg-type]
                selected_provider_name=p_name,
                selected_model=actual_model,
                selection_reason=selection_reason,
                fallback_used=self._last_metadata.fallback_used,
                fallback_reason=self._last_metadata.fallback_reason,
                tools_required=tools_required,
                tool_count=tool_count,
            )
        else:
            intent_route = getattr(classification, "intent_route", None)
            intent_val = intent_route.primary_intent.value if intent_route is not None else None
            caps_vals = [c.value for c in intent_route.required_capabilities] if intent_route is not None else []
            self._last_routing_decision = RoutingDecision(
                task_category=classification.task_category,
                intent=intent_val,
                required_capabilities=caps_vals,
                profile=classification.profile,
                selected_provider_type="NONE",
                selected_provider_name="none",
                selected_model="none",
                selection_reason=selection_reason,
                fallback_used=fallback_used,
                fallback_reason=fallback_reason,
                tools_required=tools_required,
                tool_count=tool_count,
            )

        logger.info(
            "[AI-ROUTER] intent=%s caps=%s category=%s profile=%s provider=%s model=%s reason=%s fallback_used=%s fallback_reason=%s latency_ms=%.1f success=%s",
            self._last_routing_decision.intent or "none",
            ",".join(self._last_routing_decision.required_capabilities) or "none",
            classification.task_category,
            classification.profile.value,
            self._last_routing_decision.selected_provider_name,
            self._last_routing_decision.selected_model,
            selection_reason,
            self._last_routing_decision.fallback_used,
            self._last_routing_decision.fallback_reason or "none",
            latency * 1000.0,
            success,
        )

    def _invoke_provider_call(
        self,
        fn: Callable[..., Any],
        *args: Any,
        model_override: str | None = None,
        profile_cfg: ModelProfileConfig | None = None,
        **kwargs: Any,
    ) -> Any:
        if _accepts_routing_kwargs(fn):
            try:
                params = inspect.signature(fn).parameters
                accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
            except Exception:
                params = {}
                accepts_var_kw = False
            if model_override and (accepts_var_kw or "model_override" in params):
                kwargs["model_override"] = model_override
            if profile_cfg is not None:
                if profile_cfg.temperature is not None and (accepts_var_kw or "temperature" in params):
                    kwargs["temperature"] = profile_cfg.temperature
                if profile_cfg.max_output_tokens is not None and (accepts_var_kw or "max_output_tokens" in params):
                    kwargs["max_output_tokens"] = profile_cfg.max_output_tokens
                if profile_cfg.timeout_sec is not None and (accepts_var_kw or "timeout_sec" in params):
                    kwargs["timeout_sec"] = profile_cfg.timeout_sec
        return fn(*args, **kwargs)

    def _handle_no_candidates(
        self,
        *,
        operation: str,
        classification: TaskClassification,
        reason: str,
        is_blackout: bool,
        any_available: bool,
        required_caps: list[ModelCapability],
    ) -> None:
        if is_blackout and not self._local:
            from backend.security.types import PrivacyBlackoutError
            self._record_and_log(
                classification=classification,
                provider=None,
                model_used="none",
                selection_reason=reason,
                latency=0.0,
                fallback_used=False,
                fallback_reason=None,
                success=False,
                error="BLACKOUT mode active",
            )
            raise PrivacyBlackoutError("Cloud AI requests are strictly prohibited in BLACKOUT mode.")

        if is_blackout and self._mode == AIMode.CLOUD_ONLY:
            from backend.security.types import PrivacyBlackoutError
            raise PrivacyBlackoutError("Cloud AI requests are strictly prohibited in BLACKOUT mode.")

        if is_blackout and not _provider_is_available(self._local):
            from backend.security.types import PrivacyBlackoutError
            raise PrivacyBlackoutError("Cloud AI requests are strictly prohibited in BLACKOUT mode.")

        if any_available:
            caps_str = ", ".join(c.value for c in required_caps)
            self._record_and_log(
                classification=classification,
                provider=None,
                model_used="none",
                selection_reason=reason,
                latency=0.0,
                fallback_used=False,
                fallback_reason=None,
                success=False,
                error=reason,
            )
            raise ProviderCapabilityError(
                f"No available provider supports required capabilities [{caps_str}] for {operation}: {reason}"
            )

    def _run_with_fallback(
        self,
        *,
        operation: str,
        candidates: list[tuple[AIProvider, str | None, bool]],
        classification: TaskClassification,
        profile_cfg: ModelProfileConfig,
        selection_reason: str,
        invoke_fn: Callable[[AIProvider, str | None], Any],
        tools_required: bool = False,
        tool_count: int = 0,
    ) -> Any:
        last_exc: Exception | None = None
        fallback_reason: str | None = None

        for idx, (provider, model_override, is_fb_candidate) in enumerate(candidates):
            is_fb = idx > 0 or is_fb_candidate
            effective_model = model_override or getattr(provider, "model_name", "unknown")
            t0 = time.perf_counter()
            try:
                result = invoke_fn(provider, model_override)
                latency = time.perf_counter() - t0
                effective_fb_reason = fallback_reason or (selection_reason if is_fb else None)
                self._record_and_log(
                    classification=classification,
                    provider=provider,
                    model_used=effective_model,
                    selection_reason=selection_reason,
                    latency=latency,
                    fallback_used=is_fb,
                    fallback_reason=effective_fb_reason,
                    success=True,
                    tools_required=tools_required,
                    tool_count=tool_count,
                )
                return result
            except Exception as exc:
                latency = time.perf_counter() - t0
                safe_err = _sanitize_error_text(exc)
                detail = safe_err.splitlines()[0][:100] if safe_err else ""
                fallback_reason = (
                    f"{getattr(provider, 'provider_name', 'provider')}:{type(exc).__name__}"
                    + (f" ({detail})" if detail else "")
                )
                last_exc = exc
                logger.warning(
                    "[AI-ROUTER] Provider %s (%s) failed for %s (%.2fs): %s",
                    getattr(provider, "provider_name", "unknown"),
                    effective_model,
                    operation,
                    latency,
                    safe_err,
                )
                if idx == len(candidates) - 1:
                    self._record_and_log(
                        classification=classification,
                        provider=provider,
                        model_used=effective_model,
                        selection_reason=selection_reason,
                        latency=latency,
                        fallback_used=is_fb,
                        fallback_reason=fallback_reason,
                        success=False,
                        error=safe_err,
                        tools_required=tools_required,
                        tool_count=tool_count,
                    )
                    raise

        assert last_exc is not None
        raise last_exc

    def generate_reply(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        memory_brief: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        *,
        profile: ModelProfileName | str | None = None,
        task_category: str | None = None,
        tools_required: bool | None = None,
    ) -> tuple[str | None, list[dict[str, Any]]] | str:
        candidates, classification, profile_cfg, req_caps, reason, is_blackout, any_avail = (
            self._plan_candidates(
                operation="reply",
                text=message,
                tools=tools,
                tools_required=tools_required,
                profile=profile,
                task_category=task_category,
            )
        )

        if not candidates:
            self._handle_no_candidates(
                operation="reply",
                classification=classification,
                reason=reason,
                is_blackout=is_blackout,
                any_available=any_avail,
                required_caps=req_caps,
            )
            # Degraded mode when no provider is configured/available
            self._last_metadata = ProviderMetadata(
                provider_type=ProviderType.LOCAL.value,
                provider_name="degraded",
                model="none",
                latency=0.0,
                fallback_used=False,
                success=False,
                error="No AI provider is available.",
                profile=classification.profile.value,
                task_category=classification.task_category,
                selection_reason=reason,
            )
            logger.warning("No local or cloud AI provider is available. Operating in degraded mode.")
            return "I am currently in offline degraded mode. Please configure or start an AI provider.", []

        effective_tools = tools if (tools and classification.tools_required) else None
        return self._run_with_fallback(
            operation="reply",
            candidates=candidates,
            classification=classification,
            profile_cfg=profile_cfg,
            selection_reason=reason,
            tools_required=classification.tools_required,
            tool_count=len(effective_tools or []),
            invoke_fn=lambda prov, model_ov: self._invoke_provider_call(
                prov.generate_reply,
                message,
                history=history,
                memory_brief=memory_brief,
                tools=effective_tools,
                model_override=model_ov,
                profile_cfg=profile_cfg,
            ),
        )

    def generate_reply_stream(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        memory_brief: str | None = None,
        *,
        profile: ModelProfileName | str | None = None,
        task_category: str | None = None,
    ) -> Iterator[str]:
        candidates, classification, profile_cfg, req_caps, reason, is_blackout, any_avail = (
            self._plan_candidates(
                operation="stream",
                text=message,
                profile=profile,
                task_category=task_category,
            )
        )

        if not candidates:
            self._handle_no_candidates(
                operation="stream",
                classification=classification,
                reason=reason,
                is_blackout=is_blackout,
                any_available=any_avail,
                required_caps=req_caps,
            )
            self._last_metadata = ProviderMetadata(
                provider_type=ProviderType.LOCAL.value,
                provider_name="degraded",
                model="none",
                latency=0.0,
                fallback_used=False,
                success=False,
                error="No AI provider is available.",
                profile=classification.profile.value,
                task_category=classification.task_category,
                selection_reason=reason,
            )
            yield "I am currently in offline degraded mode. Please configure an AI provider."
            return

        fallback_reason: str | None = None
        for idx, (provider, model_override, is_fb_cand) in enumerate(candidates):
            is_fb = idx > 0 or is_fb_cand
            effective_model = model_override or getattr(provider, "model_name", "unknown")
            t0 = time.perf_counter()
            yielded_any = False
            try:
                stream_iter = self._invoke_provider_call(
                    provider.generate_reply_stream,
                    message,
                    history=history,
                    memory_brief=memory_brief,
                    model_override=model_override,
                    profile_cfg=profile_cfg,
                )
                for chunk in stream_iter:
                    yielded_any = True
                    yield chunk
                latency = time.perf_counter() - t0
                self._record_and_log(
                    classification=classification,
                    provider=provider,
                    model_used=effective_model,
                    selection_reason=reason,
                    latency=latency,
                    fallback_used=is_fb,
                    fallback_reason=fallback_reason,
                    success=True,
                )
                return
            except Exception as exc:
                latency = time.perf_counter() - t0
                safe_err = _sanitize_error_text(exc)
                fallback_reason = f"{getattr(provider, 'provider_name', 'provider')}:{type(exc).__name__}"
                logger.warning("Streaming provider %s failed: %s", getattr(provider, "provider_name", "unknown"), safe_err)
                # If chunks were already sent to TTS/SSE, cannot cleanly restart on fallback
                if yielded_any or idx == len(candidates) - 1:
                    self._record_and_log(
                        classification=classification,
                        provider=provider,
                        model_used=effective_model,
                        selection_reason=reason,
                        latency=latency,
                        fallback_used=is_fb,
                        fallback_reason=fallback_reason,
                        success=False,
                        error=safe_err,
                    )
                    raise

        raise ProviderUnavailableError("No streaming provider available.")

    def generate_structured(
        self,
        prompt: str,
        response_schema: type[BaseModel],
        *,
        profile: ModelProfileName | str | None = None,
        task_category: str | None = None,
    ) -> str:
        candidates, classification, profile_cfg, req_caps, reason, is_blackout, any_avail = (
            self._plan_candidates(
                operation="structured",
                text=prompt,
                profile=profile,
                task_category=task_category,
            )
        )

        if not candidates:
            self._handle_no_candidates(
                operation="structured",
                classification=classification,
                reason=reason,
                is_blackout=is_blackout,
                any_available=any_avail,
                required_caps=req_caps,
            )
            self._last_metadata = ProviderMetadata(
                provider_type=ProviderType.LOCAL.value,
                provider_name="degraded",
                model="none",
                latency=0.0,
                fallback_used=False,
                success=False,
                error="No AI provider is available.",
                profile=classification.profile.value,
                task_category=classification.task_category,
                selection_reason=reason,
            )
            raise ProviderUnavailableError("Cannot generate structured response: no AI provider available.")

        return self._run_with_fallback(
            operation="structured",
            candidates=candidates,
            classification=classification,
            profile_cfg=profile_cfg,
            selection_reason=reason,
            invoke_fn=lambda prov, model_ov: self._invoke_provider_call(
                prov.generate_structured,
                prompt,
                response_schema,
                model_override=model_ov,
                profile_cfg=profile_cfg,
            ),
        )

    def analyze_image(
        self,
        image_bytes: bytes,
        prompt: str,
        *,
        mime_type: str = "image/jpeg",
        profile: ModelProfileName | str | None = None,
        task_category: str | None = None,
    ) -> str:
        """Analyze image with a vision-capable provider, enforcing BLACKOUT and capability checks."""
        if self._is_blackout():
            from backend.security.types import PrivacyBlackoutError
            raise PrivacyBlackoutError("Visual analysis and cloud AI are prohibited in BLACKOUT mode.")

        candidates, classification, profile_cfg, req_caps, reason, is_blackout, any_avail = (
            self._plan_candidates(
                operation="vision",
                text=prompt,
                profile=profile or ModelProfileName.VISION,
                task_category=task_category or "vision",
            )
        )

        if not candidates:
            self._handle_no_candidates(
                operation="vision",
                classification=classification,
                reason=reason,
                is_blackout=is_blackout,
                any_available=any_avail,
                required_caps=req_caps,
            )
            raise ProviderUnavailableError("No AI provider is available for image analysis.")

        return self._run_with_fallback(
            operation="vision",
            candidates=candidates,
            classification=classification,
            profile_cfg=profile_cfg,
            selection_reason=reason,
            invoke_fn=lambda prov, model_ov: self._invoke_provider_call(
                prov.analyze_image,
                image_bytes,
                prompt,
                mime_type=mime_type,
                model_override=model_ov,
                profile_cfg=profile_cfg,
            ),
        )

    def generate_image(
        self,
        prompt: str,
        *,
        aspect_ratio: str = "16:9",
        profile: ModelProfileName | str | None = None,
        task_category: str | None = None,
    ) -> tuple[bytes, str]:
        """Generate a raster image via an image-capable AIProvider, enforcing BLACKOUT."""
        if self._is_blackout():
            from backend.security.types import PrivacyBlackoutError
            raise PrivacyBlackoutError("Cloud image generation is prohibited in BLACKOUT mode.")

        candidates, classification, profile_cfg, req_caps, reason, is_blackout, any_avail = (
            self._plan_candidates(
                operation="image",
                text=prompt,
                profile=profile or ModelProfileName.GENERAL,
                task_category=task_category or "image_generation",
            )
        )
        img_candidates = [
            (prov, None, is_fb)
            for prov, _ov, is_fb in candidates
            if bool(getattr(prov, "supports_image_generation", False))
        ]
        if not img_candidates:
            if any_avail:
                raise NotImplementedError("Selected AI provider(s) do not support raster image generation.")
            self._handle_no_candidates(
                operation="image",
                classification=classification,
                reason=reason,
                is_blackout=is_blackout,
                any_available=any_avail,
                required_caps=req_caps,
            )
            raise ProviderUnavailableError("No AI provider is available for image generation.")

        return self._run_with_fallback(
            operation="image",
            candidates=img_candidates,
            classification=classification,
            profile_cfg=profile_cfg,
            selection_reason=reason,
            invoke_fn=lambda prov, _model_ov: self._invoke_provider_call(
                prov.generate_image,
                prompt,
                aspect_ratio=aspect_ratio,
                profile_cfg=profile_cfg,
            ),
        )

    def transcribe_audio(
        self,
        audio_bytes: bytes,
        *,
        mime_type: str = "audio/wav",
        language: str | None = None,
        profile: ModelProfileName | str | None = None,
        task_category: str | None = None,
    ) -> str:
        """Transcribe audio through a capability-checked AIProvider, respecting BLACKOUT & mode."""
        if self._is_blackout():
            from backend.security.types import PrivacyBlackoutError
            raise PrivacyBlackoutError("Audio transcription via cloud AI is prohibited in BLACKOUT mode.")

        candidates, classification, profile_cfg, req_caps, reason, is_blackout, any_avail = (
            self._plan_candidates(
                operation="audio",
                profile=profile,
                task_category=task_category or "audio_transcription",
            )
        )

        if not candidates:
            if any_avail:
                raise NotImplementedError("Selected AI provider(s) do not support audio transcription.")
            self._handle_no_candidates(
                operation="audio",
                classification=classification,
                reason=reason,
                is_blackout=is_blackout,
                any_available=any_avail,
                required_caps=req_caps,
            )
            raise ProviderUnavailableError("No AI provider is configured or available for audio transcription.")

        return self._run_with_fallback(
            operation="audio",
            candidates=candidates,
            classification=classification,
            profile_cfg=profile_cfg,
            selection_reason=reason,
            invoke_fn=lambda prov, _model_ov: prov.transcribe_audio(
                audio_bytes, mime_type=mime_type, language=language
            ),
        )
