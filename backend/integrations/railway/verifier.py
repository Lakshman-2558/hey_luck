"""Observable post-condition verifier for train tracking tasks."""

from __future__ import annotations

from typing import Any

from backend.integrations.railway.models import (
    ConfidenceLevel,
    FreshnessLevel,
    TrainSchedule,
    TrainStatus,
    TrainStatusType,
)
from backend.tools.task_verifier import TaskVerificationResult


class TrainTaskVerifier:
    """Provides observable verification routines for Indian Railway queries and tracking."""

    @staticmethod
    def verify_train_search(schedule: TrainSchedule | None, action: str = "train_search") -> TaskVerificationResult:
        """Verifies that the requested train exists with valid stations and timetable."""
        verified = bool(
            schedule
            and schedule.train_number
            and schedule.train_name
            and len(schedule.route) > 0
        )
        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=verified,
            verification_method="train_search_schedule_inspection",
            evidence={
                "train_number": schedule.train_number if schedule else None,
                "train_name": schedule.train_name if schedule else None,
                "route_stops_count": len(schedule.route) if schedule else 0,
                "source": schedule.source if schedule else None,
                "destination": schedule.destination if schedule else None,
            },
        )

    @staticmethod
    def verify_live_status(
        status: TrainStatus | None,
        max_age_seconds: float = 900.0,
        action: str = "train_get_status",
    ) -> TaskVerificationResult:
        """Verifies that live status contains verified observable metrics (not mere HTTP 200)."""
        if not status:
            return TaskVerificationResult(
                action_attempted=action,
                observation_attempted=True,
                verified=False,
                verification_method="train_live_status_inspection",
                evidence={"status": "null_or_empty"},
            )

        has_station = bool(status.current_station or status.current_location)
        is_fresh = status.data_age <= max_age_seconds
        has_confidence = status.confidence in (ConfidenceLevel.HIGH.value, ConfidenceLevel.MEDIUM.value)
        valid_schema = bool(status.train_number and status.source and status.destination)

        verified = has_station and is_fresh and has_confidence and valid_schema

        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=verified,
            verification_method="train_live_status_inspection",
            evidence={
                "train_number": status.train_number,
                "current_station": status.current_station,
                "current_location": status.current_location,
                "data_age_seconds": status.data_age,
                "freshness": status.freshness,
                "is_fresh": is_fresh,
                "confidence": status.confidence,
                "provider": status.provider,
                "provider_timestamp": status.provider_timestamp,
                "delay_minutes": status.delay_minutes,
                "eta": status.estimated_arrival,
                "eta_label": status.eta_label,
            },
        )

    @staticmethod
    def verify_station_transition(
        previous: TrainStatus | None,
        current: TrainStatus,
        action: str = "station_transition_check",
    ) -> TaskVerificationResult:
        """Verifies that a station transition represents valid observable forward progress."""
        if not previous:
            return TaskVerificationResult(
                action_attempted=action,
                observation_attempted=True,
                verified=True,
                verification_method="initial_station_recording",
                evidence={"initial_station": current.current_station},
            )

        changed = previous.current_station != current.current_station
        crossed_more = len(current.stations_crossed) >= len(previous.stations_crossed)
        verified = changed or crossed_more

        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=verified,
            verification_method="station_progression_inspection",
            evidence={
                "previous_station": previous.current_station,
                "current_station": current.current_station,
                "stations_crossed_count": len(current.stations_crossed),
                "progressed": verified,
            },
        )

    @staticmethod
    def verify_destination_reached(
        status: TrainStatus,
        action: str = "destination_reached_check",
    ) -> TaskVerificationResult:
        """Verifies whether the train has legitimately completed its journey."""
        completed = (
            status.status == TrainStatusType.COMPLETED.value
            or (status.destination and status.current_station and status.destination.strip().lower() in status.current_station.strip().lower())
        )
        return TaskVerificationResult(
            action_attempted=action,
            observation_attempted=True,
            verified=completed,
            verification_method="destination_arrival_inspection",
            evidence={
                "destination": status.destination,
                "current_station": status.current_station,
                "completed": completed,
            },
        )
