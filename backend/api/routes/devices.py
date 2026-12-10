"""Device Registry, pairing challenge, heartbeat, and revocation routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from backend.core.config import get_settings
from backend.core.logging import get_logger
from backend.core.network import get_wifi_ip
from backend.devices.models import DeviceRecord, DeviceType
from backend.devices.repository import DeviceRevokedError, get_device_registry
from backend.security import (
    AuthContext,
    get_security_manager,
    get_token_manager,
    rate_limit_dependency,
    require_api_auth,
    resolve_auth_device_id,
    resolve_session_owner,
)

logger = get_logger(__name__)

router = APIRouter(
    prefix="/api/v1/devices",
    tags=["devices"],
    dependencies=[
        Depends(require_api_auth),
        Depends(
            rate_limit_dependency(
                "devices",
                setting_attr="rate_limit_mobile_per_minute",
                default_limit=120,
                window_seconds=60.0,
            )
        ),
    ],
)

_pairing_rate_limit = rate_limit_dependency(
    "device-pairing-init",
    setting_attr="rate_limit_auth_per_minute",
    default_limit=15,
    window_seconds=60.0,
)


class DeviceSummaryResponse(BaseModel):
    """Safe public representation of a registered user device (no credentials exposed)."""

    device_id: str
    owner_id: str
    device_name: str
    device_type: str
    platform_os: str = ""
    platform_arch: str = ""
    app_version: str = ""
    status: str
    connection_status: str
    is_online: bool
    is_current_device: bool = False
    capabilities: list[str] = Field(default_factory=list)
    registered_at: str
    last_seen_at: str
    revoked_at: str | None = None
    revoked_reason: str | None = None
    updated_at: str

    @classmethod
    def from_record(
        cls,
        rec: DeviceRecord,
        *,
        current_device_id: str | None = None,
    ) -> DeviceSummaryResponse:
        return cls(
            device_id=rec.device_id,
            owner_id=rec.owner_id,
            device_name=rec.device_name,
            device_type=rec.device_type.value,
            platform_os=rec.platform_os,
            platform_arch=rec.platform_arch,
            app_version=rec.app_version,
            status=rec.status.value,
            connection_status=rec.connection_status,
            is_online=rec.is_online,
            is_current_device=bool(current_device_id and rec.device_id == current_device_id),
            capabilities=list(rec.capabilities),
            registered_at=rec.registered_at,
            last_seen_at=rec.last_seen_at,
            revoked_at=rec.revoked_at,
            revoked_reason=rec.revoked_reason,
            updated_at=rec.updated_at,
        )


class RegisterDeviceRequest(BaseModel):
    """Payload allowing an already-authenticated client to register its persistent device ID."""

    device_id: str | None = Field(default=None, max_length=64)
    device_name: str = Field(default="Hey Luck Device", min_length=1, max_length=64)
    device_type: str = Field(default="other", max_length=32)
    platform_os: str = Field(default="", max_length=64)
    platform_arch: str = Field(default="", max_length=32)
    app_version: str = Field(default="", max_length=32)
    capabilities: list[str] = Field(default_factory=list)


class RegisterDeviceResponse(BaseModel):
    """Registered device record paired with a fresh device-bound Bearer token."""

    device: DeviceSummaryResponse
    token: str
    token_type: str = "Bearer"
    expires_in: int


class UpdateDeviceRequest(BaseModel):
    """Payload to update human-readable device name or metadata."""

    device_name: str | None = Field(default=None, min_length=1, max_length=64)
    device_type: str | None = Field(default=None, max_length=32)
    platform_os: str | None = Field(default=None, max_length=64)
    platform_arch: str | None = Field(default=None, max_length=32)
    app_version: str | None = Field(default=None, max_length=32)
    capabilities: list[str] | None = Field(default=None)


class HeartbeatRequest(BaseModel):
    """Lightweight presence heartbeat from a registered device."""

    connection_status: str = Field(default="online", max_length=16)
    capabilities: list[str] | None = Field(default=None)


class PairingCodeCreateRequest(BaseModel):
    """Optional parameters for generating a short-lived single-use pairing code."""

    ttl_seconds: int | None = Field(default=None, ge=30, le=900)


class PairingCodeCreateResponse(BaseModel):
    """One-time pairing challenge returned to an authenticated user."""

    pairing_code: str
    expires_in: int
    pairing_url: str


class RevokeDeviceRequest(BaseModel):
    """Optional revocation reason."""

    reason: str = Field(default="Revoked by user", max_length=200)


class RemoveDeviceResponse(BaseModel):
    """Confirmation returned after deleting a device record."""

    removed: bool
    device_id: str


def _get_owned_device_or_404(device_id: str, owner_id: str) -> DeviceRecord:
    try:
        rec = get_device_registry().get_device(device_id, owner_id=owner_id)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if rec is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Device '{device_id}' not found.",
        )
    return rec


@router.post("/pairing-code", response_model=PairingCodeCreateResponse, dependencies=[Depends(_pairing_rate_limit)])
def create_device_pairing_code(
    request: Request,
    payload: PairingCodeCreateRequest | None = None,
    auth: AuthContext = Depends(require_api_auth),
) -> PairingCodeCreateResponse:
    """Generate a short-lived one-time pairing code owned by the authenticated caller."""
    sec_mgr = get_security_manager()
    if sec_mgr.is_blackout:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Generating new device pairing codes is blocked in BLACKOUT mode.",
        )

    owner_id = resolve_session_owner(auth)
    ttl_req = payload.ttl_seconds if payload else None
    code, ttl = get_token_manager().create_pairing_code(ttl_seconds=ttl_req, owner_id=owner_id)

    settings = get_settings()
    scheme = request.url.scheme or ("https" if getattr(settings, "hey_luck_ssl", False) else "http")
    port = request.url.port or getattr(settings, "hey_luck_port", 8000) or 8000
    lan_ip = get_wifi_ip()
    host = f"{lan_ip}:{port}" if lan_ip and lan_ip != "127.0.0.1" else (request.headers.get("host") or f"127.0.0.1:{port}")
    pairing_url = f"{scheme}://{host}/mobile?pair={code}"

    sec_mgr.audit.record_event(
        event_type="PAIRING_CODE_CREATED",
        component="/api/v1/devices/pairing-code",
        action="create_pairing_code",
        status="SUCCESS",
        auth_method="BEARER",
        metadata={"owner_id": owner_id, "ttl": ttl, "initiator_device": resolve_auth_device_id(auth)},
    )
    return PairingCodeCreateResponse(pairing_code=code, expires_in=ttl, pairing_url=pairing_url)


@router.post("/register", response_model=RegisterDeviceResponse, status_code=status.HTTP_201_CREATED)
def register_authenticated_device(
    payload: RegisterDeviceRequest,
    auth: AuthContext = Depends(require_api_auth),
) -> RegisterDeviceResponse:
    """Register (or refresh) a persistent device for an already-authenticated caller."""
    sec_mgr = get_security_manager()
    if sec_mgr.is_blackout:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Device registration is blocked in BLACKOUT mode.",
        )

    owner_id = resolve_session_owner(auth)
    caller_device_id = resolve_auth_device_id(auth)
    if caller_device_id and payload.device_id and caller_device_id != payload.device_id.strip():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Device-bound credential cannot register a different device_id.",
        )

    registry = get_device_registry()
    try:
        rec = registry.register_device(
            device_id=payload.device_id,
            owner_id=owner_id,
            device_name=payload.device_name,
            device_type=DeviceType.normalize(payload.device_type),
            platform_os=payload.platform_os,
            platform_arch=payload.platform_arch,
            app_version=payload.app_version,
            capabilities=payload.capabilities,
            mark_online=True,
            allow_reactivate_revoked=False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except DeviceRevokedError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    scope = str(auth.metadata.get("scope") or rec.device_type.value)
    subject = rec.device_name[:32] or rec.device_type.value
    token, ttl = get_token_manager().issue_token(
        subject=subject,
        scope=scope,
        owner=owner_id,
        device_id=rec.device_id,
        device_version=rec.credential_version,
    )
    sec_mgr.audit.record_event(
        event_type="DEVICE_REGISTERED",
        component="/api/v1/devices/register",
        action="register_device",
        status="SUCCESS",
        auth_method="BEARER",
        metadata={"owner_id": owner_id, "device_id": rec.device_id, "device_type": rec.device_type.value},
    )
    return RegisterDeviceResponse(
        device=DeviceSummaryResponse.from_record(rec, current_device_id=rec.device_id),
        token=token,
        expires_in=ttl,
    )


@router.get("", response_model=list[DeviceSummaryResponse])
def list_registered_devices(
    include_revoked: bool = Query(default=True),
    auth: AuthContext = Depends(require_api_auth),
) -> list[DeviceSummaryResponse]:
    """List all devices owned by the authenticated caller."""
    owner_id = resolve_session_owner(auth)
    caller_device_id = resolve_auth_device_id(auth)
    records = get_device_registry().list_devices(owner_id=owner_id, include_revoked=include_revoked)
    return [DeviceSummaryResponse.from_record(r, current_device_id=caller_device_id) for r in records]


@router.get("/{device_id}", response_model=DeviceSummaryResponse)
def get_registered_device(
    device_id: str,
    auth: AuthContext = Depends(require_api_auth),
) -> DeviceSummaryResponse:
    """Retrieve metadata and connection status for a specific owned device."""
    owner_id = resolve_session_owner(auth)
    caller_device_id = resolve_auth_device_id(auth)
    rec = _get_owned_device_or_404(device_id, owner_id)
    return DeviceSummaryResponse.from_record(rec, current_device_id=caller_device_id)


@router.patch("/{device_id}", response_model=DeviceSummaryResponse)
def update_registered_device(
    device_id: str,
    payload: UpdateDeviceRequest,
    auth: AuthContext = Depends(require_api_auth),
) -> DeviceSummaryResponse:
    """Rename or update metadata for an owned registered device."""
    owner_id = resolve_session_owner(auth)
    caller_device_id = resolve_auth_device_id(auth)
    registry = get_device_registry()
    kwargs: dict[str, Any] = {"owner_id": owner_id}
    if payload.device_name is not None:
        kwargs["device_name"] = payload.device_name
    if payload.device_type is not None:
        kwargs["device_type"] = payload.device_type
    if payload.platform_os is not None:
        kwargs["platform_os"] = payload.platform_os
    if payload.platform_arch is not None:
        kwargs["platform_arch"] = payload.platform_arch
    if payload.app_version is not None:
        kwargs["app_version"] = payload.app_version
    if payload.capabilities is not None:
        kwargs["capabilities"] = payload.capabilities

    try:
        rec = registry.update_device(device_id, **kwargs)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Device '{device_id}' not found.")
    return DeviceSummaryResponse.from_record(rec, current_device_id=caller_device_id)


@router.post("/{device_id}/heartbeat", response_model=DeviceSummaryResponse)
def report_device_heartbeat(
    device_id: str,
    payload: HeartbeatRequest | None = None,
    auth: AuthContext = Depends(require_api_auth),
) -> DeviceSummaryResponse:
    """Update presence and last_seen_at for ``device_id`` (anti-spoofing enforced)."""
    owner_id = resolve_session_owner(auth)
    caller_device_id = resolve_auth_device_id(auth)
    if caller_device_id and caller_device_id != device_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot report heartbeat for another device.",
        )

    req = payload or HeartbeatRequest()
    try:
        rec = get_device_registry().heartbeat(
            device_id,
            owner_id=owner_id,
            connection_status=req.connection_status,
            capabilities=req.capabilities,
        )
    except DeviceRevokedError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Device '{device_id}' not found.")
    return DeviceSummaryResponse.from_record(rec, current_device_id=caller_device_id)


@router.post("/{device_id}/rotate-token", response_model=RegisterDeviceResponse)
def rotate_device_token(
    device_id: str,
    auth: AuthContext = Depends(require_api_auth),
) -> RegisterDeviceResponse:
    """Rotate credential version for an owned device, invalidating previously issued tokens."""
    sec_mgr = get_security_manager()
    if sec_mgr.is_blackout:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Token rotation is blocked in BLACKOUT mode.",
        )

    owner_id = resolve_session_owner(auth)
    caller_device_id = resolve_auth_device_id(auth)
    if caller_device_id and caller_device_id != device_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="A device cannot rotate credentials belonging to a different device.",
        )

    try:
        rec = get_device_registry().rotate_credentials(device_id, owner_id=owner_id)
    except DeviceRevokedError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Device '{device_id}' not found.")

    scope = str(auth.metadata.get("scope") or rec.device_type.value)
    token, ttl = get_token_manager().issue_token(
        subject=rec.device_name[:32] or rec.device_type.value,
        scope=scope,
        owner=owner_id,
        device_id=rec.device_id,
        device_version=rec.credential_version,
    )
    sec_mgr.audit.record_event(
        event_type="DEVICE_CREDENTIAL_ROTATED",
        component=f"/api/v1/devices/{device_id}/rotate-token",
        action="rotate_token",
        status="SUCCESS",
        auth_method="BEARER",
        metadata={"owner_id": owner_id, "device_id": rec.device_id, "credential_version": rec.credential_version},
    )
    return RegisterDeviceResponse(
        device=DeviceSummaryResponse.from_record(rec, current_device_id=caller_device_id or rec.device_id),
        token=token,
        expires_in=ttl,
    )


@router.post("/{device_id}/revoke", response_model=DeviceSummaryResponse)
def revoke_registered_device(
    device_id: str,
    payload: RevokeDeviceRequest | None = None,
    auth: AuthContext = Depends(require_api_auth),
) -> DeviceSummaryResponse:
    """Revoke access for ``device_id`` immediately across future HTTP & WebSocket calls."""
    owner_id = resolve_session_owner(auth)
    caller_device_id = resolve_auth_device_id(auth)
    reason = payload.reason if payload else "Revoked by user"
    try:
        rec = get_device_registry().revoke_device(device_id, owner_id=owner_id, reason=reason)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Device '{device_id}' not found.")

    get_security_manager().audit.record_event(
        event_type="DEVICE_REVOKED",
        component=f"/api/v1/devices/{device_id}/revoke",
        action="revoke_device",
        status="SUCCESS",
        auth_method="BEARER",
        metadata={"owner_id": owner_id, "device_id": rec.device_id, "reason": reason},
    )
    return DeviceSummaryResponse.from_record(rec, current_device_id=caller_device_id)


@router.delete("/{device_id}", response_model=RemoveDeviceResponse)
def remove_registered_device(
    device_id: str,
    auth: AuthContext = Depends(require_api_auth),
) -> RemoveDeviceResponse:
    """Permanently remove a device from the registry (shared sessions stay intact)."""
    owner_id = resolve_session_owner(auth)
    try:
        removed = get_device_registry().remove_device(device_id, owner_id=owner_id)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if not removed:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Device '{device_id}' not found.")

    get_security_manager().audit.record_event(
        event_type="DEVICE_REMOVED",
        component=f"/api/v1/devices/{device_id}",
        action="remove_device",
        status="SUCCESS",
        auth_method="BEARER",
        metadata={"owner_id": owner_id, "device_id": device_id},
    )
    return RemoveDeviceResponse(removed=True, device_id=device_id)
