"""Unit tests for Rappid railway provider with mocked responses."""

import unittest
from unittest.mock import MagicMock, patch

from backend.integrations.railway.models import (
    ConfidenceLevel,
    FreshnessLevel,
    TrainStatusType,
)
from backend.integrations.railway.provider import TrainProviderError
from backend.integrations.railway.rappid_provider import (
    RappidProvider,
    _parse_rappid_age_seconds,
    _parse_rappid_delay,
)

MOCK_RAPPID_RESPONSE = {
    "success": True,
    "train_name": "17239 Simhadri Exp Running Status",
    "message": "Reached Vijayawada Jn at 09:12",
    "updated_time": "Updated 10min ago",
    "data": [
        {
            "is_current_station": False,
            "station_name": "Guntur Jn",
            "distance": "-",
            "timing": "07:56",
            "delay": "1min",
            "platform": "2",
            "halt": "Source",
        },
        {
            "is_current_station": True,
            "station_name": "Vijayawada Jn",
            "distance": "32 km",
            "timing": "09:12",
            "delay": "12min",
            "platform": "1",
            "halt": "5min",
        },
        {
            "is_current_station": False,
            "station_name": "Visakhapatnam",
            "distance": "383 km",
            "timing": "Destination",
            "delay": "12min",
            "platform": "2",
            "halt": "Destination",
        },
    ],
}


class TestRappidProvider(unittest.TestCase):
    def setUp(self):
        self.provider = RappidProvider()

    def test_helpers(self):
        self.assertEqual(_parse_rappid_age_seconds("Updated 10min ago"), 600.0)
        self.assertEqual(_parse_rappid_age_seconds("Updated 2hr ago"), 7200.0)
        self.assertEqual(_parse_rappid_age_seconds("just now"), 10.0)
        self.assertEqual(_parse_rappid_delay("14min"), 14)
        self.assertEqual(_parse_rappid_delay("on time"), 0)
        self.assertIsNone(_parse_rappid_delay(""))

    @patch("requests.get")
    def test_get_train_search(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = MOCK_RAPPID_RESPONSE
        mock_get.return_value = mock_resp

        sched = self.provider.get_train_search("17239")
        self.assertEqual(sched.train_number, "17239")
        self.assertEqual(sched.train_name, "17239 Simhadri Exp")
        self.assertEqual(sched.source, "Guntur Jn")
        self.assertEqual(sched.destination, "Visakhapatnam")
        self.assertEqual(len(sched.route), 3)

    @patch("requests.get")
    def test_get_live_status_normalization(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = MOCK_RAPPID_RESPONSE
        mock_get.return_value = mock_resp

        status = self.provider.get_live_status("17239", "20260913")
        self.assertEqual(status.train_number, "17239")
        self.assertEqual(status.current_station, "Vijayawada Jn")
        self.assertEqual(status.current_location, "Reached Vijayawada Jn at 09:12")
        self.assertEqual(status.delay_minutes, 12)
        self.assertEqual(status.status, TrainStatusType.DELAYED.value)
        self.assertEqual(status.previous_station, "Guntur Jn")
        self.assertEqual(status.next_station, "Visakhapatnam")
        self.assertEqual(status.freshness, FreshnessLevel.FRESH.value)
        self.assertEqual(status.confidence, ConfidenceLevel.HIGH.value)

    @patch("requests.get")
    def test_rappid_stale_status(self, mock_get):
        data = dict(MOCK_RAPPID_RESPONSE)
        data["updated_time"] = "Updated 40min ago"
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = data
        mock_get.return_value = mock_resp

        status = self.provider.get_live_status("17239", "20260913")
        self.assertEqual(status.freshness, FreshnessLevel.STALE.value)
        self.assertTrue(status.is_stale)

    @patch("requests.get")
    def test_rappid_error_handling(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 404
        mock_get.return_value = mock_resp

        with self.assertRaises(TrainProviderError):
            self.provider.get_live_status("99999", "20260913")
