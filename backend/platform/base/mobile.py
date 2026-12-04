"""Base abstract interface for mobile-specific hardware capabilities (sensors, contacts, permissions)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from backend.platform.types import Contact, DeviceInfo, Geolocation, MobilePermission


class BaseMobileCapabilities(ABC):
    """Abstract interface for mobile-specific capabilities."""

    @abstractmethod
    def get_device_info(self) -> DeviceInfo:
        """Returns the connected mobile device status and metadata."""
        pass

    @abstractmethod
    def get_location(self) -> Geolocation | None:
        """Returns latest reported device geolocation."""
        pass

    @abstractmethod
    def search_contacts(self, query: str) -> list[Contact]:
        """Searches address book contacts matching the query name, email, or number."""
        pass

    @abstractmethod
    def check_permission(self, permission: MobilePermission) -> bool:
        """Returns True if the specified runtime permission has been granted."""
        pass

    @abstractmethod
    def request_permission(self, permission: MobilePermission) -> bool:
        """Requests client runtime permission prompt (blocking or asynchronous confirmation)."""
        pass
