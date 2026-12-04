"""Unit tests for ProviderComparator, dynamic selection priority, and concurrent fetching."""

import unittest
from unittest.mock import MagicMock

from backend.integrations.railway.comparison import ProviderComparator
from backend.integrations.railway.models import (
    ConfidenceLevel,
    FreshnessLevel,
    TrainStatus,
)
from backend.integrations.railway.provider import TrainProviderError, TrainStatusProvider


def make_status(
    provider: str,
    station: str,
    delay: int,
    data_age: float,
    freshness: str = FreshnessLevel.FRESH.value,
) -> TrainStatus:
    return TrainStatus(
        train_number="17239",
        train_name="Simhadri Express",
        journey_date="20260913",
        source="Guntur Jn",
        destination="Visakhapatnam",
        current_station=station,
        delay_minutes=delay,
        data_age=data_age,
        freshness=freshness,
        provider=provider,
    )


class TestProviderComparator(unittest.TestCase):
    def test_single_provider_selection(self):
        p1 = make_status("RapidAPI", "Vijayawada Jn", 10, 60.0)
        chosen = ProviderComparator.compare_and_select(p1, None)
        self.assertEqual(chosen.provider, "RapidAPI")

        chosen2 = ProviderComparator.compare_and_select(None, p1)
        self.assertEqual(chosen2.provider, "RapidAPI")

    def test_both_providers_fail(self):
        with self.assertRaises(TrainProviderError):
            ProviderComparator.compare_and_select(None, None)

    def test_providers_agree_high_confidence(self):
        p_status = make_status("RapidAPI", "Vijayawada Jn", 12, 60.0)
        f_status = make_status("Rappid", "Vijayawada", 15, 120.0)

        chosen = ProviderComparator.compare_and_select(p_status, f_status)
        self.assertEqual(chosen.confidence, ConfidenceLevel.HIGH.value)
        self.assertIsNone(chosen.conflict_metadata)
        # RapidAPI is fresher (60s vs 120s)
        self.assertEqual(chosen.provider, "RapidAPI")

    def test_providers_disagree_freshness_priority(self):
        # RapidAPI is fresh (60s ago at Eluru)
        p_status = make_status("RapidAPI", "Eluru", 14, 60.0, freshness=FreshnessLevel.FRESH.value)
        # Rappid is stale (2400s ago at Vijayawada)
        f_status = make_status("Rappid", "Vijayawada Jn", 30, 2400.0, freshness=FreshnessLevel.STALE.value)

        chosen = ProviderComparator.compare_and_select(p_status, f_status)
        self.assertEqual(chosen.provider, "RapidAPI")
        self.assertIsNotNone(chosen.conflict_metadata)
        self.assertTrue(chosen.conflict_metadata["disagreement"])
        self.assertEqual(chosen.current_station, "Eluru")

    def test_providers_disagree_both_fresh_picks_youngest(self):
        p_status = make_status("RapidAPI", "Nidadavolu", 10, 180.0)
        f_status = make_status("Rappid", "Tadepalligudem", 12, 60.0)

        chosen = ProviderComparator.compare_and_select(p_status, f_status)
        self.assertEqual(chosen.provider, "Rappid")
        self.assertIsNotNone(chosen.conflict_metadata)

    def test_concurrent_fetching(self):
        mock_p1 = MagicMock(spec=TrainStatusProvider)
        mock_p1.name = "RapidAPI"
        mock_p1.is_configured.return_value = True
        mock_p1.get_live_status.return_value = make_status("RapidAPI", "Vijayawada", 5, 30.0)

        mock_p2 = MagicMock(spec=TrainStatusProvider)
        mock_p2.name = "Rappid"
        mock_p2.is_configured.return_value = True
        mock_p2.get_live_status.return_value = make_status("Rappid", "Vijayawada", 5, 45.0)

        results = ProviderComparator.fetch_concurrent([mock_p1, mock_p2], "17239", "20260913")
        self.assertIn("RapidAPI", results)
        self.assertIn("Rappid", results)
        self.assertEqual(results["RapidAPI"].current_station, "Vijayawada")
        self.assertEqual(results["Rappid"].current_station, "Vijayawada")
