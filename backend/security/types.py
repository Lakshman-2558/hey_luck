"""Type definitions, enums, dataclasses, and exceptions for the Security & Privacy subsystem.

Phase 9: Centralized Privacy, Blackout and Voice Security.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


class PrivacyMode(str, Enum):
    """Global privacy modes supported by Hey Luck."""

    NORMAL = "NORMAL"
    PRIVATE = "PRIVATE"
    BLACKOUT = "BLACKOUT"

    @classmethod
    def from_str(cls, value: str) -> PrivacyMode:
        clean = (value or "").strip().upper()
        for mode in cls:
            if mode.value == clean:
                return mode
        return cls.NORMAL


class AuthLevel(str, Enum):
    """Required authorization tier for actions."""

    NONE = "NONE"
    CONFIRMATION = "CONFIRMATION"
    DEVICE_AUTH = "DEVICE_AUTH"


class AuthSource(str, Enum):
    """Source channel requesting an action."""

    VOICE = "VOICE"
    UI = "UI"
    API = "API"
    SYSTEM = "SYSTEM"
    UNKNOWN = "UNKNOWN"

    @classmethod
    def from_str(cls, value: str) -> AuthSource:
        clean = (value or "").strip().upper()
        for src in cls:
            if src.value == clean:
                return src
        return cls.UNKNOWN


@dataclass
class AuthContext:
    """Security authorization context accompanying an action request."""

    source: AuthSource = AuthSource.UNKNOWN
    voice_identified: bool = False
    confirmed: bool = False
    device_authenticated: bool = False
    user_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def is_voice_only(self) -> bool:
        """True if authorization claims rely solely on voice origin/identification without secondary proof."""
        if self.source == AuthSource.VOICE or self.voice_identified:
            return not self.confirmed and not self.device_authenticated
        return False


@dataclass
class AuditEvent:
    """Safe audit trail entry recording security decisions without storing sensitive content."""

    timestamp: str
    event_type: str
    component: str
    action: str
    status: str
    auth_method: str = "NONE"
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def create(
        cls,
        *,
        event_type: str,
        component: str,
        action: str,
        status: str,
        auth_method: str = "NONE",
        metadata: dict[str, Any] | None = None,
    ) -> AuditEvent:
        return cls(
            timestamp=datetime.now(timezone.utc).isoformat(),
            event_type=event_type,
            component=component,
            action=action,
            status=status,
            auth_method=auth_method,
            metadata=metadata or {},
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "event_type": self.event_type,
            "component": self.component,
            "action": self.action,
            "status": self.status,
            "auth_method": self.auth_method,
            "metadata": self.metadata,
        }


# -----------------------------------------------------------------------------
# Security & Privacy Exceptions
# -----------------------------------------------------------------------------


class SecurityError(Exception):
    """Base exception for all security subsystem errors."""


class PrivacyBlackoutError(SecurityError):
    """Raised when an operation is strictly prohibited due to active BLACKOUT privacy mode."""


class AuthenticationRequiredError(SecurityError):
    """Raised when an action requires explicit user confirmation or device authentication."""


class VoiceAuthorizationRejectedError(SecurityError):
    """Raised when a sensitive action cannot be authorized by voice identity alone."""


class VoicePrivacyViolationError(SecurityError):
    """Raised when an operation violates voice privacy policy (e.g. attempting to persist raw audio)."""
