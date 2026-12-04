"""Health check route — liveness probe for local, Wi-Fi mobile, and future deployment."""

from __future__ import annotations

from typing import Any
from fastapi import APIRouter

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict[str, str]:
    """Return a simple status payload used by launchers and load balancers."""
    return {"status": "ok", "service": "hey-luck-backend"}


@router.get("/api/v1/health")
def api_health() -> dict[str, Any]:
    """Detailed health and readiness status for mobile clients."""
    try:
        from backend.security import get_security_manager
        sec = get_security_manager()
        privacy_mode = sec.privacy_mode.value
    except Exception:
        privacy_mode = "NORMAL"

    try:
        from backend.platform.manager import get_platform_manager
        pm = get_platform_manager()
        platform_name = pm.platform_type.value
    except Exception:
        platform_name = "desktop"

    return {
        "status": "ok",
        "service": "hey-luck-backend",
        "privacy_mode": privacy_mode,
        "platform": platform_name,
    }
