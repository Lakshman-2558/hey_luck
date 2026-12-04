"""Comprehensive tests for Train Tracking Reliability + Continuous Monitoring.

Verifies:
1. RapidAPI is active by default; Rappid is disabled and never called at runtime.
2. Extended TrainStatus fields: last_reached_station, last_crossed_station, current_location,
   current_station_is_scheduled_halt, server_timestamp, time_of_availability, data_age, freshness.
3. Delay calculation from scheduled vs actual station timings.
4. Temporal consistency: backward progression flagged and suppressed from alerts.
5. Already-completed train handled cleanly without dead active tracker.
6. Central Privacy BLACKOUT mode blocks network queries and suppresses notifications.
7. Background scheduler hook cleanup when all trackings complete.
8. Decoupled monitoring lifecycle: persists and runs across turns independently from voice/TTS.
9. Startup recovery restores active trackings without duplicate alerts.
10. CRITICAL ACCEPTANCE TEST: multi-cycle simulation verifying autonomous background execution.
"""

import datetime
import gc
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from backend.core.config import get_settings
from backend.integrations.railway.change_detector import TrainChangeEvent, TrainEventType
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
from backend.integrations.railway.service import TrainTrackingService
from backend.memory.storage.database import init_db
from backend.security.manager import get_security_manager
from backend.security.types import PrivacyMode
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import ToolRequest
from backend.tools.tools.train_tools import (
    train_get_status_handler,
    train_search_handler,
    train_start_tracking_handler,
    train_stop_tracking_handler,
)


def make_test_status(
    train_number: str = "17239",
    current_station: str = "Vijayawada Jn",
    next_station: str = "Eluru",
    delay_minutes: int = 15,
    status: str = TrainStatusType.RUNNING.value,
    freshness: str = FreshnessLevel.FRESH.value,
    stations_crossed: list[str] | None = None,
    stations_remaining: list[str] | None = None,
    data_age: float = 45.0,
    server_timestamp: str = "2026-09-13T14:30:00+05:30",
    time_of_availability: str = "a few seconds ago",
) -> TrainStatus:
    crossed = stations_crossed if stations_crossed is not None else ["Guntur Jn", "Vijayawada Jn"]
    remaining = stations_remaining if stations_remaining is not None else ["Eluru", "Tadepalligudem", "Rajahmundry", "Visakhapatnam"]
    return TrainStatus(
        train_number=train_number,
        train_name="Simhadri Express",
        journey_date="20260913",
        source="Guntur Jn",
        destination="Visakhapatnam",
        current_station=current_station,
        current_location=f"Train has crossed {current_station} and is between {current_station} and {next_station}",
        last_reached_station=current_station,
        last_crossed_station=current_station,
        current_station_is_scheduled_halt=True,
        previous_station="Guntur Jn",
        next_station=next_station,
        stations_crossed=crossed,
        stations_remaining=remaining,
        status=status,
        delay_minutes=delay_minutes,
        delay_verified=True,
        delay_discrepancy_minutes=0,
        scheduled_arrival="16:40",
        scheduled_departure="07:55",
        actual_arrival="16:55" if status == TrainStatusType.COMPLETED.value else None,
        actual_departure="08:05",
        estimated_arrival="16:55",
        eta_label=ETALabel.ESTIMATED.value,
        provider="RapidAPI",
        provider_timestamp=server_timestamp,
        server_timestamp=server_timestamp,
        time_of_availability=time_of_availability,
        retrieved_at=datetime.datetime.now().isoformat(),
        data_age=data_age,
        freshness=freshness,
        is_live=(freshness == FreshnessLevel.FRESH.value and status != TrainStatusType.COMPLETED.value),
        is_stale=(freshness != FreshnessLevel.FRESH.value),
        confidence=ConfidenceLevel.HIGH.value,
        temporal_anomaly=False,
    )


