"""Platform types, capabilities, permissions, and sensor data models."""

from __future__ import annotations

from enum import Enum
from typing import Any
from pydantic import BaseModel, Field


class PlatformType(str, Enum):
    """Execution environment or client platform type."""

    DESKTOP = "desktop"
    MOBILE = "mobile"
    HEADLESS = "headless"


class PlatformCapability(str, Enum):
    """Granular capabilities exposed by a platform adapter."""

    # Desktop specific
    DESKTOP_INPUT = "desktop_input"
    DESKTOP_SCREEN = "desktop_screen"
    DESKTOP_OFFICE = "desktop_office"
    WINDOW_MANAGEMENT = "window_management"

    # Audio / Visual
    AUDIO_INPUT = "audio_input"
    AUDIO_OUTPUT = "audio_output"
    CAMERA = "camera"

    # Notification & Storage
    NOTIFICATIONS = "notifications"
    FILE_SYSTEM = "file_system"

    # Mobile specific
    MOBILE_SENSORS = "mobile_sensors"
    MOBILE_CONTACTS = "mobile_contacts"
    MOBILE_PERMISSIONS = "mobile_permissions"


class MobilePermission(str, Enum):
    """Runtime device permissions on mobile platforms."""

    CAMERA = "camera"
    MICROPHONE = "microphone"
    LOCATION = "location"
    CONTACTS = "contacts"
    NOTIFICATIONS = "notifications"


class DeviceInfo(BaseModel):
    """Telemetry and identity details for the client or host platform."""

    platform_type: PlatformType = PlatformType.DESKTOP
    os_name: str = "Windows"
    os_version: str = ""
    device_model: str = "Host Device"
    battery_level: float | None = Field(default=None, ge=0.0, le=1.0)
    is_charging: bool | None = None
    network_type: str = "wifi"
    metadata: dict[str, Any] = Field(default_factory=dict)


class Geolocation(BaseModel):
    """Geographic coordinates and accuracy reported by mobile client."""

    latitude: float
    longitude: float
    accuracy_meters: float | None = None
    altitude: float | None = None
    timestamp: float | None = None


class Contact(BaseModel):
    """Address book contact data retrieved from mobile client."""

    id: str
    name: str
    phone_numbers: list[str] = Field(default_factory=list)
    emails: list[str] = Field(default_factory=list)
    organization: str | None = None
