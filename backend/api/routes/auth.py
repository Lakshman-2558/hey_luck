"""Authentication and pairing routes for desktop and mobile clients."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from backend.devices.models import DeviceType
from backend.devices.repository import get_device_registry, normalize_uuid_device_id
from backend.security import (
    AuthContext,
    TokenAuthError,
    get_security_manager,
    get_token_manager,
    rate_limit_dependency,
    require_api_auth,
    resolve_auth_device_id,
    resolve_session_owner,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

_auth_rate_limit = rate_limit_dependency(
    "auth",
    setting_attr="rate_limit_auth_per_minute",
    default_limit=15,
    window_seconds=60.0,
)


class PairRequest(BaseModel):
    """Exchange a one-time pairing code (or configured PIN) for a signed device-bound Bearer token."""

    pairing_code: str | None = Field(default=None, min_length=4, max_length=128)
    pin: str | None = Field(default=None, min_length=4, max_length=64)
    device_name: str | None = Field(default="mobile", max_length=64)
    device_id: str | None = Field(default=None, max_length=64)
    device_type: str = Field(default="mobile", max_length=32)
    platform_os: str = Field(default="", max_length=64)
    platform_arch: str = Field(default="", max_length=32)
    app_version: str = Field(default="", max_length=32)
    capabilities: list[str] = Field(default_factory=list)


class PairResponse(BaseModel):
    """Issued expiring Bearer token response paired with persistent device identity."""

    token: str
    token_type: str = "Bearer"
    expires_in: int
    device_id: str = ""
    owner_id: str = "local"


class VerifyResponse(BaseModel):
    """Token verification result."""

    authenticated: bool
    subject: str | None = None
    scope: str | None = None
    owner_id: str | None = None
    device_id: str | None = None


@router.post("/pair", response_model=PairResponse, dependencies=[Depends(_auth_rate_limit)])
def pair_device(payload: PairRequest, request: Request) -> PairResponse:
    """Exchange a valid one-time pairing code or configured PIN for a device-bound Bearer token."""
    token_mgr = get_token_manager()
    sec_mgr = get_security_manager()
    client_ip = request.client.host if request.client else "unknown"
    label = (payload.device_name or "mobile").strip() or "mobile"

    if sec_mgr.is_blackout:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Device pairing is blocked in BLACKOUT mode.",
        )

    try:
        candidate_did = normalize_uuid_device_id(payload.device_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    dev_type = DeviceType.normalize(payload.device_type)
    safe_label = "".join(ch for ch in label if ch.isalnum() or ch in ("-", "_"))[:32] or dev_type.value
    registry = get_device_registry()

    if payload.pairing_code:
        try:
            owner_id = token_mgr.consume_pairing_code(payload.pairing_code)
            dev_rec = registry.register_device(
                device_id=candidate_did,
                owner_id=owner_id,
                device_name=label,
                device_type=dev_type,
                platform_os=payload.platform_os,
                platform_arch=payload.platform_arch,
                app_version=payload.app_version,
                capabilities=payload.capabilities,
                mark_online=True,
                allow_reactivate_revoked=True,
            )
            token, ttl = token_mgr.issue_token(
                subject=safe_label,
                scope=dev_type.value if dev_type != DeviceType.OTHER else "mobile",
                owner=owner_id,
                device_id=dev_rec.device_id,
                device_version=dev_rec.credential_version,
            )
            sec_mgr.audit.record_event(
                event_type="DEVICE_PAIRED",
                component="/api/v1/auth/pair",
                action="exchange_pairing_code",
                status="SUCCESS",
                auth_method="PAIRING_CODE",
                metadata={"client_ip": client_ip, "device_id": dev_rec.device_id, "owner_id": owner_id},
            )
            return PairResponse(
                token=token,
                expires_in=ttl,
                device_id=dev_rec.device_id,
                owner_id=owner_id,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        except TokenAuthError as exc:
            sec_mgr.audit.record_event(
                event_type="DEVICE_PAIR_REJECTED",
                component="/api/v1/auth/pair",
                action="exchange_pairing_code",
                status="REJECTED",
                auth_method="PAIRING_CODE",
                metadata={"client_ip": client_ip, "reason": str(exc)},
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=str(exc),
            ) from exc

    if payload.pin:
        locked, retry_after = sec_mgr.authenticator.is_pin_locked()
        if locked:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"PIN verification temporarily locked. Retry after {retry_after}s.",
                headers={"Retry-After": str(retry_after)},
            )
        if sec_mgr.authenticator.is_pin_configured and sec_mgr.authenticator.verify_pin(payload.pin):
            try:
                dev_rec = registry.register_device(
                    device_id=candidate_did,
                    owner_id="local",
                    device_name=label,
                    device_type=dev_type,
                    platform_os=payload.platform_os,
                    platform_arch=payload.platform_arch,
                    app_version=payload.app_version,
                    capabilities=payload.capabilities,
                    mark_online=True,
                    allow_reactivate_revoked=True,
                )
            except PermissionError as exc:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
            token, ttl = token_mgr.issue_token(
                subject=safe_label,
                scope=dev_type.value if dev_type != DeviceType.OTHER else "mobile",
                owner="local",
                device_id=dev_rec.device_id,
                device_version=dev_rec.credential_version,
            )
            sec_mgr.audit.record_event(
                event_type="DEVICE_PAIRED",
                component="/api/v1/auth/pair",
                action="verify_pin",
                status="SUCCESS",
                auth_method="PIN",
                metadata={"client_ip": client_ip, "device_id": dev_rec.device_id},
            )
            return PairResponse(
                token=token,
                expires_in=ttl,
                device_id=dev_rec.device_id,
                owner_id="local",
            )
        sec_mgr.audit.record_event(
            event_type="DEVICE_PAIR_REJECTED",
            component="/api/v1/auth/pair",
            action="verify_pin",
            status="REJECTED",
            auth_method="PIN",
            metadata={"client_ip": client_ip},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid PIN or device PIN not configured.",
        )

    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Provide either pairing_code or pin.",
    )


class DesktopBootstrapRequest(BaseModel):
    """Optional desktop device metadata for loopback-only local UI bootstrap."""

    device_id: str | None = Field(default=None, max_length=64)
    device_name: str | None = Field(default="Hey Luck Desktop", max_length=64)
    platform_os: str = Field(default="Windows", max_length=64)
    platform_arch: str = Field(default="x64", max_length=32)
    app_version: str = Field(default="2.0.0", max_length=32)
    capabilities: list[str] = Field(default_factory=list)


@router.post("/desktop-bootstrap", response_model=PairResponse, dependencies=[Depends(_auth_rate_limit)])
def desktop_bootstrap(
    request: Request,
    payload: DesktopBootstrapRequest | None = None,
) -> PairResponse:
    """Issue a signed desktop Bearer token exclusively to loopback callers (127.0.0.1 / ::1)."""
    client_ip = (request.client.host if request.client else "").strip().lower()
    if client_ip not in ("127.0.0.1", "::1", "localhost"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Desktop bootstrap is restricted to local loopback connections.",
        )

    sec_mgr = get_security_manager()
    if sec_mgr.is_blackout:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Desktop bootstrap is blocked in BLACKOUT mode.",
        )

    token_mgr = get_token_manager()
    req = payload or DesktopBootstrapRequest()
    dev_id = ""
    dev_ver: int | None = None

    if req.device_id:
        try:
            candidate_did = normalize_uuid_device_id(req.device_id)
            rec = get_device_registry().register_device(
                device_id=candidate_did,
                owner_id="local",
                device_name=(req.device_name or "Hey Luck Desktop").strip() or "Hey Luck Desktop",
                device_type=DeviceType.DESKTOP,
                platform_os=req.platform_os,
                platform_arch=req.platform_arch,
                app_version=req.app_version,
                capabilities=req.capabilities,
                mark_online=True,
                allow_reactivate_revoked=True,
            )
            dev_id = rec.device_id
            dev_ver = rec.credential_version
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    token, ttl = token_mgr.issue_token(
        subject="desktop",
        scope="desktop",
        owner="local",
        device_id=dev_id or None,
        device_version=dev_ver,
    )
    sec_mgr.audit.record_event(
        event_type="DESKTOP_BOOTSTRAP",
        component="/api/v1/auth/desktop-bootstrap",
        action="issue_desktop_token",
        status="SUCCESS",
        auth_method="LOOPBACK",
        metadata={"client_ip": client_ip, "device_id": dev_id},
    )
    return PairResponse(
        token=token,
        expires_in=ttl,
        device_id=dev_id,
        owner_id="local",
    )


@router.get("/verify", response_model=VerifyResponse, dependencies=[Depends(_auth_rate_limit)])
def verify_auth_token(auth: AuthContext = Depends(require_api_auth)) -> VerifyResponse:
    """Verify the caller's Bearer token is valid and unexpired."""
    return VerifyResponse(
        authenticated=True,
        subject=auth.user_id,
        scope=str(auth.metadata.get("scope") or "api"),
        owner_id=resolve_session_owner(auth),
        device_id=resolve_auth_device_id(auth),
    )


@router.post("/revoke", dependencies=[Depends(_auth_rate_limit)])
def revoke_auth_token(auth: AuthContext = Depends(require_api_auth)) -> dict[str, bool]:
    """Revoke the caller's current signed Bearer token."""
    raw_token = str(auth.metadata.get("raw_token") or "")
    revoked = get_token_manager().revoke_token(raw_token) if raw_token.startswith("hlk.") else False
    get_security_manager().audit.record_event(
        event_type="TOKEN_REVOKED",
        component="/api/v1/auth/revoke",
        action="revoke_token",
        status="SUCCESS" if revoked else "NOOP",
        auth_method="BEARER",
        metadata={"subject": auth.user_id, "jti": auth.metadata.get("jti", "")},
    )
    return {"revoked": revoked}
