"""Hey Luck Platform Abstraction Layer."""

from backend.platform.manager import (
    PlatformManager,
    detect_host_platform,
    get_platform_manager,
    reset_platform_manager,
)
from backend.platform.types import (
    Contact,
    DeviceInfo,
    Geolocation,
    MobilePermission,
    PlatformCapability,
    PlatformType,
)

__all__ = [
    "Contact",
    "DeviceInfo",
    "Geolocation",
    "MobilePermission",
    "PlatformCapability",
    "PlatformManager",
    "PlatformType",
    "detect_host_platform",
    "get_platform_manager",
    "reset_platform_manager",
]
