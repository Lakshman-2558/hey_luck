"""Provider comparator and selection engine for multi-source train data."""

from __future__ import annotations

import concurrent.futures
import time
from typing import Any

from backend.core.logging import get_logger
from backend.integrations.railway.models import (
    ConfidenceLevel,
    FreshnessLevel,
    TrainStatus,
    TrainStatusType,
)
from backend.integrations.railway.provider import TrainProviderError, TrainStatusProvider

logger = get_logger(__name__)


class ProviderComparator:
    """Compares normalized results from multiple railway providers and selects best verified status."""

    @staticmethod
    def fetch_concurrent(
        providers: list[TrainStatusProvider],
        train_number: str,
        departure_date: str,
        timeout: float = 4.0,
    ) -> dict[str, TrainStatus | Exception]:
        """Fetches status concurrently across multiple providers to prevent sequential latency penalties."""
        results: dict[str, TrainStatus | Exception] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(providers)) as executor:
            future_to_provider = {
                executor.submit(p.get_live_status, train_number, departure_date): p.name
                for p in providers
                if p.is_configured() and (not hasattr(p, "is_enabled") or p.is_enabled())
            }
            for future in concurrent.futures.as_completed(future_to_provider, timeout=timeout + 0.5):
                name = future_to_provider[future]
                try:
                    res = future.result()
                    results[name] = res
                except Exception as exc:
                    results[name] = exc
        return results

    @staticmethod
    def compare_and_select(
        primary_status: TrainStatus | None,
        fallback_status: TrainStatus | None,
    ) -> TrainStatus:
        """Applies provider selection priority:
        1. valid response
        2. fresh data
        3. recent provider timestamp
        4. complete data
        5. consistency with other provider

        If both agree: confidence = HIGH.
        If they disagree: pick freshest valid, preserve conflict metadata.
        If only one valid: return it.
        If both invalid/None: raise TrainProviderError.
        """
        t0 = time.perf_counter()

        if primary_status is None and fallback_status is None:
            raise TrainProviderError("All railway providers are unavailable.", provider="Comparator")

        if primary_status is not None and fallback_status is None:
            primary_status.latency_metrics.comparison_latency_ms = (time.perf_counter() - t0) * 1000
            return primary_status

        if primary_status is None and fallback_status is not None:
            fallback_status.latency_metrics.comparison_latency_ms = (time.perf_counter() - t0) * 1000
            return fallback_status

        # Both are available -> Compare
        assert primary_status is not None and fallback_status is not None

        # Check agreements
        st_p = (primary_status.current_station or "").strip().lower()
        st_f = (fallback_status.current_station or "").strip().lower()

        stations_match = bool(st_p and st_f and (st_p in st_f or st_f in st_p))
        delay_p = primary_status.delay_minutes or 0
        delay_f = fallback_status.delay_minutes or 0
        delay_diff = abs(delay_p - delay_f)
        delays_match = delay_diff <= 10  # Within 10 minutes tolerance

        comp_latency_ms = (time.perf_counter() - t0) * 1000

        if stations_match and delays_match:
            # High agreement -> choose freshest or more complete provider with HIGH confidence
            chosen = primary_status if primary_status.data_age <= fallback_status.data_age else fallback_status
            chosen.confidence = ConfidenceLevel.HIGH.value
            chosen.conflict_metadata = None
            chosen.latency_metrics.comparison_latency_ms = comp_latency_ms
            return chosen

        # Disagreement detected -> Evaluate priority
        conflict_info = {
            "disagreement": True,
            "primary_provider": primary_status.provider,
            "primary_station": primary_status.current_station,
            "primary_delay": primary_status.delay_minutes,
            "primary_age_sec": primary_status.data_age,
            "fallback_provider": fallback_status.provider,
            "fallback_station": fallback_status.current_station,
            "fallback_delay": fallback_status.delay_minutes,
            "fallback_age_sec": fallback_status.data_age,
            "summary": (
                f"Providers disagree on train position: {primary_status.provider} reports "
                f"'{primary_status.current_station}' ({primary_status.delay_minutes}m delay), while "
                f"{fallback_status.provider} reports '{fallback_status.current_station}' "
                f"({fallback_status.delay_minutes}m delay)."
            ),
        }

        logger.warning("[COMPARATOR] Train status conflict: %s", conflict_info["summary"])

        # Select freshest valid provider
        # FRESH vs STALE/EXPIRED
        p_fresh = primary_status.freshness == FreshnessLevel.FRESH.value
        f_fresh = fallback_status.freshness == FreshnessLevel.FRESH.value

        if p_fresh and not f_fresh:
            winner = primary_status
        elif f_fresh and not p_fresh:
            winner = fallback_status
        else:
            # Both fresh or both stale -> choose smaller data_age
            if primary_status.data_age < fallback_status.data_age:
                winner = primary_status
            elif fallback_status.data_age < primary_status.data_age:
                winner = fallback_status
            else:
                # Completeness tie-breaker: prefer provider with more stations/details
                p_len = len(primary_status.stations_crossed) + len(primary_status.stations_remaining)
                f_len = len(fallback_status.stations_crossed) + len(fallback_status.stations_remaining)
                winner = primary_status if p_len >= f_len else fallback_status

        winner.confidence = ConfidenceLevel.MEDIUM.value if winner.freshness == FreshnessLevel.FRESH.value else ConfidenceLevel.LOW.value
        winner.conflict_metadata = conflict_info
        winner.latency_metrics.comparison_latency_ms = comp_latency_ms
        return winner
