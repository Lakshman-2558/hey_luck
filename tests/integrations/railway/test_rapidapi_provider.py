"""Unit tests for RapidAPI Indian Railway provider with mocked responses."""

import datetime
import unittest
from unittest.mock import MagicMock, patch

from backend.integrations.railway.models import (
    ConfidenceLevel,
    ETALabel,
    FreshnessLevel,
    TrainStatusType,
)
from backend.integrations.railway.provider import TrainProviderError
from backend.integrations.railway.rapidapi_provider import (
    RapidAPIIndianRailwayProvider,
    _minutes_to_time_str,
    _parse_time_to_minutes,
    _strip_html,
)

# Mocked real RapidAPI search response
MOCK_SEARCH_RESPONSE = {
    "status": {"result": "success"},
    "body": [
        {
            "title": "All Trains",
            "trains": [
                {
                    "trainNumber": "17239",
                    "trainName": "Simhadri Express",
                    "origin": "Guntur Jn",
                    "destination": "Visakhapatnam",
                    "runningOn": "YYYYYYY",
                    "journeyClasses": ["3A", "CC", "2S"],
                    "schedule": [
                        {
                            "stationCode": "GNT",
                            "stationName": "Guntur Jn",
                            "arrivalTime": "--",
                            "departureTime": "07:55",
                            "distance": "0",
                            "haltTime": "--",
                            "dayCount": "1",
                            "stnSerialNumber": "1",
                        },
                        {
                            "stationCode": "BZA",
                            "stationName": "Vijayawada Jn",
                            "arrivalTime": "08:55",
                            "departureTime": "09:00",
                            "distance": "32",
                            "haltTime": "5",
                            "dayCount": "1",
                            "stnSerialNumber": "2",
                        },
                        {
                            "stationCode": "VSKP",
                            "stationName": "Visakhapatnam",
                            "arrivalTime": "16:40",
                            "departureTime": "--",
                            "distance": "383",
                            "haltTime": "--",
                            "dayCount": "1",
                            "stnSerialNumber": "3",
                        },
                    ],
                }
            ],
        }
    ],
}

# Mocked real RapidAPI live status response
def create_mock_status_response(
    server_timestamp: str = "2026-09-13T15:23:44+05:30",
    current_station: str = "BZA",
    train_status_message: str = "Train has crossed <b>Vijayawada Jn</b> at 09:15",
    terminated: bool = False,
    actual_bza_departure: str = "09:15",
):
    return {
        "status": {"result": "success"},
        "body": {
            "time_of_availability": "a few seconds ago",
            "current_station": current_station,
            "terminated": terminated,
            "server_timestamp": server_timestamp,
            "train_status_message": train_status_message,
            "stations": [
                {
                    "stationCode": "GNT",
                    "stationName": "Guntur Jn",
                    "stnSerialNumber": "1",
                    "arrivalTime": "07:55",
                    "departureTime": "07:55",
                    "distance": "0",
                    "haltTime": 0,
                    "actual_arrival_time": "07:56",
                    "actual_departure_time": "07:56",
                },
                {
                    "stationCode": "BZA",
                    "stationName": "Vijayawada Jn",
                    "stnSerialNumber": "2",
                    "arrivalTime": "08:55",
                    "departureTime": "09:00",
                    "distance": "32",
                    "haltTime": 5,
                    "actual_arrival_time": "09:10",
                    "actual_departure_time": actual_bza_departure,
                },
                {
                    "stationCode": "VSKP",
                    "stationName": "Visakhapatnam",
                    "stnSerialNumber": "3",
                    "arrivalTime": "16:40",
                    "departureTime": "16:40",
                    "distance": "383",
                    "haltTime": 0,
                    "actual_arrival_time": "16:55" if terminated else None,
                    "actual_departure_time": None,
                },
            ],
        },
    }


