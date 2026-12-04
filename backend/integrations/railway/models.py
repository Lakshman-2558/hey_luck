"""Normalized models for Indian Railway train tracking, status, schedules, and background monitoring."""

from __future__ import annotations

import datetime
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class FreshnessLevel(str, Enum):
    FRESH = "FRESH"
    STALE = "STALE"
    EXPIRED = "EXPIRED"


class ETALabel(str, Enum):
    EXPECTED = "EXPECTED"    # Provider-supplied live ETA
    ESTIMATED = "ESTIMATED"  # Reliably calculated from verified live delay + timetable
    SCHEDULED = "SCHEDULED"  # Timetable arrival only
    UNKNOWN = "UNKNOWN"      # Unavailable


class ConfidenceLevel(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class TrainStatusType(str, Enum):
    RUNNING = "RUNNING"
    NOT_STARTED = "NOT_STARTED"
    COMPLETED = "COMPLETED"
    TERMINATED = "TERMINATED"
    DELAYED = "DELAYED"
    ON_TIME = "ON_TIME"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass
class StationStop:
    """Represents a scheduled stop along a train route."""
    station_code: str
    station_name: str
    arrival_time: str
    departure_time: str
    distance_km: str = "0"
    halt_minutes: int = 0
    day_count: int = 1
    platform: str = ""
    stn_serial_number: int = 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TrainSchedule:
    """Represents search result and full route timetable for a train."""
    train_number: str
    train_name: str
    source: str
    destination: str
    route: list[StationStop] = field(default_factory=list)
    running_days: str = ""
    classes: list[str] = field(default_factory=list)
    retrieved_at: str = field(default_factory=lambda: datetime.datetime.now().isoformat())

    def to_dict(self) -> dict[str, Any]:
        return {
            "train_number": self.train_number,
            "train_name": self.train_name,
            "source": self.source,
            "destination": self.destination,
            "route": [s.to_dict() for s in self.route],
            "running_days": self.running_days,
            "classes": self.classes,
            "retrieved_at": self.retrieved_at,
        }


@dataclass
class LatencyMetrics:
    """Tracks latency across retrieval, normalization, comparison, and tool execution."""
    api_latency_ms: float = 0.0
    normalization_latency_ms: float = 0.0
    comparison_latency_ms: float = 0.0
    tool_execution_ms: float = 0.0
    total_latency_ms: float = 0.0

    def to_dict(self) -> dict[str, float]:
        return asdict(self)


@dataclass
class TrainStatus:
    """Normalized, provider-independent representation of train live status.

    Missing data remains null/None. Never fabricates values or claims GPS location
    unless explicit coordinates are supplied by provider.
    """
    train_number: str
    train_name: str
    journey_date: str  # YYYYMMDD
    source: str
    destination: str
    current_station: str | None = None
    current_location: str | None = None  # Station/route position description, NOT GPS
    last_reached_station: str | None = None
    last_crossed_station: str | None = None
    current_station_is_scheduled_halt: bool = True
    previous_station: str | None = None
    next_station: str | None = None
    stations_crossed: list[str] = field(default_factory=list)
    stations_remaining: list[str] = field(default_factory=list)
    status: str = TrainStatusType.RUNNING.value
    delay_minutes: int | None = None
    delay_verified: bool = False
    delay_discrepancy_minutes: int | None = None
    scheduled_arrival: str | None = None
    scheduled_departure: str | None = None
    actual_arrival: str | None = None
    actual_departure: str | None = None
    estimated_arrival: str | None = None
    eta_label: str = ETALabel.UNKNOWN.value
    provider: str = "Unknown"
    provider_timestamp: str | None = None
    server_timestamp: str | None = None
    time_of_availability: str | None = None
    retrieved_at: str = field(default_factory=lambda: datetime.datetime.now().isoformat())
    data_age: float = 0.0  # seconds
    freshness: str = FreshnessLevel.FRESH.value
    is_live: bool = False
    is_stale: bool = False
    confidence: str = ConfidenceLevel.MEDIUM.value
    temporal_anomaly: bool = False
    conflict_metadata: dict[str, Any] | None = None
    latency_metrics: LatencyMetrics = field(default_factory=LatencyMetrics)
    raw_data: dict[str, Any] | None = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if self.raw_data is not None:
            # Strip potentially large raw payloads from dictionary export
            data.pop("raw_data", None)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TrainStatus:
        data_copy = dict(data)
        metrics_dict = data_copy.pop("latency_metrics", None)
        metrics = LatencyMetrics(**metrics_dict) if isinstance(metrics_dict, dict) else LatencyMetrics()
        # Filter keys to only those recognized by cls dataclass fields
        from dataclasses import fields
        valid_keys = {f.name for f in fields(cls)}
        filtered = {k: v for k, v in data_copy.items() if k in valid_keys and k != "latency_metrics"}
        return cls(latency_metrics=metrics, **filtered)


@dataclass
class TrainTrackingRecord:
    """Persistent tracking state stored in local database."""
    tracking_id: str
    train_number: str
    journey_date: str
    notification_preferences: dict[str, Any] = field(default_factory=dict)
    last_verified_status: TrainStatus | None = None
    last_check_time: str | None = None
    last_notification_state: dict[str, Any] = field(default_factory=dict)
    active: bool = True
    created_at: str = field(default_factory=lambda: datetime.datetime.now().isoformat())
    updated_at: str = field(default_factory=lambda: datetime.datetime.now().isoformat())

    def to_dict(self) -> dict[str, Any]:
        return {
            "tracking_id": self.tracking_id,
            "train_number": self.train_number,
            "journey_date": self.journey_date,
            "notification_preferences": self.notification_preferences,
            "last_verified_status": self.last_verified_status.to_dict() if self.last_verified_status else None,
            "last_check_time": self.last_check_time,
            "last_notification_state": self.last_notification_state,
            "active": self.active,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }
