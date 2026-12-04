"""Optional live integration test against real Indian Railway providers.

Activated via RUN_TRAIN_PROVIDER_INTEGRATION_TESTS=true.
Validates live response structure and latency without printing credentials.
"""

import os
import unittest

from backend.core.config import get_settings
from backend.integrations.railway.models import FreshnessLevel
from backend.integrations.railway.rapidapi_provider import RapidAPIIndianRailwayProvider
from backend.integrations.railway.rappid_provider import RappidProvider


class TestRealRailwayProvidersLive(unittest.TestCase):
    def setUp(self):
        settings = get_settings()
        self.run_live = os.getenv("RUN_TRAIN_PROVIDER_INTEGRATION_TESTS", "false").lower() == "true"
        self.rapid_provider = RapidAPIIndianRailwayProvider()
        self.rappid_provider = RappidProvider()

    def test_live_rapidapi_and_rappid(self):
        if not self.run_live or not self.rapid_provider.is_configured():
            self.skipTest("Live integration tests disabled. Set RUN_TRAIN_PROVIDER_INTEGRATION_TESTS=true to run.")

        train_no = "17239"
        # 1. Test RapidAPI Search
        sched = self.rapid_provider.get_train_search(train_no)
        self.assertEqual(sched.train_number, train_no)
        self.assertTrue(len(sched.route) > 0)

        # 2. Test RapidAPI Live Status
        status = self.rapid_provider.get_live_status(train_no, "today")
        self.assertEqual(status.train_number, train_no)
        self.assertIsNotNone(status.current_station)
        self.assertGreater(status.latency_metrics.api_latency_ms, 0.0)
        # Verify no credentials leaked into string representation
        self.assertNotIn(self.rapid_provider._api_key, str(status.to_dict()))

        # 3. Test Rappid Live Status
        rappid_status = self.rappid_provider.get_live_status(train_no, "today")
        self.assertEqual(rappid_status.train_number, train_no)
        self.assertIsNotNone(rappid_status.current_station)