class TestRapidAPIProvider(unittest.TestCase):
    def setUp(self):
        self.provider = RapidAPIIndianRailwayProvider(api_key="mock_rapid_key", host="mock.rapidapi.com")

    def test_helpers(self):
        self.assertEqual(_strip_html("<b>Vijayawada</b>"), "Vijayawada")
        self.assertEqual(_parse_time_to_minutes("09:30"), 570)
        self.assertIsNone(_parse_time_to_minutes("--"))
        self.assertEqual(_minutes_to_time_str(570), "09:30")

    @patch("requests.get")
    def test_search_train_success(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = MOCK_SEARCH_RESPONSE
        mock_get.return_value = mock_resp

        sched = self.provider.get_train_search("17239")
        self.assertEqual(sched.train_number, "17239")
        self.assertEqual(sched.train_name, "Simhadri Express")
        self.assertEqual(sched.source, "Guntur Jn")
        self.assertEqual(sched.destination, "Visakhapatnam")
        self.assertEqual(len(sched.route), 3)
        self.assertEqual(sched.route[1].station_name, "Vijayawada Jn")

    @patch("requests.get")
    def test_live_status_normalization(self, mock_get):
        now_iso = datetime.datetime.now().isoformat()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = create_mock_status_response(server_timestamp=now_iso)
        mock_get.return_value = mock_resp

        status = self.provider.get_live_status("17239", "20260913")
        self.assertEqual(status.train_number, "17239")
        self.assertEqual(status.current_station, "Vijayawada Jn")
        self.assertEqual(status.current_location, "Train has crossed Vijayawada Jn at 09:15")
        self.assertEqual(status.source, "Guntur Jn")
        self.assertEqual(status.destination, "Visakhapatnam")
        # Sched BZA departure 09:00, actual 09:15 -> 15 min delay
        self.assertEqual(status.delay_minutes, 15)
        self.assertEqual(status.status, TrainStatusType.DELAYED.value)
        self.assertEqual(status.previous_station, "Guntur Jn")
        self.assertEqual(status.next_station, "Visakhapatnam")
        self.assertEqual(status.freshness, FreshnessLevel.FRESH.value)
        self.assertEqual(status.confidence, ConfidenceLevel.HIGH.value)
        self.assertTrue(status.is_live)
        self.assertFalse(status.is_stale)
        # Sched destination 16:40 + 15m delay -> 16:55
        self.assertEqual(status.estimated_arrival, "16:55")
        self.assertEqual(status.eta_label, ETALabel.ESTIMATED.value)
        self.assertGreater(status.latency_metrics.api_latency_ms, 0.0)

    @patch("requests.get")
    def test_live_status_stale_data(self, mock_get):
        # 30 minutes in the past
        past_iso = (datetime.datetime.now() - datetime.timedelta(minutes=30)).isoformat()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = create_mock_status_response(server_timestamp=past_iso)
        mock_get.return_value = mock_resp

        status = self.provider.get_live_status("17239", "20260913")
        self.assertEqual(status.freshness, FreshnessLevel.STALE.value)
        self.assertTrue(status.is_stale)
        self.assertFalse(status.is_live)
        self.assertEqual(status.confidence, ConfidenceLevel.MEDIUM.value)

    @patch("requests.get")
    def test_live_status_expired_data(self, mock_get):
        # 60 minutes in the past
        expired_iso = (datetime.datetime.now() - datetime.timedelta(minutes=60)).isoformat()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = create_mock_status_response(server_timestamp=expired_iso)
        mock_get.return_value = mock_resp

        status = self.provider.get_live_status("17239", "20260913")
        self.assertEqual(status.freshness, FreshnessLevel.EXPIRED.value)
        self.assertTrue(status.is_stale)
        self.assertEqual(status.confidence, ConfidenceLevel.LOW.value)

    @patch("requests.get")
    def test_rate_limiting_429(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 429
        mock_get.return_value = mock_resp

        with self.assertRaises(TrainProviderError) as ctx:
            self.provider.get_live_status("17239", "20260913")
        self.assertEqual(ctx.exception.status_code, 429)

    @patch("requests.get")
    def test_auth_failure_401(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 401
        mock_get.return_value = mock_resp

        with self.assertRaises(TrainProviderError) as ctx:
            self.provider.get_live_status("17239", "20260913")
        self.assertEqual(ctx.exception.status_code, 401)

    @patch("requests.get")
    def test_destination_completion(self, mock_get):
        now_iso = datetime.datetime.now().isoformat()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = create_mock_status_response(
            server_timestamp=now_iso,
            current_station="VSKP",
            terminated=True,
        )
        mock_get.return_value = mock_resp

        status = self.provider.get_live_status("17239", "20260913")
        self.assertEqual(status.status, TrainStatusType.COMPLETED.value)
        self.assertFalse(status.is_live)
