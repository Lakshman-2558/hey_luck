"""Pydantic models and enums for Hey Luck device identity & persistent registry."""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class DeviceType(str, Enum):
    """Supported device form factors in Hey Luck."""

    DESKTOP = "desktop"
    MOBILE = "mobile"
    TABLET = "tablet"
    TV = "tv"
    SMARTWATCH = "smartwatch"
    OTHER = "other"

    @classmethod
    def normalize(cls, value: str | None) -> DeviceType:
        clean = (value or "").strip().lower()
        for item in cls:
            if item.value == clean:
                return item
        return cls.OTHER


class DeviceStatus(str, Enum):
    """Authorization/registration lifecycle state of a device."""

    ACTIVE = "active"
    REVOKED = "revoked"


class DeviceRecord(BaseModel):
    """Safe, credential-free representation of a registered user device."""

    device_id: str
    owner_id: str = "local"
    device_name: str
    device_type: DeviceType = DeviceType.OTHER
    platform_os: str = ""
    platform_arch: str = ""
    app_version: str = ""
    status: DeviceStatus = DeviceStatus.ACTIVE
    connection_status: str = "offline"
    is_online: bool = False
    capabilities: list[str] = Field(default_factory=list)
    credential_version: int = 1
    registered_at: str
    last_seen_at: str
    revoked_at: str | None = None
    revoked_reason: str | None = None
    updated_at: str
    metadata: dict[str, Any] = Field(default_factory=dict)
