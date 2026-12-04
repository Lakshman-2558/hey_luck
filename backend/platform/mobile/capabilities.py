"""Mobile capabilities implementation managing location, contacts, and runtime permissions."""

from __future__ import annotations

import threading
from typing import Any
from backend.core.logging import get_logger
from backend.platform.base.mobile import BaseMobileCapabilities
from backend.platform.types import Contact, DeviceInfo, Geolocation, MobilePermission, PlatformType
from backend.security import PrivacyMode, get_security_manager

logger = get_logger(__name__)


class MobileCapabilities(BaseMobileCapabilities):
    """Stores client-reported location, contacts, device status, and permission states."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._device_info = DeviceInfo(platform_type=PlatformType.MOBILE, os_name="Android")
        self._last_location: Geolocation | None = None
        self._contacts_cache: list[Contact] = []
        self._permissions: dict[MobilePermission, bool] = {
            MobilePermission.CAMERA: False,
            MobilePermission.MICROPHONE: False,
            MobilePermission.LOCATION: False,
            MobilePermission.CONTACTS: False,
            MobilePermission.NOTIFICATIONS: False,
        }
        self._permission_request_sink: Any | None = None

    def set_permission_request_sink(self, sink: Any) -> None:
        with self._lock:
            self._permission_request_sink = sink

    def update_device_info(self, info: DeviceInfo) -> None:
        with self._lock:
            self._device_info = info

    def get_device_info(self) -> DeviceInfo:
        with self._lock:
            return self._device_info.model_copy()

    def update_location(self, location: Geolocation) -> None:
        # Check security mode
        sec = get_security_manager()
        if sec.privacy_mode == PrivacyMode.BLACKOUT:
            logger.debug("Mobile location update dropped: BLACKOUT active")
            return
        with self._lock:
            self._last_location = location

    def get_location(self) -> Geolocation | None:
        # Check security mode
        sec = get_security_manager()
        if sec.privacy_mode == PrivacyMode.BLACKOUT:
            return None
        with self._lock:
            return self._last_location.model_copy() if self._last_location else None

    def update_contacts(self, contacts: list[Contact]) -> None:
        with self._lock:
            self._contacts_cache = list(contacts)

    def search_contacts(self, query: str) -> list[Contact]:
        sec = get_security_manager()
        if sec.privacy_mode == PrivacyMode.BLACKOUT:
            return []
        q = query.strip().lower()
        with self._lock:
            if not q:
                return [c.model_copy() for c in self._contacts_cache]
            matches = []
            for c in self._contacts_cache:
                if (
                    q in c.name.lower()
                    or any(q in p.lower() for p in c.phone_numbers)
                    or any(q in e.lower() for e in c.emails)
                ):
                    matches.append(c.model_copy())
            return matches

    def set_permission_state(self, permission: MobilePermission, granted: bool) -> None:
        with self._lock:
            self._permissions[permission] = granted

    def check_permission(self, permission: MobilePermission) -> bool:
        with self._lock:
            return self._permissions.get(permission, False)

    def request_permission(self, permission: MobilePermission) -> bool:
        """Emits permission prompt event to connected mobile client."""
        with self._lock:
            sink = self._permission_request_sink
        if sink:
            try:
                sink(permission.value)
                return True
            except Exception as exc:
                logger.warning("Failed requesting permission from mobile client: %s", exc)
        return False
