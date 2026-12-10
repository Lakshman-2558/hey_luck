"""Bearer-token authentication, pairing-code exchange, and FastAPI/WebSocket auth guards.

Reuses SecurityManager, AuditLogger, SecretSanitizer, and stdlib HMAC/PBKDF2 primitives
without external dependencies or hardcoded secrets.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request, WebSocket, status

from backend.core.config import PROJECT_ROOT, get_settings
from backend.core.logging import get_logger
from backend.security.manager import get_security_manager
from backend.security.types import AuthContext, AuthSource

logger = get_logger(__name__)

TOKEN_PREFIX = "hlk"
WS_SUBPROTOCOL = "hey-luck-v1"
WS_BEARER_PREFIX = "bearer."


class TokenAuthError(Exception):
    """Base error raised for missing, invalid, or expired API credentials."""


class MissingTokenError(TokenAuthError):
    """Raised when no authentication token is supplied."""


class InvalidTokenError(TokenAuthError):
    """Raised when the supplied authentication token is malformed or fails verification."""


class ExpiredTokenError(TokenAuthError):
    """Raised when a signed authentication token has passed its expiration timestamp."""


@dataclass(frozen=True)
class TokenClaims:
    """Validated claims extracted from an API Bearer token."""

    subject: str
    scope: str
    issued_at: int
    expires_at: int
    jti: str = ""
    owner: str | None = None
    device_id: str | None = None
    device_version: int | None = None


def resolve_session_owner(auth: AuthContext | None) -> str:
    """Resolve the canonical session owner ID from an AuthContext (defaulting to ``local``)."""
    if auth is None:
        return "local"
    explicit_owner = str(auth.metadata.get("owner") or "").strip() if auth.metadata else ""
    if explicit_owner:
        return explicit_owner
    user_id = (auth.user_id or "").strip()
    return user_id or "local"


def resolve_auth_device_id(auth: AuthContext | None) -> str | None:
    """Return the authenticated registered device UUID from an AuthContext if present."""
    if auth is None or not auth.metadata:
        return None
    val = str(auth.metadata.get("device_id") or "").strip()
    return val or None


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def _derive_signing_key(secret: str) -> bytes:
    return hmac.new(secret.encode("utf-8"), b"hey-luck-api-token-v1", hashlib.sha256).digest()


def _sign_payload(secret: str, payload_b64: str) -> str:
    signing_key = _derive_signing_key(secret)
    message = f"{TOKEN_PREFIX}.{payload_b64}".encode("ascii")
    digest = hmac.new(signing_key, message, hashlib.sha256).digest()
    return _b64u_encode(digest)


def mint_signed_token(
    secret: str,
    *,
    subject: str = "client",
    scope: str = "api",
    ttl_seconds: int = 86400,
    now: float | None = None,
    owner: str | None = None,
    device_id: str | None = None,
    device_version: int | None = None,
) -> tuple[str, int]:
    """Mint an expiring HMAC-SHA256 signed Bearer token using ``secret``."""
    clean_secret = (secret or "").strip()
    if not clean_secret:
        raise ValueError("Cannot mint token without a non-empty secret.")

    ttl = max(1, int(ttl_seconds))
    iat = int(now if now is not None else time.time())
    exp = iat + ttl
    payload: dict[str, Any] = {
        "sub": subject,
        "scope": scope,
        "iat": iat,
        "exp": exp,
        "jti": secrets.token_hex(8),
    }
    if owner:
        payload["owner"] = str(owner).strip()
    if device_id:
        payload["did"] = str(device_id).strip()
    if device_version is not None:
        payload["dver"] = int(device_version)
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_b64 = _b64u_encode(payload_bytes)
    sig_b64 = _sign_payload(clean_secret, payload_b64)
    return f"{TOKEN_PREFIX}.{payload_b64}.{sig_b64}", ttl


def load_local_bootstrap_secret(key_path: Path | None = None, *, create_if_missing: bool = True) -> str | None:
    """Load (or lazily create) the local host bootstrap secret file for desktop/hub pairing."""
    if key_path is None:
        settings = get_settings()
        rel_or_abs = Path(settings.auth_local_key_path or "data/auth/local_api.key")
        key_path = rel_or_abs if rel_or_abs.is_absolute() else (PROJECT_ROOT / rel_or_abs)

    if key_path.exists():
        try:
            existing = key_path.read_text(encoding="utf-8").strip()
            if len(existing) >= 16:
                return existing
        except OSError as exc:
            logger.warning("Failed reading local API bootstrap key file: %s", exc)

    if not create_if_missing:
        return None

    generated = secrets.token_urlsafe(32)
    try:
        key_path.parent.mkdir(parents=True, exist_ok=True)
        key_path.write_text(generated, encoding="utf-8")
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass
    except OSError as exc:
        logger.warning("Could not persist local API bootstrap key file (using in-memory secret): %s", exc)
    return generated


class APITokenManager:
    """Issues and verifies expiring Bearer tokens and one-time pairing codes."""

    def __init__(self, key_path: Path | None = None) -> None:
        self._key_path = key_path
        self._lock = threading.Lock()
        self._cached_local_secret: str | None = None
        # Maps sha256(code) -> (expires_at_epoch, used, owner_id)
        self._pairing_codes: dict[str, tuple[float, bool, str]] = {}
        self._revoked_jtis: set[str] = set()
        self._revoked_before: float = 0.0

    def _get_configured_static_key(self) -> str:
        env_key = (os.environ.get("HEY_LUCK_API_KEY") or "").strip()
        if env_key:
            return env_key
        try:
            cfg_key = (get_settings().mobile_api_key or "").strip()
            if cfg_key:
                return cfg_key
        except Exception:
            pass
        return ""

    def get_signing_secret(self) -> str:
        """Resolve the active HMAC signing secret (env/config key or local bootstrap key)."""
        static_key = self._get_configured_static_key()
        if static_key:
            return static_key

        with self._lock:
            if not self._cached_local_secret:
                self._cached_local_secret = load_local_bootstrap_secret(self._key_path, create_if_missing=True)
            assert self._cached_local_secret
            return self._cached_local_secret

    def issue_token(
        self,
        *,
        subject: str = "client",
        scope: str = "api",
        ttl_seconds: int | None = None,
        owner: str | None = None,
        device_id: str | None = None,
        device_version: int | None = None,
    ) -> tuple[str, int]:
        """Issue a signed expiring Bearer token."""
        if ttl_seconds is None:
            try:
                ttl_seconds = int(get_settings().auth_token_ttl_seconds)
            except Exception:
                ttl_seconds = 86400
        secret = self.get_signing_secret()
        return mint_signed_token(
            secret,
            subject=subject,
            scope=scope,
            ttl_seconds=ttl_seconds,
            owner=owner,
            device_id=device_id,
            device_version=device_version,
        )

    def verify_token(self, token: str | None, *, now: float | None = None) -> TokenClaims:
        """Verify a signed ``hlk.`` Bearer token or configured static API key."""
        clean = (token or "").strip()
        if not clean:
            raise MissingTokenError("Authentication token is missing.")

        if clean.startswith(f"{TOKEN_PREFIX}."):
            parts = clean.split(".")
            if len(parts) != 3:
                raise InvalidTokenError("Malformed authentication token.")
            _, payload_b64, sig_b64 = parts
            if not payload_b64 or not sig_b64:
                raise InvalidTokenError("Malformed authentication token.")

            secret = self.get_signing_secret()
            expected_sig = _sign_payload(secret, payload_b64)
            if not hmac.compare_digest(sig_b64, expected_sig):
                raise InvalidTokenError("Invalid authentication token signature.")

            try:
                raw_payload = _b64u_decode(payload_b64)
                payload: dict[str, Any] = json.loads(raw_payload.decode("utf-8"))
            except Exception as exc:
                raise InvalidTokenError("Corrupt authentication token payload.") from exc

            subject = str(payload.get("sub") or "").strip()
            scope = str(payload.get("scope") or "api").strip()
            iat = payload.get("iat")
            exp = payload.get("exp")
            jti = str(payload.get("jti") or "").strip()
            raw_owner = payload.get("owner")
            owner = str(raw_owner).strip() if raw_owner else None
            raw_did = payload.get("did")
            device_id = str(raw_did).strip() if raw_did else None
            raw_dver = payload.get("dver")
            device_version = int(raw_dver) if isinstance(raw_dver, int) else None
            if not subject or not isinstance(exp, (int, float)) or not isinstance(iat, (int, float)):
                raise InvalidTokenError("Incomplete authentication token claims.")

            current_ts = float(now if now is not None else time.time())
            if current_ts >= float(exp):
                raise ExpiredTokenError("Authentication token has expired.")

            with self._lock:
                if (jti and jti in self._revoked_jtis) or (self._revoked_before and float(iat) < self._revoked_before):
                    raise InvalidTokenError("Authentication token has been revoked.")

            return TokenClaims(
                subject=subject,
                scope=scope,
                issued_at=int(iat),
                expires_at=int(exp),
                jti=jti,
                owner=owner,
                device_id=device_id,
                device_version=device_version,
            )

        # Static API key check (only when explicitly configured via HEY_LUCK_API_KEY or mobile_api_key)
        static_key = self._get_configured_static_key()
        if static_key and hmac.compare_digest(clean, static_key):
            return TokenClaims(subject="configured-api-key", scope="api", issued_at=0, expires_at=0, owner="local")

        raise InvalidTokenError("Invalid authentication token.")

    def create_pairing_code(
        self,
        ttl_seconds: int | None = None,
        *,
        owner_id: str = "local",
    ) -> tuple[str, int]:
        """Generate a short-lived, single-use pairing code bound to ``owner_id``."""
        if ttl_seconds is None:
            try:
                ttl_seconds = int(get_settings().auth_pairing_ttl_seconds)
            except Exception:
                ttl_seconds = 300
        ttl = max(30, int(ttl_seconds))
        code = secrets.token_urlsafe(12)
        digest = hashlib.sha256(code.encode("utf-8")).hexdigest()
        expires_at = time.time() + ttl
        clean_owner = (owner_id or "local").strip() or "local"

        with self._lock:
            now = time.time()
            self._pairing_codes = {
                k: v for k, v in self._pairing_codes.items() if not v[1] and v[0] > now
            }
            self._pairing_codes[digest] = (expires_at, False, clean_owner)

        return code, ttl

    def consume_pairing_code(self, code: str) -> str:
        """Atomically validate & consume a one-time pairing code, returning its bound ``owner_id``."""
        clean_code = (code or "").strip()
        if not clean_code:
            raise MissingTokenError("Pairing code is required.")

        candidate_digest = hashlib.sha256(clean_code.encode("utf-8")).hexdigest()
        now = time.time()

        with self._lock:
            matched_digest: str | None = None
            matched_entry: tuple[float, bool, str] | None = None
            for digest, entry in self._pairing_codes.items():
                if hmac.compare_digest(digest, candidate_digest):
                    matched_digest = digest
                    matched_entry = entry

            if matched_digest is None or matched_entry is None:
                raise InvalidTokenError("Invalid pairing code.")

            expires_at, used, owner_id = matched_entry
            if used:
                raise InvalidTokenError("Pairing code has already been used.")
            if now >= expires_at:
                del self._pairing_codes[matched_digest]
                raise ExpiredTokenError("Pairing code has expired.")

            self._pairing_codes[matched_digest] = (expires_at, True, owner_id)
            return owner_id

    def exchange_pairing_code(
        self,
        code: str,
        *,
        client_label: str = "mobile",
        device_id: str | None = None,
        device_version: int | None = None,
    ) -> tuple[str, int]:
        """Validate and consume a one-time pairing code, returning a signed Bearer token."""
        owner_id = self.consume_pairing_code(code)
        safe_label = "".join(ch for ch in (client_label or "mobile") if ch.isalnum() or ch in ("-", "_"))[:32] or "mobile"
        return self.issue_token(
            subject=safe_label,
            scope="mobile",
            owner=owner_id,
            device_id=device_id,
            device_version=device_version,
        )

    def clear_pairing_codes(self) -> None:
        """Clear all active pairing codes (used in tests)."""
        with self._lock:
            self._pairing_codes.clear()

    def revoke_token(self, token: str) -> bool:
        """Revoke a specific signed ``hlk.`` token by its ``jti`` claim."""
        claims = self.verify_token(token)
        if not claims.jti:
            return False
        with self._lock:
            self._revoked_jtis.add(claims.jti)
        return True

    def revoke_all_tokens(self) -> None:
        """Invalidate all signed tokens issued before the current timestamp."""
        with self._lock:
            self._revoked_before = time.time() + 1.0


_global_token_manager: APITokenManager | None = None
_token_lock = threading.Lock()


def get_token_manager() -> APITokenManager:
    """Return the global APITokenManager singleton."""
    global _global_token_manager
    with _token_lock:
        if _global_token_manager is None:
            _global_token_manager = APITokenManager()
        return _global_token_manager


def reset_token_manager() -> None:
    """Reset the global APITokenManager singleton (for tests)."""
    global _global_token_manager
    with _token_lock:
        _global_token_manager = None


def _extract_bearer_token(header_value: str | None) -> str | None:
    if not header_value:
        return None
    parts = header_value.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


def _record_auth_failure(component: str, reason: str, client_ip: str = "unknown") -> None:
    try:
        get_security_manager().audit.record_event(
            event_type="API_AUTH_REJECTED",
            component=component,
            action="authenticate",
            status="REJECTED",
            auth_method="BEARER",
            metadata={"reason": reason, "client_ip": client_ip},
        )
    except Exception:
        pass


def validate_device_claims(
    claims: TokenClaims,
    *,
    header_device_id: str | None = None,
) -> None:
    """Validate device registration, revocation, ownership, and credential version server-side."""
    clean_header_did = (header_device_id or "").strip() or None
    if claims.device_id and clean_header_did and clean_header_did != claims.device_id:
        raise InvalidTokenError("Device identity header does not match authenticated device.")

    if not claims.device_id:
        return

    from backend.devices.models import DeviceStatus
    from backend.devices.repository import get_device_registry

    registry = get_device_registry()
    device = registry.get_device(claims.device_id)
    if device is None:
        raise InvalidTokenError("Authenticated device is not registered or has been removed.")
    if device.status == DeviceStatus.REVOKED:
        raise InvalidTokenError("Device access has been revoked.")

    expected_owner = claims.owner or claims.subject
    if device.owner_id != expected_owner:
        raise InvalidTokenError("Device ownership verification failed.")

    if claims.device_version is not None and device.credential_version != claims.device_version:
        raise InvalidTokenError("Device credential has been rotated or revoked.")

    registry.touch_seen_if_needed(claims.device_id)


def require_api_auth(request: Request) -> AuthContext:
    """FastAPI dependency enforcing Bearer-token and device-registry authentication."""
    token = _extract_bearer_token(request.headers.get("Authorization"))
    client_ip = request.client.host if request.client else "unknown"
    header_did = request.headers.get("X-Device-Id")

    try:
        claims = get_token_manager().verify_token(token)
        validate_device_claims(claims, header_device_id=header_did)
    except TokenAuthError as exc:
        _record_auth_failure(request.url.path, str(exc), client_ip=client_ip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    return AuthContext(
        source=AuthSource.API,
        user_id=claims.subject,
        device_authenticated=True,
        metadata={
            "scope": claims.scope,
            "owner": claims.owner or claims.subject,
            "device_id": claims.device_id,
            "device_version": claims.device_version,
            "client_ip": client_ip,
            "jti": claims.jti,
            "raw_token": token,
        },
    )


def extract_ws_credentials(websocket: WebSocket) -> tuple[str | None, str | None]:
    """Extract (token, accepted_subprotocol) from WS headers or query string."""
    # 1. Standard Authorization header (non-browser clients)
    header_token = _extract_bearer_token(websocket.headers.get("Authorization"))
    if header_token:
        return header_token, None

    # 2. Sec-WebSocket-Protocol: e.g. ["hey-luck-v1", "bearer.<token>"]
    raw_protocols = websocket.headers.get("Sec-WebSocket-Protocol") or ""
    if raw_protocols:
        offered = [p.strip() for p in raw_protocols.split(",") if p.strip()]
        selected_proto: str | None = WS_SUBPROTOCOL if WS_SUBPROTOCOL in offered else None
        for proto in offered:
            if proto.lower().startswith(WS_BEARER_PREFIX):
                candidate = proto[len(WS_BEARER_PREFIX):].strip()
                if candidate:
                    # Never echo bearer.<token> back in Sec-WebSocket-Protocol response header
                    return candidate, selected_proto
        if selected_proto:
            # Query param fallback if protocol list didn't carry bearer.<token>
            qp_token = (websocket.query_params.get("token") or "").strip()
            return (qp_token or None), selected_proto

    # 3. Query parameter fallback (?token=...)
    qp_token = (websocket.query_params.get("token") or "").strip()
    return (qp_token or None), None
