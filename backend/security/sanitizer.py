"""Secret and sensitive data sanitizer for prompts, logs, and audit metadata.

Ensures API keys, tokens, passwords, private keys, raw audio byte dumps, and
credentials NEVER enter prompts or unredacted log streams.
"""

from __future__ import annotations

import logging
import re
from typing import Any

# Sensitive key names to redact in dictionary traversal
SENSITIVE_KEY_PATTERNS = {
    "api_key",
    "apikey",
    "secret",
    "token",
    "password",
    "passwd",
    "access_token",
    "refresh_token",
    "auth_token",
    "authorization",
    "client_secret",
    "credential",
    "credentials",
    "private_key",
    "pin",
    "hash",
    "salt",
    "rapidapi_key",
    "rapidapi",
    "x-rapidapi-key",
    "pairing_code",
    "local_api_key",
    "mobile_api_key",
}

# Regex patterns for scanning unstructured text
_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Google / Gemini API keys: AIzaSy...
    (re.compile(r"AIzaSy[A-Za-z0-9_-]{28,45}"), "[REDACTED_API_KEY]"),
    # OpenAI / Anthropic-like keys: sk-...
    (re.compile(r"sk-[A-Za-z0-9_-]{20,}"), "[REDACTED_API_KEY]"),
    # RapidAPI keys: e.g. 69fa5c0fc6msh...
    (re.compile(r"\b[0-9a-f]{10,}msh[0-9a-zA-Z]{30,}\b"), "[REDACTED_RAPIDAPI_KEY]"),
    # JWT tokens: eyJ...
    (re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+"), "[REDACTED_JWT_TOKEN]"),
    # Hey Luck signed API tokens: hlk.<payload>.<sig>
    (re.compile(r"\bhlk\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{16,}\b"), "[REDACTED_API_TOKEN]"),
    # Bearer authorization tokens
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9_\-\.]{12,}"), "Bearer [REDACTED_TOKEN]"),
    # WebSocket bearer subprotocol tokens: bearer.<token>
    (re.compile(r"(?i)\bbearer\.[A-Za-z0-9_\-\.]{12,}"), "bearer.[REDACTED_TOKEN]"),
    # URL query token/pairing parameters
    (re.compile(r"(?i)([?&](?:token|pair)=)[A-Za-z0-9_\-\.]+"), r"\1[REDACTED]"),
    # Authorization header lines
    (re.compile(r"(?i)\bAuthorization\s*:\s*(?:Bearer|Basic|Token)?\s*['\"]?[A-Za-z0-9_\-\.\+/=]{10,}['\"]?"), "Authorization: [REDACTED_AUTH]"),
    # Key-value secret assignments: api_key=..., secret="...", password = '...'
    (
        re.compile(
            r"(?i)\b(api_key|apikey|secret|password|passwd|auth_token|client_secret|pin|rapidapi_key)\s*([:=])\s*(['\"]?)[^'\",\s}{\]]+(\3)",
        ),
        r"\1\2\3[REDACTED_SECRET]\4",
    ),
    # PEM Private Keys
    (
        re.compile(
            r"-----BEGIN (?:RSA )?PRIVATE KEY-----[\s\S]*?-----END (?:RSA )?PRIVATE KEY-----",
            re.MULTILINE,
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
    # Raw audio bytes dumps in Python repr: b'\x..', b'RIFF...', or long hex sequences
    (re.compile(r"b['\"][^'\"]*(?:\\x[0-9a-fA-F]{2}){3,}[^'\"]*['\"]"), "[REDACTED_AUDIO_BYTES]"),
    (re.compile(r"b['\"]RIFF[\s\S]{4,}?['\"]"), "[REDACTED_AUDIO_BYTES]"),
    (re.compile(r"<bytes of length \d+>"), "[REDACTED_BYTES]"),
]


class SecretSanitizer:
    """Provides redaction of secrets, tokens, API keys, and binary byte dumps."""

    @classmethod
    def sanitize_text(cls, text: str) -> str:
        """Scan string and replace sensitive substrings with redact tokens."""
        if not text:
            return text
        result = text
        for pattern, replacement in _PATTERNS:
            result = pattern.sub(replacement, result)
        return result

    @classmethod
    def sanitize_dict(cls, data: Any, max_depth: int = 5) -> Any:
        """Recursively sanitize nested dictionaries and lists, stripping credentials and byte arrays."""
        if max_depth <= 0:
            return "[MAX_DEPTH_REACHED]"

        if isinstance(data, bytes):
            return f"[REDACTED_BINARY_DATA length={len(data)}]"

        if isinstance(data, dict):
            sanitized: dict[str, Any] = {}
            for k, v in data.items():
                k_str = str(k).lower().strip()
                # Check if key itself denotes sensitive data
                if any(sens in k_str for sens in SENSITIVE_KEY_PATTERNS):
                    sanitized[k] = "[REDACTED_CONFIDENTIAL]"
                elif isinstance(v, (dict, list, tuple, set)):
                    sanitized[k] = cls.sanitize_dict(v, max_depth=max_depth - 1)
                elif isinstance(v, bytes):
                    sanitized[k] = f"[REDACTED_AUDIO_BYTES length={len(v)}]"
                elif isinstance(v, str):
                    sanitized[k] = cls.sanitize_text(v)
                else:
                    sanitized[k] = v
            return sanitized

        if isinstance(data, (list, tuple, set)):
            sanitized_list = [
                cls.sanitize_dict(item, max_depth=max_depth - 1)
                if isinstance(item, (dict, list, tuple, set))
                else (f"[REDACTED_BINARY length={len(item)}]" if isinstance(item, bytes) else cls.sanitize_text(str(item)) if isinstance(item, str) else item)
                for item in data
            ]
            return type(data)(sanitized_list) if not isinstance(data, set) else set(sanitized_list)

        if isinstance(data, str):
            return cls.sanitize_text(data)

        return data


class SanitizingLogFormatter(logging.Formatter):
    """Logging Formatter that scrubs secrets and raw byte dumps from log records before display."""

    def format(self, record: logging.LogRecord) -> str:
        formatted = super().format(record)
        return SecretSanitizer.sanitize_text(formatted)


class SanitizingLogFilter(logging.Filter):
    """Logging Filter that scrubs args and msg in-place before handlers process them."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = SecretSanitizer.sanitize_text(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = SecretSanitizer.sanitize_dict(record.args)
            elif isinstance(record.args, tuple):
                record.args = tuple(
                    SecretSanitizer.sanitize_text(a) if isinstance(a, str)
                    else (f"[REDACTED_BYTES len={len(a)}]" if isinstance(a, bytes) else a)
                    for a in record.args
                )
        return True
