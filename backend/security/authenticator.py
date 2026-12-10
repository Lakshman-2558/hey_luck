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
import time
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
        self._failed_pin_attempts = 0
        self._pin_locked_until = 0.0
        self._max_pin_failures = 5
        self._pin_lockout_seconds = 300.0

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

    def load_pin_hash_str(self, encoded: str) -> bool:
        """Load pre-hashed PIN formatted as ``salt_hex:hash_hex`` without storing plaintext."""
        raw = (encoded or "").strip()
        if not raw or ":" not in raw:
            return False
        salt_hex, hash_hex = raw.split(":", 1)
        try:
            salt = bytes.fromhex(salt_hex.strip())
            pin_hash = bytes.fromhex(hash_hex.strip())
        except ValueError:
            logger.warning("Ignoring malformed device_auth_pin_hash configuration.")
            return False
        if len(salt) < 8 or len(pin_hash) < 16:
            return False
        with self._lock:
            self._salt = salt
            self._pin_hash = pin_hash
        return True

    def is_pin_locked(self) -> tuple[bool, int]:
        """Return ``(locked, retry_after_seconds)`` if PIN attempts are temporarily locked."""
        with self._lock:
            now = time.monotonic()
            if self._pin_locked_until > now:
                return True, max(1, int(self._pin_locked_until - now))
            if self._pin_locked_until and self._pin_locked_until <= now:
                self._pin_locked_until = 0.0
                self._failed_pin_attempts = 0
            return False, 0

    def verify_pin(self, pin: str) -> bool:
        """Verify candidate PIN against the stored salted hash in constant time with lockout protection."""
        clean_pin = (pin or "").strip()
        if not clean_pin:
            return False

        with self._lock:
            now = time.monotonic()
            if self._pin_locked_until > now:
                return False
            if self._pin_locked_until and self._pin_locked_until <= now:
                self._pin_locked_until = 0.0
                self._failed_pin_attempts = 0

            if self._pin_hash is None:
                return False
            candidate = hashlib.pbkdf2_hmac("sha256", clean_pin.encode("utf-8"), self._salt, 100_000)
            if hmac.compare_digest(candidate, self._pin_hash):
                self._failed_pin_attempts = 0
                self._pin_locked_until = 0.0
                return True

            self._failed_pin_attempts += 1
            if self._failed_pin_attempts >= self._max_pin_failures:
                self._pin_locked_until = now + self._pin_lockout_seconds
                logger.warning(
                    "[AUTH] PIN verification locked for %.0fs after %d failed attempts.",
                    self._pin_lockout_seconds,
                    self._failed_pin_attempts,
                )
            return False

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
