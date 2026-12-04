"""Device Authenticator enforcing multi-factor verification and anti-voice-spoofing policy.

Rules:
- High-risk actions may require device authentication (PIN, OS challenge, biometric).
- Voice identity alone NEVER authorizes sensitive/consequential actions.
- PINs and credentials are never stored in plaintext (salted PBKDF2-HMAC hash).
- Speech recognition is NEVER treated as authentication.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import threading
from typing import Any

from backend.core.logging import get_logger
from backend.security.types import (
    AuthContext,
    AuthenticationRequiredError,
    VoiceAuthorizationRejectedError,
)

logger = get_logger(__name__)


class DeviceAuthenticator:
    """Manages device-level authentication with salted hash storage and voice authorization gates."""

    def __init__(
        self,
        required_for_high_risk: bool = False,
        salt: bytes | None = None,
        pin_hash: bytes | None = None,
    ) -> None:
        self._required_for_high_risk = required_for_high_risk
        self._salt = salt or os.urandom(16)
        self._pin_hash: bytes | None = pin_hash
        self._lock = threading.Lock()

    @property
    def is_pin_configured(self) -> bool:
        """True if a device PIN or verifier has been set."""
        with self._lock:
            return self._pin_hash is not None

    @property
    def required_for_high_risk(self) -> bool:
        """Whether high-risk actions strictly demand device authentication."""
        return self._required_for_high_risk

    @required_for_high_risk.setter
    def required_for_high_risk(self, value: bool) -> None:
        self._required_for_high_risk = bool(value)

    def set_pin(self, pin: str) -> None:
        """Hash and store PIN with a cryptographic salt using PBKDF2-HMAC (never store plaintext)."""
        clean_pin = (pin or "").strip()
        if not clean_pin:
            raise ValueError("PIN cannot be empty.")

        with self._lock:
            salt = os.urandom(16)
            hashed = hashlib.pbkdf2_hmac("sha256", clean_pin.encode("utf-8"), salt, 100_000)
            self._salt = salt
            self._pin_hash = hashed
            logger.info("Device authentication PIN configured with salted PBKDF2-HMAC.")

    def verify_pin(self, pin: str) -> bool:
        """Verify candidate PIN against the stored salted hash in constant time."""
        clean_pin = (pin or "").strip()
        if not clean_pin:
            return False

        with self._lock:
            if self._pin_hash is None:
                return False
            candidate = hashlib.pbkdf2_hmac("sha256", clean_pin.encode("utf-8"), self._salt, 100_000)
            return hmac.compare_digest(candidate, self._pin_hash)

    def check_voice_authorization_boundary(
        self,
        auth_context: AuthContext | None,
        action_name: str,
        is_sensitive: bool = True,
    ) -> None:
        """Strictly enforces that voice identity alone NEVER authorizes sensitive or consequential actions.

        Raises VoiceAuthorizationRejectedError if an unconfirmed voice request attempts
        a sensitive operation.
        """
        if not is_sensitive or auth_context is None:
            return

        if auth_context.is_voice_only:
            logger.warning(
                "[AUTH] Voice identity alone attempted sensitive action '%s' without confirmation or device auth.",
                action_name,
            )
            raise VoiceAuthorizationRejectedError(
                f"Voice identity alone cannot authorize sensitive action '{action_name}'. "
                f"Explicit user confirmation or device authentication is strictly required."
            )

    def evaluate_high_risk_authorization(
        self,
        auth_context: AuthContext | None,
        action_name: str,
    ) -> bool:
        """Evaluates whether high-risk execution satisfies device authentication requirements.

        If device authentication is required for high risk:
        - Must be verified via device authentication (PIN, biometric, OS prompt).
        """
        if not self._required_for_high_risk:
            return True

        if auth_context and auth_context.device_authenticated:
            return True

        logger.warning(
            "[AUTH] High-risk action '%s' blocked: device authentication required.",
            action_name,
        )
        return False
