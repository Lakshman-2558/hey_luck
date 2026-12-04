"""Provider abstraction interface for train search and live status."""

from __future__ import annotations

from abc import ABC, abstractmethod

from backend.integrations.railway.models import TrainSchedule, TrainStatus


class TrainProviderError(Exception):
    """Raised when an external railway provider request fails."""

    def __init__(self, message: str, status_code: int | None = None, provider: str = "") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.provider = provider


class TrainStatusProvider(ABC):
    """Abstract interface for Indian Railway providers (RapidAPI, Rappid, etc.).

    Decouples core TrainTrackingService and AgentOrchestrator from specific vendors.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Provider display name."""
        ...

    @abstractmethod
    def is_configured(self) -> bool:
        """True if credentials/endpoint requirements are met."""
        ...

    @abstractmethod
    def get_train_search(self, train_number: str) -> TrainSchedule:
        """Search train route, stops, and timetable by train number."""
        ...

    @abstractmethod
    def get_live_status(self, train_number: str, departure_date: str) -> TrainStatus:
        """Fetch and normalize real-time running status for given departure date (YYYYMMDD)."""
        ...
