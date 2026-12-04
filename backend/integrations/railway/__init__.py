"""Indian Railway subsystem for Hey Luck."""

from backend.integrations.railway.change_detector import TrainChangeDetector, TrainChangeEvent, TrainEventType
from backend.integrations.railway.comparison import ProviderComparator
from backend.integrations.railway.models import (
    ConfidenceLevel,
    ETALabel,
    FreshnessLevel,
    LatencyMetrics,
    StationStop,
    TrainSchedule,
    TrainStatus,
    TrainStatusType,
    TrainTrackingRecord,
)
from backend.integrations.railway.provider import TrainProviderError, TrainStatusProvider
from backend.integrations.railway.rapidapi_provider import RapidAPIIndianRailwayProvider
from backend.integrations.railway.rappid_provider import RappidProvider
from backend.integrations.railway.service import TrainTrackingService, normalize_departure_date
from backend.integrations.railway.verifier import TrainTaskVerifier

__all__ = [
    "TrainStatusProvider",
    "TrainProviderError",
    "RapidAPIIndianRailwayProvider",
    "RappidProvider",
    "ProviderComparator",
    "TrainChangeDetector",
    "TrainChangeEvent",
    "TrainEventType",
    "TrainTaskVerifier",
    "TrainTrackingService",
    "TrainStatus",
    "TrainSchedule",
    "StationStop",
    "TrainTrackingRecord",
    "FreshnessLevel",
    "ETALabel",
    "ConfidenceLevel",
    "TrainStatusType",
    "LatencyMetrics",
    "normalize_departure_date",
]
