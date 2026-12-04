"""Rappid API train provider implementation."""

from __future__ import annotations

import datetime
import re
import time
from typing import Any

import requests

from backend.core.config import get_settings
from backend.core.logging import get_logger
from backend.integrations.railway.models import (
    ConfidenceLevel,
    ETALabel,
    FreshnessLevel,
    LatencyMetrics,
    StationStop,
    TrainSchedule,
    TrainStatus,
    TrainStatusType,
)
from backend.integrations.railway.provider import TrainProviderError, TrainStatusProvider

logger = get_logger(__name__)


def _parse_rappid_age_seconds(updated_time_str: str | None) -> float:
    """Parses natural text age like 'Updated 51min ago' or 'Updated 2hr ago' into seconds."""
    if not updated_time_str:
        return 0.0
    text = updated_time_str.lower().strip()
    m_min = re.search(r"(\d+)\s*(?:min|mins|minute|minutes)", text)
    if m_min:
        return float(int(m_min.group(1)) * 60)
    m_hr = re.search(r"(\d+)\s*(?:hr|hrs|hour|hours)", text)
    if m_hr:
        return float(int(m_hr.group(1)) * 3600)
    if "just now" in text or "few second" in text or "a few second" in text:
        return 10.0
    return 0.0


def _parse_rappid_delay(delay_str: str | None) -> int | None:
    if not delay_str:
        return None
    m = re.search(r"(\d+)", str(delay_str))
    if m:
        return int(m.group(1))
    if "right time" in str(delay_str).lower() or "on time" in str(delay_str).lower():
        return 0
    return None


