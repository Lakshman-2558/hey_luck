"""Security validation for RAG ingestion and document extraction.

Protects against:
1. Ingestion of `.env` files, private keys, certificates, credentials, and token stores.
2. Workspace boundary bypasses, path traversal, and symlink-based escapes.
3. Secret/credential leakage via renamed files using content-based scanning.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from backend.core.logging import get_logger

logger = get_logger(__name__)

# File suffixes that must never be ingested or extracted by RAG
SENSITIVE_EXTENSIONS: frozenset[str] = frozenset({
    ".env",
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".crt",
    ".cer",
    ".der",
    ".jks",
    ".keystore",
    ".kdbx",
    ".ovpn",
    ".ppk",
    ".secret",
    ".asc",
})

# Exact or prefix filenames associated with secrets / authentication material
SENSITIVE_EXACT_FILENAMES: frozenset[str] = frozenset({
    ".env",
    ".git-credentials",
    ".htpasswd",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".dockercfg",
    "id_rsa",
    "id_rsa.pub",
    "id_ed25519",
    "id_ed25519.pub",
    "id_dsa",
    "id_ecdsa",
    "local_api.key",
    "credentials.json",
    "client_secrets.json",
    "client_secret.json",
    "service_account.json",
    "service-account.json",
    "secrets.json",
    "secrets.yaml",
    "secrets.yml",
    "secrets.toml",
    "token.json",
    "auth.db",
    "known_hosts",
    "authorized_keys",
})

SENSITIVE_FILENAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\.env(?:\..+)?$", re.IGNORECASE),
    re.compile(r".*\.env$", re.IGNORECASE),
    re.compile(r"^(?:id_rsa|id_ed25519|id_dsa|id_ecdsa)(?:\..+)?$", re.IGNORECASE),
    re.compile(r".*(?:service[_-]?account|client[_-]?secrets?|private[_-]?key).*\.(?:json|ya?ml|toml|txt|pem|key)$", re.IGNORECASE),
)

# Directory components that store credentials/keys and must never be crawled or ingested
SENSITIVE_DIRECTORY_NAMES: frozenset[str] = frozenset({
    ".ssh",
    ".gnupg",
    ".aws",
    ".azure",
    ".kube",
    ".git",
    ".secrets",
    "secrets",
    "credentials",
})

# Content-level secret detection signatures (defense against renamed credential files)
_CONTENT_SECRET_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private key block", re.compile(r"-----BEGIN\s+(?:[A-Z0-9]+\s+)*PRIVATE KEY-----")),
    (
        "service account credential payload",
        re.compile(r'"type"\s*:\s*"service_account".*?"private_key"', re.DOTALL | re.IGNORECASE),
    ),
    (
        "OAuth client secret payload",
        re.compile(r'"client_secret"\s*:\s*"[^"]{8,}".*?"refresh_token"', re.DOTALL | re.IGNORECASE),
    ),
    ("Google/Gemini API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("OpenAI/vendor secret key", re.compile(r"\bsk-(?:proj-|live-)?[A-Za-z0-9_-]{24,}\b")),
    ("GitHub personal access token", re.compile(r"\b(?:ghp|gho|ghs|ghu)_[A-Za-z0-9]{30,}\b")),
    ("AWS access key ID", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{12,}\b")),
    ("Hey Luck signed auth token", re.compile(r"\bhlk\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}\b")),
    (
        ".env credential assignment",
        re.compile(
            r"(?im)^\s*(?:GEMINI_API_KEY|CLOUD_API_KEY|ELEVENLABS_API_KEY|RAPIDAPI_KEY|"
            r"AWS_SECRET_ACCESS_KEY|MOBILE_API_KEY|PRIVATE_KEY|SECRET_KEY|AUTH_TOKEN|"
            r"DATABASE_PASSWORD|DB_PASSWORD)\s*=\s*['\"]?(?!your_|example|placeholder|changeme)[^\s'\"]{8,}"
        ),
    ),
)


def is_sensitive_path(file_path: Path | str) -> tuple[bool, str | None]:
    """Return ``(True, reason)`` if ``file_path`` identifies a sensitive/credential location."""
    raw = str(file_path or "").strip()
    if not raw or "\x00" in raw:
        return True, "Invalid empty or null-byte file path."

    path = Path(raw)
    name = path.name
    lower_name = name.lower()
    lower_suffix = path.suffix.lower()

    if lower_suffix in SENSITIVE_EXTENSIONS:
        return True, f"Refusing sensitive file extension '{lower_suffix}' ({name})."

    if lower_name in SENSITIVE_EXACT_FILENAMES:
        return True, f"Refusing sensitive credential/configuration file '{name}'."

    for pat in SENSITIVE_FILENAME_PATTERNS:
        if pat.match(name):
            return True, f"Refusing file matching sensitive pattern ({name})."

    parts_lower = [p.lower() for p in path.parts]
    for part in parts_lower[:-1]:
        if part in SENSITIVE_DIRECTORY_NAMES:
            return True, f"Refusing file inside sensitive directory '{part}'."

    # Explicitly guard Hey Luck's local auth key and SSL cert/key directories (data/auth, data/ssl)
    for idx in range(len(parts_lower) - 1):
        if parts_lower[idx] == "data" and parts_lower[idx + 1] in ("auth", "ssl"):
            return True, f"Refusing file inside protected directory 'data/{parts_lower[idx + 1]}'."

    return False, None


def assert_not_sensitive_path(file_path: Path | str) -> None:
    """Raise ``PermissionError`` if ``file_path`` points to a sensitive or credential file."""
    blocked, reason = is_sensitive_path(file_path)
    if blocked:
        raise PermissionError(f"Security error: {reason}")


def scan_content_for_secrets(text: str, *, source_name: str = "") -> tuple[bool, str | None]:
    """Scan extracted document text for embedded private keys, tokens, or .env secrets."""
    if not text:
        return False, None

    for label, pattern in _CONTENT_SECRET_RULES:
        if pattern.search(text):
            return True, f"Refusing ingestion of '{source_name or 'document'}': detected embedded {label}."

    return False, None


def _contains_symlink_component(raw_path: Path, boundary: Path | None = None) -> bool:
    """Return True if the target path or any traversed component above boundary is a symlink/junction."""
    try:
        if raw_path.is_symlink() or os.path.islink(raw_path):
            return True
    except OSError:
        return True

    curr = raw_path
    resolved_boundary = boundary.resolve() if boundary is not None else None
    for _ in range(len(raw_path.parts)):
        try:
            if curr.is_symlink() or os.path.islink(curr):
                return True
        except OSError:
            return True
        if resolved_boundary is not None:
            try:
                if curr.resolve() == resolved_boundary:
                    break
            except OSError:
                pass
        parent = curr.parent
        if parent == curr:
            break
        curr = parent
    return False


def validate_safe_rag_path(
    file_path: Path | str,
    *,
    validator: Any | None = None,
    enforce_workspace: bool = True,
) -> Path:
    """Validate path against sensitive exclusions, symlinks, and approved workspace boundaries."""
    raw_str = str(file_path or "").strip()
    if not raw_str or "\x00" in raw_str:
        raise PermissionError("Security error: invalid file path.")

    assert_not_sensitive_path(raw_str)

    raw_path = Path(raw_str)
    if enforce_workspace:
        if validator is None:
            from backend.tools.tool_validator import ToolValidator
            validator = ToolValidator()
        ws_root = Path(validator.workspace_dir).resolve()
        candidate_raw = raw_path if raw_path.is_absolute() else (ws_root / raw_path)

        if _contains_symlink_component(candidate_raw, boundary=ws_root):
            raise PermissionError(
                f"Security error: Symbolic links are prohibited for RAG ingestion ({raw_str})."
            )

        valid, resolved_path, err = validator.validate_path_in_workspace(raw_str)
        if not valid or resolved_path is None:
            raise PermissionError(f"Security error: {err}")
    else:
        if _contains_symlink_component(raw_path):
            raise PermissionError(
                f"Security error: Symbolic links are prohibited for RAG ingestion ({raw_str})."
            )
        resolved_path = raw_path.resolve()

    # Re-check resolved path in case normalization exposed a sensitive file/dir
    assert_not_sensitive_path(resolved_path)
    return resolved_path
