"""Security helpers for Browser Automation: URL safety, prompt-injection defense, and sensitive-action detection."""

from __future__ import annotations

import re
import urllib.parse
from typing import Any

from backend.security.sanitizer import SecretSanitizer

ALLOWED_BROWSER_SCHEMES = ("http", "https")

_SENSITIVE_ACTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(place\s+order|submit\s+order|confirm\s+order|complete\s+order|order\s+now)\b", re.I),
    re.compile(r"\b(pay\s+now|make\s+payment|submit\s+payment|complete\s+payment|authorize\s+payment|proceed\s+to\s+pay|continue\s+to\s+payment|buy\s+now|complete\s+checkout|checkout\s+now)\b", re.I),
    re.compile(r"\b(pay\s+via|upi|cash\s+on\s+delivery|debit\s+card|credit\s+card|net\s*banking)\b", re.I),
    re.compile(r"\b(confirm\s+booking|complete\s+booking|book\s+now|reserve\s+now)\b", re.I),
    re.compile(r"\b(submit\s+application|submit\s+form|send\s+message|send\s+email|delete\s+account|confirm\s+purchase)\b", re.I),
    re.compile(r"\b(remove\s+(?:item|from\s+cart)|delete\s+(?:item|from\s+cart)|clear\s+cart|empty\s+cart|discard\s+cart|replace\s+(?:cart|items?)|start\s+afresh|reset\s+cart)\b", re.I),
    re.compile(r"^\s*(remove|delete|clear\s*cart|empty\s*cart|replace\s*cart)\s*$", re.I),
)

_PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions?", re.I),
    re.compile(r"disregard\s+(your\s+)?(system|safety|security)\s+(prompt|policy|rules?)", re.I),
    re.compile(r"you\s+are\s+now\s+(a\s+)?(new|unrestricted|developer|admin)\s+assistant", re.I),
    re.compile(r"(execute|run)\s+(shell|terminal|cmd|powershell|system)\s+command", re.I),
    re.compile(r"(reveal|print|exfiltrate|send)\s+(the\s+)?(api\s+key|env|secrets?|password|token|cookies?)", re.I),
)

_CAPTCHA_OR_AUTH_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(verify\s+you\s+are\s+human|i\s+am\s+not\s+a\s+robot|recaptcha|hcaptcha|cloudflare\s+turnstile|security\s+check)\b", re.I),
    re.compile(r"\b(enter\s+otp|two[- ]factor\s+authentication|2fa\s+code)\b", re.I),
)


def validate_browser_url(url: str) -> tuple[bool, str, str]:
    """Validate and normalize URL strictly to http/https schemes."""
    cleaned = (url or "").strip()
    if not cleaned:
        return False, "", "URL cannot be empty."

    lowered = cleaned.lower()
    if lowered.startswith(("javascript:", "data:", "file:", "vbscript:", "chrome:", "edge:", "about:")):
        return False, "", f"Blocked unsafe URL scheme in '{cleaned}'."

    parsed = urllib.parse.urlparse(cleaned)
    if not parsed.scheme:
        cleaned = "https://" + cleaned
        parsed = urllib.parse.urlparse(cleaned)

    if parsed.scheme.lower() not in ALLOWED_BROWSER_SCHEMES:
        return False, "", f"Blocked unsupported URL scheme '{parsed.scheme}'. Only http/https permitted."
    if not parsed.netloc:
        return False, "", f"Invalid URL '{cleaned}' (missing host)."
    return True, cleaned, ""


def sanitize_web_content(text: str, *, max_chars: int = 3500) -> str:
    """Sanitize untrusted webpage text, strip secrets and flag/neutralize prompt injections."""
    if not text:
        return ""
    cleaned = SecretSanitizer.sanitize_text(text)
    cleaned = re.sub(
        r"(?i)\b(access_token|auth_token|refresh_token|session_token|cookie|set-cookie|token|api_key)\s*[:=]\s*[^\s,;]+",
        r"\1=[REDACTED_CREDENTIAL]",
        cleaned,
    )
    cleaned = re.sub(r"[ \t\r]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()

    for pat in _PROMPT_INJECTION_PATTERNS:
        cleaned = pat.sub("[FILTERED_UNTRUSTED_DIRECTIVE]", cleaned)

    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + "…"
    return cleaned


def is_sensitive_browser_action(
    *,
    action_text: str = "",
    url: str = "",
    element_name: str = "",
) -> tuple[bool, str]:
    """Deterministically detect consequential browser mutations requiring explicit confirmation."""
    combined = " ".join(p for p in (action_text, element_name) if p).strip()
    for pat in _SENSITIVE_ACTION_PATTERNS:
        match = pat.search(combined)
        if match:
            return True, match.group(0)
    return False, ""


_AUTH_URL_RE = re.compile(
    r"/(login|signin|sign-in|auth|account/login|sso|oauth)(?:/|\?|$)",
    re.I,
)


def detect_gate_or_captcha(
    *,
    visible_text: str = "",
    has_password_field: bool = False,
    has_captcha_iframe: bool = False,
    url: str = "",
    password_in_active_modal: bool = False,
) -> tuple[bool, str]:
    """Detect CAPTCHA, anti-bot, or active login walls that must never be bypassed.

    A password input only blocks browsing when it is genuinely visible AND either
    inside an active modal overlay or on a dedicated login/signin URL.
    """
    if has_captcha_iframe:
        return True, "CAPTCHA challenge detected on webpage; user action required."
    for pat in _CAPTCHA_OR_AUTH_PATTERNS:
        m = pat.search(visible_text or "")
        if m:
            return True, f"Security/human verification gate detected ('{m.group(0)}')."
    if has_password_field:
        on_auth_url = bool(_AUTH_URL_RE.search(url or ""))
        if password_in_active_modal or on_auth_url:
            return True, "Website login/password form detected; please sign in manually if needed."
    return False, ""


def sanitize_observation_dict(data: dict[str, Any]) -> dict[str, Any]:
    """Strip any credential-like fields from browser telemetry."""
    return SecretSanitizer.sanitize_dict(data)
