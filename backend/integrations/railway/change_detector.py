"""Change detection engine for real-time train tracking events."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from backend.core.logging import get_logger
from backend.integrations.railway.models import FreshnessLevel, TrainStatus, TrainStatusType

logger = get_logger(__name__)


class TrainEventType(str, Enum):
    STATION_REACHED = "STATION_REACHED"
    STATION_CROSSED = "STATION_CROSSED"
    NEXT_STATION_CHANGED = "NEXT_STATION_CHANGED"
    DELAY_INCREASED = "DELAY_INCREASED"
    DELAY_DECREASED = "DELAY_DECREASED"
    SIGNIFICANT_DELAY = "SIGNIFICANT_DELAY"
    TRAIN_MOVING = "TRAIN_MOVING"
    TRAIN_STOPPED = "TRAIN_STOPPED"
    ETA_CHANGED = "ETA_CHANGED"
    DESTINATION_REACHED = "DESTINATION_REACHED"
    DATA_STALE = "DATA_STALE"
    DATA_UNAVAILABLE = "DATA_UNAVAILABLE"


@dataclass
class TrainChangeEvent:
    """Represents a discrete, observable railway progress change."""
    event_type: TrainEventType
    description: str
    train_number: str
    details: dict[str, Any] = field(default_factory=dict)


class TrainChangeDetector:
    """Detects observable state transitions between successive verified TrainStatus checks."""

    @staticmethod
    def detect_changes(
        previous: TrainStatus | None,
        current: TrainStatus,
        last_notification_state: dict[str, Any] | None = None,
        notification_preferences: dict[str, Any] | None = None,
    ) -> tuple[list[TrainChangeEvent], dict[str, Any]]:
        """Compares previous and current verified status, filtering out duplicate events.

        Returns (list_of_new_events, updated_notification_state).
        """
        events: list[TrainChangeEvent] = []
        state = dict(last_notification_state or {})
        prefs = dict(notification_preferences or {})

        notified_stations = set(state.get("notified_stations", []))
        last_delay = state.get("last_delay_minutes")
        last_eta = state.get("last_eta")
        last_stale_alert = state.get("stale_alerted", False)
        dest_alerted = state.get("dest_alerted", False)

        filter_stations = set(s.strip().lower() for s in prefs.get("stations_to_notify", []))
        notify_all_crossings = prefs.get("notify_crossings", True)
        notify_delay_changes = prefs.get("notify_on_delay", True)

        train_no = current.train_number

        # 1. Destination Reached Check
        if not dest_alerted:
            is_at_dest = (
                current.status == TrainStatusType.COMPLETED.value
                or (current.destination and current.current_station and current.destination.strip().lower() in current.current_station.strip().lower())
                or (len(current.stations_remaining) == 0 and len(current.stations_crossed) > 0)
            )
            if is_at_dest:
                events.append(
                    TrainChangeEvent(
                        event_type=TrainEventType.DESTINATION_REACHED,
                        description=f"Train {train_no} has reached its destination: {current.destination}.",
                        train_number=train_no,
                        details={"destination": current.destination, "arrival_time": current.actual_arrival},
                    )
                )
                state["dest_alerted"] = True
                return events, state

        # 2. Station Crossing & Station Reached
        if current.current_station:
            curr_st = current.current_station.strip()
            curr_st_key = curr_st.lower()

            if curr_st_key not in notified_stations:
                is_important = not filter_stations or any(fs in curr_st_key for fs in filter_stations)
                if notify_all_crossings or is_important:
                    events.append(
                        TrainChangeEvent(
                            event_type=TrainEventType.STATION_CROSSED,
                            description=f"Train {train_no} has crossed {curr_st}.",
                            train_number=train_no,
                            details={
                                "station": curr_st,
                                "next_station": current.next_station,
                                "delay_minutes": current.delay_minutes,
                                "estimated_arrival": current.estimated_arrival,
                            },
                        )
                    )
                notified_stations.add(curr_st_key)
                state["notified_stations"] = list(notified_stations)

        # 3. Next Station Changed (suppress if station crossing already occurred in this cycle)
        if not any(e.event_type == TrainEventType.STATION_CROSSED for e in events):
            if previous and previous.next_station and current.next_station:
                if previous.next_station.strip().lower() != current.next_station.strip().lower():
                    events.append(
                        TrainChangeEvent(
                            event_type=TrainEventType.NEXT_STATION_CHANGED,
                            description=f"Train {train_no} next station is now {current.next_station}.",
                            train_number=train_no,
                            details={"previous_next": previous.next_station, "current_next": current.next_station},
                        )
                    )

        # 4. Delay Changes
        curr_delay = current.delay_minutes
        if notify_delay_changes and curr_delay is not None:
            if last_delay is not None:
                delay_diff = curr_delay - last_delay
                if delay_diff >= 10:
                    events.append(
                        TrainChangeEvent(
                            event_type=TrainEventType.SIGNIFICANT_DELAY,
                            description=f"Train {train_no} delay increased by {delay_diff} mins (now {curr_delay} mins late).",
                            train_number=train_no,
                            details={"previous_delay": last_delay, "current_delay": curr_delay, "increase": delay_diff},
                        )
                    )
                elif delay_diff > 0:
                    events.append(
                        TrainChangeEvent(
                            event_type=TrainEventType.DELAY_INCREASED,
                            description=f"Train {train_no} delay increased to {curr_delay} mins.",
                            train_number=train_no,
                            details={"previous_delay": last_delay, "current_delay": curr_delay},
                        )
                    )
                elif delay_diff <= -5:
                    events.append(
                        TrainChangeEvent(
                            event_type=TrainEventType.DELAY_DECREASED,
                            description=f"Train {train_no} delay decreased to {curr_delay} mins.",
                            train_number=train_no,
                            details={"previous_delay": last_delay, "current_delay": curr_delay},
                        )
                    )
            state["last_delay_minutes"] = curr_delay

        # 5. ETA Changes
        curr_eta = current.estimated_arrival
        if curr_eta and last_eta and curr_eta != last_eta:
            events.append(
                TrainChangeEvent(
                    event_type=TrainEventType.ETA_CHANGED,
                    description=f"Train {train_no} expected destination arrival updated to {curr_eta}.",
                    train_number=train_no,
                    details={"previous_eta": last_eta, "current_eta": curr_eta},
                )
            )
        if curr_eta:
            state["last_eta"] = curr_eta

        # 6. Freshness / Stale Data Alert
        if current.freshness in (FreshnessLevel.STALE.value, FreshnessLevel.EXPIRED.value) and not last_stale_alert:
            age_mins = int(current.data_age / 60)
            events.append(
                TrainChangeEvent(
                    event_type=TrainEventType.DATA_STALE,
                    description=f"Live railway data is currently stale. Last verified update was {age_mins} minutes ago.",
                    train_number=train_no,
                    details={"data_age_seconds": current.data_age, "freshness": current.freshness},
                )
            )
            state["stale_alerted"] = True
        elif current.freshness == FreshnessLevel.FRESH.value and last_stale_alert:
            # Stale condition cleared
            state["stale_alerted"] = False

        return events, state
