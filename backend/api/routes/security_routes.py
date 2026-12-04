"""Security and privacy control API routes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from backend.security import PrivacyMode, get_security_manager

router = APIRouter(prefix="/api/v1/security", tags=["security"])


class PrivacyModeRequest(BaseModel):
    """Payload to transition system privacy mode."""

    mode: PrivacyMode


class PrivacyModeResponse(BaseModel):
    """Current active privacy mode."""

    privacy_mode: str


@router.post("/privacy-mode", response_model=PrivacyModeResponse)
def set_privacy_mode(payload: PrivacyModeRequest) -> PrivacyModeResponse:
    """Sets system-wide privacy mode (NORMAL, PRIVATE, BLACKOUT)."""
    sec = get_security_manager()
    try:
        sec.set_privacy_mode(payload.mode)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed setting privacy mode: {exc}",
        ) from exc

    return PrivacyModeResponse(privacy_mode=sec.privacy_mode.value)