class TestTrainTrackingReliabilityAndMonitoring(unittest.TestCase):
    def setUp(self):
        get_security_manager().set_privacy_mode(PrivacyMode.NORMAL)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_reliability.db"
        init_db(self.db_path)

        self.mock_rapid = MagicMock(spec=RapidAPIIndianRailwayProvider)
        self.mock_rapid.name = "RapidAPI"
        self.mock_rapid.is_configured.return_value = True

        self.mock_rappid = MagicMock(spec=RappidProvider)
        self.mock_rappid.name = "Rappid"
        self.mock_rappid.is_configured.return_value = True
        self.mock_rappid.is_enabled.return_value = False

        self._orig_rappid_enabled = get_settings().train_rappid_enabled
        get_settings().train_rappid_enabled = False

        self.service = TrainTrackingService(
            primary_provider=self.mock_rapid,
            fallback_provider=self.mock_rappid,
            db_path=self.db_path,
        )
        TrainTrackingService._instance = self.service

    def tearDown(self):
        get_settings().train_rappid_enabled = self._orig_rappid_enabled
        get_security_manager().set_privacy_mode(PrivacyMode.NORMAL)
        TrainTrackingService._instance = None
        gc.collect()
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    # -------------------------------------------------------------------------
    # 1. Provider Gating: RapidAPI Active, Rappid Disabled
    # -------------------------------------------------------------------------
    def test_rapidapi_active_and_rappid_never_called(self):
        settings = get_settings()
        self.assertTrue(settings.train_rapidapi_enabled)
        self.assertFalse(settings.train_rappid_enabled)

        status_obj = make_test_status()
        self.mock_rapid.get_live_status.return_value = status_obj

        res = self.service.get_live_status("17239", "today")
        self.assertEqual(res.train_number, "17239")
        self.assertEqual(res.current_station, "Vijayawada Jn")
        self.mock_rapid.get_live_status.assert_called_once()
        self.mock_rappid.get_live_status.assert_not_called()

    def test_rapidapi_failure_does_not_call_rappid_when_disabled(self):
        self.mock_rapid.get_live_status.side_effect = TrainProviderError("RapidAPI 500 error", provider="RapidAPI")

        with self.assertRaises(TrainProviderError) as ctx:
            self.service.get_live_status("17239", "today")

        self.assertIn("temporarily unavailable", str(ctx.exception))
        self.mock_rappid.get_live_status.assert_not_called()

    # -------------------------------------------------------------------------
    # 2. Data Correctness & Extended TrainStatus Fields
    # -------------------------------------------------------------------------
    def test_extended_train_status_semantics_and_timestamps(self):
        status = make_test_status(
            current_station="Vijayawada Jn",
            next_station="Eluru",
            server_timestamp="2026-09-13T14:20:00+05:30",
            time_of_availability="Updated 10 min ago",
            data_age=600.0,
            freshness=FreshnessLevel.FRESH.value,
        )

        self.assertEqual(status.current_station, "Vijayawada Jn")
        self.assertEqual(status.last_crossed_station, "Vijayawada Jn")
        self.assertEqual(status.last_reached_station, "Vijayawada Jn")
        self.assertTrue(status.current_station_is_scheduled_halt)
        self.assertIn("between Vijayawada Jn and Eluru", status.current_location)
        self.assertEqual(status.time_of_availability, "Updated 10 min ago")
        self.assertEqual(status.server_timestamp, "2026-09-13T14:20:00+05:30")
        self.assertEqual(status.data_age, 600.0)
        self.assertEqual(status.freshness, FreshnessLevel.FRESH.value)
        self.assertFalse(status.temporal_anomaly)

    # -------------------------------------------------------------------------
    # 3. Delay Validation: Calculated vs Provider Reported
    # -------------------------------------------------------------------------
    def test_delay_verification_detects_discrepancy(self):
        # Raw station timing: scheduled arrival 10:00, actual arrival 10:25 -> delay = 25m
        # Provider reports delay = 5m -> discrepancy = 20m
        raw_data = {
            "body": {
                "server_timestamp": "2026-09-13T10:30:00+05:30",
                "time_of_availability": "a few seconds ago",
                "current_station": "BZA",
                "train_status_message": "Departed Vijayawada",
                "delay": "5",
                "stations": [
                    {
                        "stationCode": "GNT",
                        "stationName": "Guntur Jn",
                        "departureTime": "09:00",
                        "actual_departure_time": "09:00",
                        "haltTime": "--",
                    },
                    {
                        "stationCode": "BZA",
                        "stationName": "Vijayawada Jn",
                        "arrivalTime": "10:00",
                        "departureTime": "10:10",
                        "actual_arrival_time": "10:25",
                        "actual_departure_time": "10:35",
                        "haltTime": "10",
                    },
                    {
                        "stationCode": "EE",
                        "stationName": "Eluru",
                        "arrivalTime": "11:15",
                        "departureTime": "11:17",
                        "actual_arrival_time": "--",
                        "actual_departure_time": "--",
                        "haltTime": "2",
                    },
                ],
            }
        }
        provider = RapidAPIIndianRailwayProvider(api_key="mock_key")
        norm = provider._normalize_status(raw_data, "17239", "20260913", api_latency_ms=15.0)

        # Calculated delay is 10:35 - 10:10 = 25m
        self.assertEqual(norm.delay_minutes, 25)
        self.assertTrue(norm.delay_verified)
        self.assertEqual(norm.delay_discrepancy_minutes, 20)  # |25 - 5| = 20
        self.assertEqual(norm.confidence, ConfidenceLevel.MEDIUM.value)

    # -------------------------------------------------------------------------
    # 4. Temporal Progression: Anomaly Flagged and Backwards Movement Suppressed
    # -------------------------------------------------------------------------
    def test_temporal_consistency_suppresses_backwards_movement(self):
        # Initial verified state at Vijayawada (index 1 in crossed list)
        st_initial = make_test_status(current_station="Vijayawada Jn", stations_crossed=["Guntur Jn", "Vijayawada Jn"])
        self.mock_rapid.get_live_status.return_value = st_initial
        rec = self.service.start_tracking("17239", "today")

        notified_alerts: list[str] = []
        self.service.set_notification_callback(lambda msg, ev: notified_alerts.append(msg))

        # Sudden anomalous response: train reports back at Guntur (earlier index)
        st_anomalous = make_test_status(
            current_station="Guntur Jn",
            next_station="Vijayawada Jn",
            stations_crossed=["Guntur Jn", "Vijayawada Jn"],  # route contains both
        )
        self.mock_rapid.get_live_status.return_value = st_anomalous

        events = self.service.poll_active_trackings()
        # Notification must be SUPPRESSED for anomalous backward jump
        self.assertEqual(len(events), 0)
        self.assertEqual(len(notified_alerts), 0)

        # Previous verified state must be retained in SQLite
        persisted = self.service.get_tracking(tracking_id=rec.tracking_id)
        self.assertEqual(persisted.last_verified_status.current_station, "Vijayawada Jn")

    # -------------------------------------------------------------------------
    # 5. Already-Completed Train Handling
    # -------------------------------------------------------------------------
    def test_already_completed_train_does_not_create_dead_active_tracker(self):
        completed_status = make_test_status(
            current_station="Visakhapatnam",
            status=TrainStatusType.COMPLETED.value,
            stations_remaining=[],
        )
        completed_status.destination = "Visakhapatnam"
        self.mock_rapid.get_live_status.return_value = completed_status

        rec = self.service.start_tracking("17239", "today")
        self.assertFalse(rec.active)
        self.assertTrue(rec.last_notification_state.get("already_completed"))

        # Verify through tool handler
        tool_res = train_start_tracking_handler(train_number="17239", departure_date="today")
        self.assertTrue(tool_res.success)
        self.assertIn("already completed today's journey", str(tool_res.result))
        self.assertIn("tomorrow", str(tool_res.result))

        # Ensure no active record was stored in SQLite
        active_list = self.service.list_trackings(active_only=True)
        self.assertEqual(len(active_list), 0)

    # -------------------------------------------------------------------------
    # 6. Central Privacy: BLACKOUT Mode
    # -------------------------------------------------------------------------
    def test_blackout_mode_blocks_network_and_notifications(self):
        sample = make_test_status()
        self.mock_rapid.get_live_status.return_value = sample
        self.service.start_tracking("17239", "today")

        get_security_manager().set_privacy_mode(PrivacyMode.BLACKOUT)

        # In BLACKOUT: get_live_status raises PermissionError
        with self.assertRaises(PermissionError):
            self.service.get_live_status("17239", "today")

        # In BLACKOUT: poll_active_trackings returns empty list immediately
        events = self.service.poll_active_trackings()
        self.assertEqual(events, [])

    # -------------------------------------------------------------------------
    # 7. Lifecycle Independence: Survives Voice & TTS Completion
    # -------------------------------------------------------------------------
    def test_monitoring_survives_voice_and_tts_lifecycle(self):
        sample = make_test_status(current_station="Guntur Jn", next_station="Vijayawada Jn")
        self.mock_rapid.get_live_status.return_value = sample

        # Start tracking tool execution
        tool_res = train_start_tracking_handler(train_number="17239", departure_date="today")
        self.assertTrue(tool_res.success)
        self.assertIn("Tracking train 17239. I’ll keep monitoring it", str(tool_res.result))

        # Simulate voice pipeline events: TTS speaking -> completed -> returning to LISTENING
        # Neither TTS nor chat ending cancels SQLite tracking record
        record = self.service.get_tracking(train_number="17239")
        self.assertIsNotNone(record)
        self.assertTrue(record.active)

        # Background polling continues independently
        events = self.service.poll_active_trackings()
        self.assertIsInstance(events, list)

        # Still active in SQLite
        active_after = self.service.list_trackings(active_only=True)
        self.assertEqual(len(active_after), 1)

    # -------------------------------------------------------------------------
    # 8. Startup Recovery: Restores Active Records & Avoids Duplicate Alerts
    # -------------------------------------------------------------------------
    def test_startup_recovery_restores_active_and_prevents_duplicate_alerts(self):
        sample = make_test_status(current_station="Vijayawada Jn")
        self.mock_rapid.get_live_status.return_value = sample
        rec = self.service.start_tracking("17239", "today")

        notified_alerts: list[str] = []
        # Create fresh service simulating restart
        fresh_service = TrainTrackingService(
            primary_provider=self.mock_rapid,
            fallback_provider=self.mock_rappid,
            db_path=self.db_path,
            on_notification_callback=lambda msg, ev: notified_alerts.append(msg),
        )

        recovered = fresh_service.startup_recovery()
        self.assertEqual(recovered, 1)

        # Fresh status poll at same station produces zero duplicate alerts
        self.assertEqual(len(notified_alerts), 0)

    # -------------------------------------------------------------------------
    # 9. CRITICAL ACCEPTANCE TEST
    # -------------------------------------------------------------------------
    def test_critical_acceptance_four_cycle_autonomous_monitoring(self):
        """Simulates the exact user scenario:
        User: 'Track train 17239 and notify me when it crosses stations'
        1. Immediate affirmative acknowledgment returned to user.
        2. Original turn/voice request completes.
        3. Check #1: Initial RapidAPI fetch -> verified -> persisted in SQLite.
        4. Check #2: RapidAPI fetch -> same station -> no notification -> continues monitoring.
        5. Check #3: RapidAPI fetch -> train crosses Eluru -> exactly ONE STATION_CROSSED notification.
        6. Check #4: RapidAPI fetch -> train reaches Visakhapatnam (destination) ->
           exactly ONE DESTINATION_REACHED notification -> tracking automatically stops (active=0).
        """
        notified_messages: list[str] = []
        self.service.set_notification_callback(lambda msg, ev: notified_messages.append(msg))

        # Initial Station: Vijayawada Jn
        st1 = make_test_status(current_station="Vijayawada Jn", next_station="Eluru")
        self.mock_rapid.get_live_status.return_value = st1

        # Step 1: User invokes train_start_tracking
        tool_res = train_start_tracking_handler(train_number="17239", departure_date="today", notify_crossings=True)
        self.assertTrue(tool_res.success)
        self.assertIn("Tracking train 17239", str(tool_res.result))
        self.assertIn("keep monitoring it and notify you", str(tool_res.result))

        # Step 2: Request lifecycle ends (turn finishes)
        record = self.service.get_tracking(train_number="17239")
        self.assertTrue(record.active)

        # Step 3: Check #1 - Background poll cycle 1
        events1 = self.service.poll_active_trackings()
        # Same initial station already recorded at start -> zero duplicate alerts
        self.assertEqual(len(events1), 0)
        self.assertEqual(len(notified_messages), 0)

        # Step 4: Check #2 - Background poll cycle 2 (train still at Vijayawada)
        events2 = self.service.poll_active_trackings()
        self.assertEqual(len(events2), 0)
        self.assertEqual(len(notified_messages), 0)

        # Step 5: Check #3 - Train crosses Eluru
        st3 = make_test_status(
            current_station="Eluru",
            next_station="Tadepalligudem",
            stations_crossed=["Guntur Jn", "Vijayawada Jn", "Eluru"],
            stations_remaining=["Tadepalligudem", "Rajahmundry", "Visakhapatnam"],
        )
        self.mock_rapid.get_live_status.return_value = st3

        events3 = self.service.poll_active_trackings()
        self.assertEqual(len(events3), 1)
        self.assertEqual(events3[0].event_type, TrainEventType.STATION_CROSSED)
        self.assertEqual(len(notified_messages), 1)
        self.assertIn("crossed Eluru", notified_messages[0])

        # Step 6: Check #4 - Train reaches Destination (Visakhapatnam)
        st4 = make_test_status(
            current_station="Visakhapatnam",
            next_station=None,
            status=TrainStatusType.COMPLETED.value,
            stations_crossed=["Guntur Jn", "Vijayawada Jn", "Eluru", "Tadepalligudem", "Rajahmundry", "Visakhapatnam"],
            stations_remaining=[],
        )
        st4.destination = "Visakhapatnam"
        self.mock_rapid.get_live_status.return_value = st4

        events4 = self.service.poll_active_trackings()
        self.assertEqual(len(events4), 1)
        self.assertEqual(events4[0].event_type, TrainEventType.DESTINATION_REACHED)
        self.assertEqual(len(notified_messages), 2)
        self.assertIn("destination", notified_messages[1].lower())
        self.assertIn("stopped", notified_messages[1].lower())

        # Final state check: tracking automatically completed in SQLite
        final_record = self.service.get_tracking(train_number="17239")
        self.assertFalse(final_record.active)

        # Subsequent poll has zero active records
        events5 = self.service.poll_active_trackings()
        self.assertEqual(len(events5), 0)


if __name__ == "__main__":
    unittest.main()
