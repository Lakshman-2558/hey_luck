"""Platform status API route."""

from __future__ import annotations

from typing import Any
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from backend.platform.manager import get_platform_manager
from backend.platform.types import PlatformType
from backend.security import get_security_manager, rate_limit_dependency, require_api_auth

router = APIRouter(
    prefix="/api/v1/platform",
    tags=["platform"],
    dependencies=[
        Depends(require_api_auth),
        Depends(
            rate_limit_dependency(
                "platform",
                setting_attr="rate_limit_mobile_per_minute",
                default_limit=120,
                window_seconds=60.0,
            )
        ),
    ],
)


class PlatformStatusResponse(BaseModel):
    """Safe public platform status and capability descriptor."""

    platform: str
    capabilities: list[str] = Field(default_factory=list)
    privacy_mode: str
    device_info: dict[str, Any] = Field(default_factory=dict)


@router.get("/status", response_model=PlatformStatusResponse)
def get_platform_status() -> PlatformStatusResponse:
    """Returns current runtime platform type, available capabilities, and privacy mode."""
    pm = get_platform_manager()
    sec = get_security_manager()

    dev_info: dict[str, Any] = {}
    if pm.platform_type == PlatformType.MOBILE and pm.get_mobile_capabilities():
        dev_info = pm.get_mobile_capabilities().get_device_info().model_dump()
    else:
        dev_info = {
            "platform_type": pm.platform_type.value,
            "os_name": "Windows",
        }

    return PlatformStatusResponse(
        platform=pm.platform_type.value,
        capabilities=[c.value for c in pm.capabilities],
        privacy_mode=sec.privacy_mode.value,
        device_info=dev_info,
    )
