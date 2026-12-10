"""Centralized Security and Privacy Manager for Hey Luck (Phase 9).

The SecurityManager is the single authoritative coordinator for:
- Privacy modes: NORMAL, PRIVATE, BLACKOUT
- Hardware cutoff notifications (microphone, camera, vision, cloud AI, reminders)
- Subsystem listener event dispatch with recursion protection
- Voice privacy enforcement (zero persistence, memory-only, recording gate)
- Multi-factor device authentication and voice authorization boundaries
- Safe audit logging and secret sanitization
"""

from __future__ import annotations

import threading
from typing import Callable

from backend.core.logging import get_logger
from backend.security.audit import AuditLogger
from backend.security.authenticator import DeviceAuthenticator
from backend.security.sanitizer import SecretSanitizer
from backend.security.types import (
    AuthContext,
    PrivacyBlackoutError,
    PrivacyMode,
)
from backend.security.voice_privacy import VoicePrivacyController

logger = get_logger(__name__)


class SecurityManager:
    """Authoritative singleton coordinating privacy policies, device auth, voice privacy, and audit trails."""

    def __init__(
        self,
        privacy_mode: PrivacyMode | str = PrivacyMode.NORMAL,
        authenticator: DeviceAuthenticator | None = None,
        voice_privacy: VoicePrivacyController | None = None,
        audit_logger: AuditLogger | None = None,
    ) -> None:
        self._mode = (
            privacy_mode
            if isinstance(privacy_mode, PrivacyMode)
            else PrivacyMode.from_str(privacy_mode)
        )
        self._authenticator = authenticator or DeviceAuthenticator()
        self._voice_privacy = voice_privacy or VoicePrivacyController()
        self._audit = audit_logger or AuditLogger()
        self._listeners: list[Callable[[PrivacyMode], None]] = []
        self._lock = threading.RLock()
        self._is_dispatching_event = False

    # -------------------------------------------------------------------------
    # Privacy Mode Management
    # -------------------------------------------------------------------------

    @property
    def privacy_mode(self) -> PrivacyMode:
        """The currently active global privacy mode."""
        with self._lock:
            return self._mode

    @property
    def is_blackout(self) -> bool:
        """True if the system is currently under total BLACKOUT privacy override."""
        with self._lock:
            return self._mode == PrivacyMode.BLACKOUT

    @property
    def is_private(self) -> bool:
        """True if elevated PRIVATE mode is active."""
        with self._lock:
            return self._mode == PrivacyMode.PRIVATE

    @property
    def is_normal(self) -> bool:
        """True if standard NORMAL mode is active."""
        with self._lock:
            return self._mode == PrivacyMode.NORMAL

    def set_privacy_mode(self, mode: PrivacyMode | str) -> None:
        """Update global privacy mode, enforce immediate cutoffs, and dispatch notifications to listeners."""
        target_mode = mode if isinstance(mode, PrivacyMode) else PrivacyMode.from_str(mode)

        with self._lock:
            old_mode = self._mode
            if old_mode == target_mode:
                return

            self._mode = target_mode
            logger.info("[SECURITY] Privacy mode transition: %s -> %s", old_mode.value, target_mode.value)

            # Record safe audit event
            self._audit.record_event(
                event_type="PRIVACY_MODE_CHANGE",
                component="SecurityManager",
                action="set_privacy_mode",
                status="SUCCESS",
                auth_method="SYSTEM",
                metadata={"from_mode": old_mode.value, "to_mode": target_mode.value},
            )

            # If entering BLACKOUT, stop any recording immediately
            if target_mode == PrivacyMode.BLACKOUT:
                if self._voice_privacy.is_recording_active:
                    self._voice_privacy.stop_recording()

            # Dispatch to listeners with loop-recursion protection
            if self._is_dispatching_event:
                # Prevent recursive event storms
                return

            self._is_dispatching_event = True
            listeners_snapshot = list(self._listeners)

        try:
            for listener in listeners_snapshot:
                try:
                    listener(target_mode)
                except Exception as exc:
                    logger.warning("[SECURITY] Privacy mode listener '%s' failed: %s", getattr(listener, "__name__", "callback"), exc)
        finally:
            with self._lock:
                self._is_dispatching_event = False

    def subscribe_privacy_mode_change(self, callback: Callable[[PrivacyMode], None]) -> None:
        """Register a callback invoked whenever the privacy mode transitions."""
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def unsubscribe_privacy_mode_change(self, callback: Callable[[PrivacyMode], None]) -> None:
        """Unregister a previously registered privacy mode callback."""
        with self._lock:
            if callback in self._listeners:
                self._listeners.remove(callback)

    def assert_not_blackout(self, action_name: str) -> None:
        """Strict guard checking that the action is not blocked by BLACKOUT mode.

        Raises PrivacyBlackoutError if BLACKOUT is active.
        """
        if self.is_blackout:
            logger.warning("[SECURITY] Action '%s' strictly rejected: BLACKOUT mode active.", action_name)
            raise PrivacyBlackoutError(
                f"Action '{action_name}' is strictly prohibited in BLACKOUT mode."
            )

    # -------------------------------------------------------------------------
    # Subsystem Facades
    # -------------------------------------------------------------------------

    @property
    def authenticator(self) -> DeviceAuthenticator:
        return self._authenticator

    @property
    def voice_privacy(self) -> VoicePrivacyController:
        return self._voice_privacy

    @property
    def audit(self) -> AuditLogger:
        return self._audit

    @property
    def sanitizer(self) -> type[SecretSanitizer]:
        return SecretSanitizer


# -----------------------------------------------------------------------------
# Global Singleton & Dependency Injection API
# -----------------------------------------------------------------------------

_global_security_manager: SecurityManager | None = None
_manager_lock = threading.Lock()


def get_security_manager() -> SecurityManager:
    """Return the global SecurityManager instance, initialized from Settings."""
    global _global_security_manager
    with _manager_lock:
        if _global_security_manager is None:
            privacy_mode: PrivacyMode | str = PrivacyMode.NORMAL
            allow_recording = False
            req_high_risk = False
            pin_hash_str = ""
            try:
                from backend.core.config import get_settings
                settings = get_settings()
                privacy_mode = getattr(settings, "privacy_mode", "NORMAL")
                allow_recording = bool(getattr(settings, "allow_voice_recording", False))
                req_high_risk = bool(getattr(settings, "device_auth_required_for_high_risk", False))
                pin_hash_str = str(getattr(settings, "device_auth_pin_hash", "") or "")
            except Exception as exc:
                logger.debug("SecurityManager using defaults (settings unavailable): %s", exc)

            authenticator = DeviceAuthenticator(required_for_high_risk=req_high_risk)
            if pin_hash_str:
                authenticator.load_pin_hash_str(pin_hash_str)
            voice_privacy = VoicePrivacyController(allow_voice_recording=allow_recording)
            _global_security_manager = SecurityManager(
                privacy_mode=privacy_mode,
                authenticator=authenticator,
                voice_privacy=voice_privacy,
            )
        return _global_security_manager


def set_security_manager(manager: SecurityManager | None) -> None:
    """Override or inject the global SecurityManager instance (used for testing)."""
    global _global_security_manager
    with _manager_lock:
        _global_security_manager = manager


def reset_security_manager() -> None:
    """Reset the global SecurityManager instance to default state."""
    global _global_security_manager
    with _manager_lock:
        _global_security_manager = None
