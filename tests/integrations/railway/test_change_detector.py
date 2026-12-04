"""Unit tests for TrainChangeDetector discrete event detection and duplicate prevention."""

import unittest

from backend.integrations.railway.change_detector import TrainChangeDetector, TrainEventType
from backend.integrations.railway.models import FreshnessLevel, TrainStatus, TrainStatusType


def create_status(
    station: str = "Vijayawada Jn",
    next_station: str = "Eluru",
    delay: int = 10,
    eta: str = "16:40",
    status_type: str = TrainStatusType.RUNNING.value,
    freshness: str = FreshnessLevel.FRESH.value,
    age: float = 30.0,
) -> TrainStatus:
    return TrainStatus(
        train_number="17239",
        train_name="Simhadri Express",
        journey_date="20260913",
        source="Guntur Jn",
        destination="Visakhapatnam",
        current_station=station,
        next_station=next_station,
        delay_minutes=delay,
        estimated_arrival=eta,
        status=status_type,
        freshness=freshness,
        data_age=age,
        stations_crossed=["Guntur Jn", station],
        stations_remaining=[next_station, "Visakhapatnam"],
    )


class TestTrainChangeDetector(unittest.TestCase):
    def test_station_crossed_and_duplicate_prevention(self):
        st1 = create_status(station="Vijayawada Jn")
        events1, state1 = TrainChangeDetector.detect_changes(None, st1, last_notification_state={})
        self.assertTrue(any(e.event_type == TrainEventType.STATION_CROSSED for e in events1))
        self.assertIn("vijayawada jn", state1["notified_stations"])

        # Second poll at same station -> should NOT alert station crossed again
        events2, state2 = TrainChangeDetector.detect_changes(st1, st1, last_notification_state=state1)
        crossing_events = [e for e in events2 if e.event_type == TrainEventType.STATION_CROSSED]
        self.assertEqual(len(crossing_events), 0)

        # Move to next station: Eluru
        st2 = create_status(station="Eluru", next_station="Tadepalligudem")
        events3, state3 = TrainChangeDetector.detect_changes(st1, st2, last_notification_state=state2)
        self.assertTrue(any(e.event_type == TrainEventType.STATION_CROSSED and "Eluru" in e.description for e in events3))
        self.assertIn("eluru", state3["notified_stations"])

    def test_delay_increase_and_significant_delay(self):
        st1 = create_status(delay=5)
        _, state1 = TrainChangeDetector.detect_changes(None, st1, last_notification_state={})

        # Delay increases by 15 mins (5 -> 20) -> SIGNIFICANT_DELAY
        st2 = create_status(delay=20)
        events, state2 = TrainChangeDetector.detect_changes(st1, st2, last_notification_state=state1)
        self.assertTrue(any(e.event_type == TrainEventType.SIGNIFICANT_DELAY for e in events))

    def test_destination_reached(self):
        st_dest = create_status(
            station="Visakhapatnam",
            next_station=None,
            status_type=TrainStatusType.COMPLETED.value,
        )
        st_dest.stations_remaining = []
        events, state = TrainChangeDetector.detect_changes(None, st_dest, last_notification_state={})
        self.assertTrue(any(e.event_type == TrainEventType.DESTINATION_REACHED for e in events))
        self.assertTrue(state.get("dest_alerted"))

        # Next check should not re-alert destination
        events2, _ = TrainChangeDetector.detect_changes(st_dest, st_dest, last_notification_state=state)
        self.assertFalse(any(e.event_type == TrainEventType.DESTINATION_REACHED for e in events2))

    def test_stale_alert(self):
        st_stale = create_status(freshness=FreshnessLevel.STALE.value, age=1800.0)
        events, state = TrainChangeDetector.detect_changes(None, st_stale, last_notification_state={})
        self.assertTrue(any(e.event_type == TrainEventType.DATA_STALE for e in events))
        self.assertTrue(state.get("stale_alerted"))

        # Re-polling stale does not duplicate alert
        events2, state2 = TrainChangeDetector.detect_changes(st_stale, st_stale, last_notification_state=state)
        self.assertFalse(any(e.event_type == TrainEventType.DATA_STALE for e in events2))
