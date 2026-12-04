"""Hey Luck Central Security & Privacy Subsystem (Phase 9).

Exports authoritative manager, types, privacy modes, sanitization, device auth,
and audit facilities.
"""

from backend.security.audit import AuditLogger
from backend.security.authenticator import DeviceAuthenticator
from backend.security.manager import (
    SecurityManager,
    get_security_manager,
    reset_security_manager,
    set_security_manager,
)
from backend.security.sanitizer import (
    SanitizingLogFilter,
    SanitizingLogFormatter,
    SecretSanitizer,
)
from backend.security.types import (
    AuditEvent,
    AuthContext,
    AuthLevel,
    AuthSource,
    AuthenticationRequiredError,
    PrivacyBlackoutError,
    PrivacyMode,
    SecurityError,
    VoiceAuthorizationRejectedError,
    VoicePrivacyViolationError,
)
from backend.security.voice_privacy import VoicePrivacyController

__all__ = [
    "AuditEvent",
    "AuthContext",
    "AuthLevel",
    "AuthSource",
    "AuthenticationRequiredError",
    "AuditLogger",
    "DeviceAuthenticator",
    "PrivacyBlackoutError",
    "PrivacyMode",
    "SanitizingLogFilter",
    "SanitizingLogFormatter",
    "SecretSanitizer",
    "SecurityError",
    "SecurityManager",
    "VoiceAuthorizationRejectedError",
    "VoicePrivacyController",
    "VoicePrivacyViolationError",
    "get_security_manager",
    "reset_security_manager",
    "set_security_manager",
]
