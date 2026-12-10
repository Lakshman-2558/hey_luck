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
from backend.security.rate_limiter import (
    SlidingWindowRateLimiter,
    check_ws_message_rate_limit,
    get_rate_limiter,
    rate_limit_dependency,
    reset_rate_limiter,
)
from backend.security.sanitizer import (
    SanitizingLogFilter,
    SanitizingLogFormatter,
    SecretSanitizer,
)
from backend.security.token_auth import (
    APITokenManager,
    ExpiredTokenError,
    InvalidTokenError,
    MissingTokenError,
    TokenAuthError,
    TokenClaims,
    extract_ws_credentials,
    get_token_manager,
    load_local_bootstrap_secret,
    mint_signed_token,
    require_api_auth,
    reset_token_manager,
    resolve_auth_device_id,
    resolve_session_owner,
    validate_device_claims,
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
    "APITokenManager",
    "AuditEvent",
    "AuthContext",
    "AuthLevel",
    "AuthSource",
    "AuthenticationRequiredError",
    "AuditLogger",
    "DeviceAuthenticator",
    "ExpiredTokenError",
    "InvalidTokenError",
    "MissingTokenError",
    "PrivacyBlackoutError",
    "PrivacyMode",
    "SanitizingLogFilter",
    "SanitizingLogFormatter",
    "SecretSanitizer",
    "SecurityError",
    "SecurityManager",
    "SlidingWindowRateLimiter",
    "TokenAuthError",
    "TokenClaims",
    "VoiceAuthorizationRejectedError",
    "VoicePrivacyController",
    "VoicePrivacyViolationError",
    "check_ws_message_rate_limit",
    "extract_ws_credentials",
    "get_rate_limiter",
    "get_security_manager",
    "get_token_manager",
    "load_local_bootstrap_secret",
    "mint_signed_token",
    "rate_limit_dependency",
    "require_api_auth",
    "reset_rate_limiter",
    "reset_security_manager",
    "reset_token_manager",
    "resolve_auth_device_id",
    "resolve_session_owner",
    "set_security_manager",
    "validate_device_claims",
]
