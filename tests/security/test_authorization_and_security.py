"""Tests for Device Authentication, Voice Authorization rejection, and confirmation policy.

Phase 9: Centralized Privacy, Blackout and Voice Security.
"""

import unittest

from backend.security import (
    AuthContext,
    AuthLevel,
    AuthSource,
    DeviceAuthenticator,
    SecurityManager,
    VoiceAuthorizationRejectedError,
)
from backend.tools.permission_manager import PermissionManager
from backend.tools.tool_schema import PermissionLevel, ToolSchema


class TestAuthorizationAndSecurity(unittest.TestCase):
    """Test suite for authorization tiers, device auth, and anti-voice-spoofing."""

    def setUp(self) -> None:
        self.authenticator = DeviceAuthenticator()
        self.sec_mgr = SecurityManager(authenticator=self.authenticator)
        self.perm_mgr = PermissionManager(allow_high_risk=True, security_manager=self.sec_mgr)

    def test_auth_context_voice_only_property(self) -> None:
        """AuthContext.is_voice_only is True only when no secondary auth is present."""
        ctx_voice = AuthContext(source=AuthSource.VOICE)
        self.assertTrue(ctx_voice.is_voice_only)

        # Voice + explicit user confirmation -> is_voice_only is False
        ctx_confirmed = AuthContext(source=AuthSource.VOICE, confirmed=True)
        self.assertFalse(ctx_confirmed.is_voice_only)

        # Voice + device authenticated -> is_voice_only is False
        ctx_device_auth = AuthContext(source=AuthSource.VOICE, device_authenticated=True)
        self.assertFalse(ctx_device_auth.is_voice_only)

        # UI origin -> is_voice_only is False
        ctx_ui = AuthContext(source=AuthSource.UI)
        self.assertFalse(ctx_ui.is_voice_only)

    def test_voice_identity_alone_rejected_for_sensitive_action(self) -> None:
        """Voice identity alone MUST NEVER authorize sensitive/consequential actions."""
        # Authenticator direct boundary check
        ctx_voice = AuthContext(source=AuthSource.VOICE, voice_identified=True)
        with self.assertRaises(VoiceAuthorizationRejectedError):
            self.authenticator.check_voice_authorization_boundary(
                ctx_voice, action_name="delete_database", is_sensitive=True
            )

        # Non-sensitive action passes
        self.authenticator.check_voice_authorization_boundary(
            ctx_voice, action_name="read_time", is_sensitive=False
        )

        # Confirmed voice passes boundary
        ctx_confirmed = AuthContext(source=AuthSource.VOICE, voice_identified=True, confirmed=True)
        self.authenticator.check_voice_authorization_boundary(
            ctx_confirmed, action_name="delete_database", is_sensitive=True
        )

    def test_permission_manager_rejects_voice_only_for_sensitive_tools(self) -> None:
        """PermissionManager demands explicit secondary confirmation if request is voice-only."""
        schema_conf = ToolSchema(
            name="send_email",
            description="Sends an email",
            parameters=[],
            permission_level=PermissionLevel.CONFIRMATION_REQUIRED,
        )

        ctx_voice = AuthContext(source=AuthSource.VOICE)
        decision = self.perm_mgr.evaluate(schema_conf, {}, confirmed=False, auth_context=ctx_voice)

        self.assertFalse(decision.allowed)
        self.assertTrue(decision.needs_confirmation)
        self.assertIn("Voice identity alone cannot authorize", decision.reason)

    def test_device_auth_pin_salted_hash_storage(self) -> None:
        """PIN is hashed with salt using PBKDF2-HMAC; plaintext is never stored."""
        self.assertFalse(self.authenticator.is_pin_configured)

        self.authenticator.set_pin("123456")
        self.assertTrue(self.authenticator.is_pin_configured)

        # Verify raw string '123456' is nowhere in internal bytes
        self.assertNotIn(b"123456", self.authenticator._pin_hash)

        # Verify correct PIN
        self.assertTrue(self.authenticator.verify_pin("123456"))

        # Verify wrong PIN
        self.assertFalse(self.authenticator.verify_pin("654321"))
        self.assertFalse(self.authenticator.verify_pin(""))

    def test_high_risk_requires_device_auth_when_configured(self) -> None:
        """When required_for_high_risk=True, high-risk tools demand device authentication."""
        self.authenticator.required_for_high_risk = True

        schema_high = ToolSchema(
            name="format_disk",
            description="High risk system action",
            parameters=[],
            permission_level=PermissionLevel.HIGH_RISK,
        )

        # Request without device auth -> denied with needs_device_auth=True
        ctx_unauth = AuthContext(source=AuthSource.UI, device_authenticated=False)
        decision_unauth = self.perm_mgr.evaluate(
            schema_high, {}, confirmed=True, auth_context=ctx_unauth
        )
        self.assertFalse(decision_unauth.allowed)
        self.assertTrue(decision_unauth.needs_device_auth)
        self.assertIn("requires device authentication", decision_unauth.reason)

        # Request with device auth and confirmation -> allowed
        ctx_auth = AuthContext(source=AuthSource.UI, device_authenticated=True)
        decision_auth = self.perm_mgr.evaluate(
            schema_high, {}, confirmed=True, auth_context=ctx_auth
        )
        self.assertTrue(decision_auth.allowed)


if __name__ == "__main__":
    unittest.main()
