"""Base abstract interface for system and client notifications."""

from __future__ import annotations

from abc import ABC, abstractmethod


class BaseNotificationPlatform(ABC):
    """Abstract interface for dispatching user-facing notifications."""

    @abstractmethod
    def show_notification(self, title: str, message: str, sound: bool = True) -> bool:
        """Displays a notification via the host OS or connected mobile client."""
        pass
