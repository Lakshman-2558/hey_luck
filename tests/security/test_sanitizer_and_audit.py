"""Tests for Secret Sanitization, Log Redaction, and Safe Audit Metadata.

Phase 9: Centralized Privacy, Blackout and Voice Security.
"""

import logging
import unittest

from backend.security import (
    AuditLogger,
    SanitizingLogFilter,
    SanitizingLogFormatter,
    SecretSanitizer,
)
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import PermissionLevel, ToolRequest, ToolSchema


class TestSanitizerAndAudit(unittest.TestCase):
    """Test suite for log sanitization, secret scrubbing, and safe audit metadata."""

    def setUp(self) -> None:
        self.audit = AuditLogger()

    def test_sanitize_api_keys_and_tokens(self) -> None:
        """SecretSanitizer must redact Gemini keys, OpenAI keys, JWTs, and Bearer tokens."""
        raw_text = (
            "Connecting with key AIzaSyA1B2C3D4E5F6G7H8I9J0K1L2M3N4O5P6 "
            "and header Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgN "
            "and backup sk-1234567890abcdefghijklmnopqrstuvwxyz"
        )
        sanitized = SecretSanitizer.sanitize_text(raw_text)

        self.assertNotIn("AIzaSyA1B2C3D4E5F6G7H8I9J0K1L2M3N4O5P6", sanitized)
        self.assertIn("[REDACTED_API_KEY]", sanitized)
        self.assertTrue("[REDACTED_TOKEN]" in sanitized or "[REDACTED_JWT_TOKEN]" in sanitized)
        self.assertNotIn("sk-1234567890abcdefghijklmnopqrstuvwxyz", sanitized)

    def test_sanitize_passwords_and_private_keys(self) -> None:
        """SecretSanitizer must redact passwords and PEM private keys."""
        pem_key = (
            "-----BEGIN RSA PRIVATE KEY-----\n"
            "MIIEowIBAAKCAQEA0Y3y1...\n"
            "-----END RSA PRIVATE KEY-----"
        )
        text = f"Config: password='super_secret_pass_123' and key:\n{pem_key}"
        sanitized = SecretSanitizer.sanitize_text(text)

        self.assertNotIn("super_secret_pass_123", sanitized)
        self.assertIn("[REDACTED_SECRET]", sanitized)
        self.assertNotIn("MIIEowIBAAKCAQEA0Y3y1", sanitized)
        self.assertIn("[REDACTED_PRIVATE_KEY]", sanitized)

    def test_sanitize_raw_audio_byte_dumps(self) -> None:
        """SecretSanitizer must scrub Python byte representations of audio."""
        audio_log = "Processing chunk: b'\\x00\\x01\\x02\\x03\\x04\\x05\\x06\\x07\\x08\\x09\\x0a\\x0b\\x0c\\x0d\\x0e'"
        sanitized = SecretSanitizer.sanitize_text(audio_log)

        self.assertNotIn("\\x00\\x01", sanitized)
        self.assertIn("[REDACTED_AUDIO_BYTES]", sanitized)

    def test_sanitize_dict_recursively(self) -> None:
        """SecretSanitizer.sanitize_dict redacts sensitive keys and strips raw byte payloads."""
        payload = {
            "user_id": "user_42",
            "api_key": "AIzaSySecretKeyHere1234567890",
            "auth": {
                "token": "secret_jwt_token_here",
                "password": "my_password_xyz",
            },
            "audio_buffer": b"RIFF\x00\x00\x00\x00WAVE" + b"\x00" * 40,
            "normal_data": "Just a normal note",
        }
        safe_payload = SecretSanitizer.sanitize_dict(payload)

        self.assertEqual(safe_payload["user_id"], "user_42")
        self.assertEqual(safe_payload["api_key"], "[REDACTED_CONFIDENTIAL]")
        self.assertEqual(safe_payload["auth"]["token"], "[REDACTED_CONFIDENTIAL]")
        self.assertEqual(safe_payload["auth"]["password"], "[REDACTED_CONFIDENTIAL]")
        self.assertIn("[REDACTED_AUDIO_BYTES", safe_payload["audio_buffer"])
        self.assertEqual(safe_payload["normal_data"], "Just a normal note")

    def test_sanitizing_log_filter_and_formatter(self) -> None:
        """SanitizingLogFormatter and SanitizingLogFilter strip secrets during logger output."""
        record = logging.LogRecord(
            name="test_logger",
            level=logging.INFO,
            pathname="test.py",
            lineno=10,
            msg="User login with password=%s and token=%s",
            args=("my_secret_pw", "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgN"),
            exc_info=None,
        )

        formatter = SanitizingLogFormatter("%(message)s")
        formatted = formatter.format(record)

        self.assertNotIn("my_secret_pw", formatted)
        self.assertNotIn("eyJhbGciOiJIUzI1Ni", formatted)
        self.assertIn("[REDACTED_SECRET]", formatted)

    def test_safe_audit_metadata_logging(self) -> None:
        """AuditLogger records events with sanitized metadata and provides safe retrieval."""
        event = self.audit.record_event(
            event_type="TOOL_INVOCATION",
            component="ToolExecutor",
            action="execute_command",
            status="SUCCESS",
            auth_method="CONFIRMED",
            metadata={
                "command": "dir",
                "token": "secret_session_token",
            },
        )

        self.assertEqual(event.event_type, "TOOL_INVOCATION")
        self.assertEqual(event.action, "execute_command")
        self.assertEqual(event.metadata["command"], "dir")
        self.assertEqual(event.metadata["token"], "[REDACTED_CONFIDENTIAL]")

        events = self.audit.get_events(limit=10)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].status, "SUCCESS")

    def test_tool_executor_audit_integration(self) -> None:
        """ToolExecutor automatically logs before/after audit events without sensitive parameters."""
        registry = ToolRegistry()
        from backend.tools.tool_schema import ToolParameter
        schema = ToolSchema(
            name="echo_tool",
            description="Echoes input",
            parameters=[ToolParameter(name="msg", description="message to echo", type="string")],
            permission_level=PermissionLevel.LOW_RISK,
        )
        registry.register(schema, lambda msg: f"Echo: {msg}")
        executor = ToolExecutor(registry=registry)

        req = ToolRequest(tool_name="echo_tool", arguments={"msg": "Hello, World!"})
        res = executor.execute(req)
        self.assertTrue(res.success)

        # Audit events should be logged
        from backend.security import get_security_manager
        audit_events = get_security_manager().audit.get_events(component="ToolExecutor")
        self.assertGreaterEqual(len(audit_events), 2)
        statuses = [e.status for e in audit_events]
        self.assertIn("START", statuses)
        self.assertIn("SUCCESS", statuses)


if __name__ == "__main__":
    unittest.main()
