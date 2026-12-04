"""Unit tests for TrainTaskVerifier post-condition validation."""

import unittest

from backend.integrations.railway.models import (
    ConfidenceLevel,
    FreshnessLevel,
    StationStop,
    TrainSchedule,
    TrainStatus,
    TrainStatusType,
)
from backend.integrations.railway.verifier import TrainTaskVerifier
from backend.tools.task_verifier import TaskVerifier


class TestTrainTaskVerifier(unittest.TestCase):
    def test_verify_train_search(self):
        valid_sched = TrainSchedule(
            train_number="17239",
            train_name="Simhadri Express",
            source="GNT",
            destination="VSKP",
            route=[StationStop("GNT", "Guntur", "07:55", "07:55")],
        )
        res = TrainTaskVerifier.verify_train_search(valid_sched)
        self.assertTrue(res.verified)

        res_none = TrainTaskVerifier.verify_train_search(None)
        self.assertFalse(res_none.verified)

    def test_verify_live_status_fresh_and_complete(self):
        fresh_status = TrainStatus(
            train_number="17239",
            train_name="Simhadri Express",
            journey_date="20260913",
            source="Guntur",
            destination="Visakhapatnam",
            current_station="Vijayawada Jn",
            delay_minutes=10,
            data_age=60.0,
            freshness=FreshnessLevel.FRESH.value,
            confidence=ConfidenceLevel.HIGH.value,
        )
        res = TrainTaskVerifier.verify_live_status(fresh_status)
        self.assertTrue(res.verified)

        # Stale data (>900s) -> verification fails
        stale_status = TrainStatus(
            train_number="17239",
            train_name="Simhadri Express",
            journey_date="20260913",
            source="Guntur",
            destination="Visakhapatnam",
            current_station="Vijayawada Jn",
            delay_minutes=10,
            data_age=1200.0,
            freshness=FreshnessLevel.STALE.value,
            confidence=ConfidenceLevel.LOW.value,
        )
        res_stale = TrainTaskVerifier.verify_live_status(stale_status, max_age_seconds=900.0)
        self.assertFalse(res_stale.verified)

    def test_task_verifier_integration(self):
        fresh_status = TrainStatus(
            train_number="17239",
            train_name="Simhadri Express",
            journey_date="20260913",
            source="Guntur",
            destination="Visakhapatnam",
            current_station="Vijayawada Jn",
            delay_minutes=10,
            data_age=60.0,
            freshness=FreshnessLevel.FRESH.value,
            confidence=ConfidenceLevel.HIGH.value,
        )
        res = TaskVerifier.verify_train_status(fresh_status)
        self.assertTrue(res.verified)
