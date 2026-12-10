"""Security and privacy control API routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from backend.security import PrivacyMode, get_security_manager, rate_limit_dependency, require_api_auth

router = APIRouter(
    prefix="/api/v1/security",
    tags=["security"],
    dependencies=[
        Depends(require_api_auth),
        Depends(
            rate_limit_dependency(
                "security",
                setting_attr="rate_limit_auth_per_minute",
                default_limit=15,
                window_seconds=60.0,
            )
        ),
    ],
)


class PrivacyModeRequest(BaseModel):
    """Payload to transition system privacy mode."""

    mode: PrivacyMode
    pin: str | None = Field(default=None, min_length=4, max_length=64)


class PrivacyModeResponse(BaseModel):
    """Current active privacy mode."""

    privacy_mode: str


@router.post("/privacy-mode", response_model=PrivacyModeResponse)
def set_privacy_mode(payload: PrivacyModeRequest, request: Request) -> PrivacyModeResponse:
    """Sets system-wide privacy mode (NORMAL, PRIVATE, BLACKOUT).

    Exiting BLACKOUT over the network requires PIN verification (if configured)
    or is restricted to local loopback access when no PIN is configured.
    """
    sec = get_security_manager()
    client_ip = request.client.host if request.client else "unknown"

    if sec.is_blackout and payload.mode != PrivacyMode.BLACKOUT:
        if sec.authenticator.is_pin_configured:
            locked, retry_after = sec.authenticator.is_pin_locked()
            if locked:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"PIN verification locked. Retry after {retry_after}s.",
                    headers={"Retry-After": str(retry_after)},
                )
            if not payload.pin or not sec.authenticator.verify_pin(payload.pin):
                sec.audit.record_event(
                    event_type="BLACKOUT_EXIT_REJECTED",
                    component="/api/v1/security/privacy-mode",
                    action="exit_blackout",
                    status="REJECTED",
                    auth_method="PIN",
                    metadata={"client_ip": client_ip},
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Valid device PIN is required to disable BLACKOUT mode.",
                )
        elif client_ip not in ("127.0.0.1", "::1", "localhost"):
            sec.audit.record_event(
                event_type="BLACKOUT_EXIT_REJECTED",
                component="/api/v1/security/privacy-mode",
                action="exit_blackout",
                status="REJECTED",
                auth_method="LOCAL_ONLY",
                metadata={"client_ip": client_ip},
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Exiting BLACKOUT remotely requires a configured device PIN. Disable BLACKOUT locally on the host.",
            )

    try:
        sec.set_privacy_mode(payload.mode)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed setting privacy mode: {exc}",
        ) from exc

    return PrivacyModeResponse(privacy_mode=sec.privacy_mode.value)