class RappidProvider(TrainStatusProvider):
    """Fallback train status provider using rappid.in APIs."""

    def __init__(self, timeout_seconds: float | None = None) -> None:
        settings = get_settings()
        self._timeout = timeout_seconds or settings.train_provider_timeout_seconds
        self._stale_sec = settings.train_stale_threshold_seconds
        self._expired_sec = settings.train_expired_threshold_seconds

    @property
    def name(self) -> str:
        return "Rappid"

    def is_configured(self) -> bool:
        # Public unauthenticated API endpoint
        return True

    def is_enabled(self) -> bool:
        """Returns True only when explicitly enabled in settings."""
        return bool(get_settings().train_rappid_enabled)

    def get_train_search(self, train_number: str) -> TrainSchedule:
        """Search train schedule using Rappid endpoint."""
        cleaned_no = str(train_number).strip()
        url = f"https://rappid.in/apis/train.php?train_no={cleaned_no}"
        t0 = time.perf_counter()
        try:
            resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=self._timeout)
        except requests.exceptions.Timeout as exc:
            raise TrainProviderError(f"Rappid search timed out ({self._timeout}s): {exc}", provider=self.name) from exc
        except Exception as exc:
            raise TrainProviderError(f"Rappid search connection error: {exc}", provider=self.name) from exc

        if resp.status_code != 200:
            raise TrainProviderError(f"Rappid returned HTTP {resp.status_code}", status_code=resp.status_code, provider=self.name)

        try:
            data = resp.json()
        except Exception as exc:
            raise TrainProviderError(f"Malformed JSON from Rappid: {exc}", provider=self.name) from exc

        if not data.get("success", False) or not data.get("data"):
            raise TrainProviderError(f"Train {cleaned_no} not found on Rappid.", status_code=404, provider=self.name)

        stops_raw = data.get("data", [])
        train_name = data.get("train_name", f"Train {cleaned_no}")
        clean_name = re.sub(r"(?i)\s+running\s+status.*$", "", train_name).strip()

        stops: list[StationStop] = []
        for idx, s in enumerate(stops_raw, start=1):
            name = s.get("station_name", f"Stop {idx}")
            stops.append(
                StationStop(
                    station_code="",
                    station_name=name,
                    arrival_time=s.get("timing", "--"),
                    departure_time=s.get("timing", "--"),
                    distance_km=s.get("distance", "-").replace(" km", "").strip(),
                    halt_minutes=0,
                    day_count=1,
                    platform=s.get("platform", ""),
                    stn_serial_number=idx,
                )
            )

        source = stops[0].station_name if stops else ""
        destination = stops[-1].station_name if stops else ""

        return TrainSchedule(
            train_number=cleaned_no,
            train_name=clean_name,
            source=source,
            destination=destination,
            route=stops,
        )

    def get_live_status(self, train_number: str, departure_date: str) -> TrainStatus:
        """Fetch and normalize live status from Rappid."""
        cleaned_no = str(train_number).strip()
        cleaned_date = str(departure_date).strip().replace("-", "")
        url = f"https://rappid.in/apis/train.php?train_no={cleaned_no}"

        t0 = time.perf_counter()
        try:
            resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=self._timeout)
        except requests.exceptions.Timeout as exc:
            raise TrainProviderError(f"Rappid live status timed out ({self._timeout}s): {exc}", provider=self.name) from exc
        except Exception as exc:
            raise TrainProviderError(f"Rappid connection error: {exc}", provider=self.name) from exc

        api_latency_ms = (time.perf_counter() - t0) * 1000

        if resp.status_code != 200:
            raise TrainProviderError(f"Rappid returned HTTP {resp.status_code}", status_code=resp.status_code, provider=self.name)

        try:
            data = resp.json()
        except Exception as exc:
            raise TrainProviderError(f"Malformed JSON from Rappid: {exc}", provider=self.name) from exc

        if not data.get("success", False) or not data.get("data"):
            msg = data.get("message") or f"Train {cleaned_no} status not available"
            raise TrainProviderError(f"Rappid status failed: {msg}", status_code=404, provider=self.name)

        t_norm0 = time.perf_counter()
        norm_status = self._normalize_status(data, cleaned_no, cleaned_date, api_latency_ms)
        norm_status.latency_metrics.normalization_latency_ms = (time.perf_counter() - t_norm0) * 1000
        norm_status.latency_metrics.total_latency_ms = (
            norm_status.latency_metrics.api_latency_ms + norm_status.latency_metrics.normalization_latency_ms
        )
        return norm_status

    def _normalize_status(
        self,
        data: dict[str, Any],
        train_no: str,
        departure_date: str,
        api_latency_ms: float,
    ) -> TrainStatus:
        raw_train_name = data.get("train_name", f"Train {train_no}")
        clean_name = re.sub(r"(?i)\s+running\s+status.*$", "", raw_train_name).strip()
        status_msg = data.get("message", "")
        updated_time_str = data.get("updated_time", "")
        stations_data = data.get("data", [])

        # Parse data age
        data_age = _parse_rappid_age_seconds(updated_time_str)
        if not updated_time_str or data_age == 0.0:
            freshness = FreshnessLevel.FRESH.value
            confidence = ConfidenceLevel.MEDIUM.value
            provider_timestamp = None
        elif data_age <= self._stale_sec:
            freshness = FreshnessLevel.FRESH.value
            confidence = ConfidenceLevel.HIGH.value
            provider_timestamp = (datetime.datetime.now() - datetime.timedelta(seconds=data_age)).isoformat()
        elif data_age <= self._expired_sec:
            freshness = FreshnessLevel.STALE.value
            confidence = ConfidenceLevel.MEDIUM.value
            provider_timestamp = (datetime.datetime.now() - datetime.timedelta(seconds=data_age)).isoformat()
        else:
            freshness = FreshnessLevel.EXPIRED.value
            confidence = ConfidenceLevel.LOW.value
            provider_timestamp = (datetime.datetime.now() - datetime.timedelta(seconds=data_age)).isoformat()

        source = stations_data[0].get("station_name", "") if stations_data else ""
        destination = stations_data[-1].get("station_name", "") if stations_data else ""

        # Identify current station index
        current_idx = -1
        for idx, st in enumerate(stations_data):
            if st.get("is_current_station", False):
                current_idx = idx
                break

        # Fallback: parse station from message (e.g. "Reached Narsipatnam Rd at 14:26")
        if current_idx == -1 and status_msg:
            for idx, st in enumerate(stations_data):
                st_name = st.get("station_name", "")
                if st_name and st_name.lower() in status_msg.lower():
                    current_idx = idx
                    break

        if current_idx == -1:
            current_idx = 0

        current_station_name = stations_data[current_idx].get("station_name") if stations_data else None

        # Stations crossed vs remaining
        stations_crossed: list[str] = []
        for i in range(current_idx + 1):
            name = stations_data[i].get("station_name")
            if name:
                stations_crossed.append(name)

        stations_remaining: list[str] = []
        for i in range(current_idx + 1, len(stations_data)):
            name = stations_data[i].get("station_name")
            if name:
                stations_remaining.append(name)

        previous_station: str | None = stations_crossed[-2] if len(stations_crossed) >= 2 else None
        next_station: str | None = stations_remaining[0] if stations_remaining else None

        # Delay extraction
        curr_obj = stations_data[current_idx]
        delay_minutes = _parse_rappid_delay(curr_obj.get("delay"))

        # Destination completion and status
        if current_idx == len(stations_data) - 1:
            status = TrainStatusType.COMPLETED.value
            eta_label = ETALabel.EXPECTED.value
            estimated_arrival = None
        else:
            status = TrainStatusType.RUNNING.value
            if delay_minutes is not None and delay_minutes > 5:
                status = TrainStatusType.DELAYED.value
            elif delay_minutes is not None:
                status = TrainStatusType.ON_TIME.value
            eta_label = ETALabel.UNKNOWN.value
            estimated_arrival = None

        loc_desc = status_msg if status_msg else f"Near {current_station_name}"

        return TrainStatus(
            train_number=train_no,
            train_name=clean_name,
            journey_date=departure_date,
            source=source,
            destination=destination,
            current_station=current_station_name,
            current_location=loc_desc,
            previous_station=previous_station,
            next_station=next_station,
            stations_crossed=stations_crossed,
            stations_remaining=stations_remaining,
            status=status,
            delay_minutes=delay_minutes,
            scheduled_arrival=None,
            scheduled_departure=None,
            actual_arrival=None,
            actual_departure=None,
            estimated_arrival=estimated_arrival,
            eta_label=eta_label,
            provider=self.name,
            provider_timestamp=provider_timestamp or updated_time_str,
            retrieved_at=datetime.datetime.now().isoformat(),
            data_age=data_age,
            freshness=freshness,
            is_live=(freshness == FreshnessLevel.FRESH.value and status != TrainStatusType.COMPLETED.value),
            is_stale=(freshness in (FreshnessLevel.STALE.value, FreshnessLevel.EXPIRED.value)),
            confidence=confidence,
            latency_metrics=LatencyMetrics(api_latency_ms=api_latency_ms),
        )
