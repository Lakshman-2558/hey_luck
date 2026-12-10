"""Device identity, persistent registry, and presence package."""

from backend.devices.identity import LocalDeviceIdentity, load_or_create_desktop_identity, save_desktop_identity
from backend.devices.models import DeviceRecord, DeviceStatus, DeviceType
from backend.devices.repository import (
    DeviceRegistryRepository,
    DeviceRevokedError,
    get_device_registry,
    normalize_uuid_device_id,
    reset_device_registry,
)

__all__ = [
    "DeviceRecord",
    "DeviceRegistryRepository",
    "DeviceRevokedError",
    "DeviceStatus",
    "DeviceType",
    "LocalDeviceIdentity",
    "get_device_registry",
    "load_or_create_desktop_identity",
    "normalize_uuid_device_id",
    "reset_device_registry",
    "save_desktop_identity",
]
