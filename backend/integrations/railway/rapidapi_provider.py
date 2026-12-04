"""RapidAPI Indian Railway IRCTC Provider implementation."""

from __future__ import annotations

import datetime
import json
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


def _strip_html(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"<[^>]+>", "", text).strip()


def _parse_time_to_minutes(time_str: str | None) -> int | None:
    if not time_str or ":" not in time_str:
        return None
    try:
        parts = time_str.strip().split(":")
        return int(parts[0]) * 60 + int(parts[1])
    except Exception:
        return None


def _minutes_to_time_str(minutes: int) -> str:
    norm = minutes % (24 * 60)
    hh = norm // 60
    mm = norm % 60
    return f"{hh:02d}:{mm:02d}"


class RapidAPIIndianRailwayProvider(TrainStatusProvider):
    """Primary provider using RapidAPI Indian Railway IRCTC endpoints."""

    def __init__(
        self,
        api_key: str | None = None,
        host: str | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        settings = get_settings()
        self._api_key = (api_key or settings.rapidapi_key or "").strip()
        self._host = (host or settings.rapidapi_host or "indian-railway-irctc.p.rapidapi.com").strip()
        self._timeout = timeout_seconds or settings.train_provider_timeout_seconds
        self._stale_sec = settings.train_stale_threshold_seconds
        self._expired_sec = settings.train_expired_threshold_seconds

    @property
    def name(self) -> str:
        return "RapidAPI"

    def is_configured(self) -> bool:
        return bool(self._api_key and self._api_key != "your_rapidapi_key_here")

    def _get_headers(self) -> dict[str, str]:
        return {
            "x-rapidapi-key": self._api_key,
            "x-rapidapi-host": self._host,
            "Content-Type": "application/json",
            "x-rapid-api": "rapid-api-database",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        }

    def get_train_search(self, train_number: str) -> TrainSchedule:
        """Search train route, stops, and timetable."""
        cleaned_no = str(train_number).strip()
        if not self.is_configured():
            raise TrainProviderError("RapidAPI key not configured.", provider=self.name)

        url = f"https://{self._host}/api/trains-search/v1/train/{cleaned_no}"
        t0 = time.perf_counter()
        try:
            resp = requests.get(url, headers=self._get_headers(), timeout=self._timeout)
        except requests.exceptions.Timeout as exc:
            raise TrainProviderError(f"RapidAPI train search timed out ({self._timeout}s): {exc}", provider=self.name) from exc
        except Exception as exc:
            raise TrainProviderError(f"RapidAPI connection error: {exc}", provider=self.name) from exc

        api_latency_ms = (time.perf_counter() - t0) * 1000

        if resp.status_code == 429:
            raise TrainProviderError("RapidAPI rate limit exceeded (HTTP 429).", status_code=429, provider=self.name)
        if resp.status_code in (401, 403):
            raise TrainProviderError(f"RapidAPI authorization failed (HTTP {resp.status_code}).", status_code=resp.status_code, provider=self.name)
        if resp.status_code != 200:
            raise TrainProviderError(f"RapidAPI search failed with HTTP {resp.status_code}: {resp.text[:200]}", status_code=resp.status_code, provider=self.name)

        try:
            data = resp.json()
        except Exception as exc:
            raise TrainProviderError(f"Malformed JSON from RapidAPI: {exc}", provider=self.name) from exc

        return self._normalize_search(data, cleaned_no, api_latency_ms)

    def _normalize_search(self, data: dict[str, Any], train_no: str, api_latency_ms: float) -> TrainSchedule:
        body = data.get("body", [])
        train_obj: dict[str, Any] | None = None

        if isinstance(body, list):
            for group in body:
                trains = group.get("trains", []) if isinstance(group, dict) else []
                for tr in trains:
                    if str(tr.get("trainNumber", "")).strip() == train_no:
                        train_obj = tr
                        break
                if train_obj:
                    break
        elif isinstance(body, dict):
            train_obj = body

        if not train_obj:
            raise TrainProviderError(f"Train {train_no} not found in RapidAPI search results.", status_code=404, provider=self.name)

        train_name = train_obj.get("trainName", f"Train {train_no}")
        source = train_obj.get("origin", "")
        destination = train_obj.get("destination", "")
        running_days = train_obj.get("runningOn", "")
        classes = train_obj.get("journeyClasses", [])
        schedule_raw = train_obj.get("schedule", [])

        stops: list[StationStop] = []
        for s in schedule_raw:
            try:
                serial = int(s.get("stnSerialNumber", len(stops) + 1))
            except Exception:
                serial = len(stops) + 1
            try:
                halt = int(s.get("haltTime", 0)) if str(s.get("haltTime", "")).isdigit() else 0
            except Exception:
                halt = 0
            try:
                day = int(s.get("dayCount", 1))
            except Exception:
                day = 1

            stops.append(
                StationStop(
                    station_code=s.get("stationCode", ""),
                    station_name=s.get("stationName", ""),
                    arrival_time=s.get("arrivalTime", "--"),
                    departure_time=s.get("departureTime", "--"),
                    distance_km=str(s.get("distance", "0")),
                    halt_minutes=halt,
                    day_count=day,
                    platform=str(s.get("expected_platform") or ""),
                    stn_serial_number=serial,
                )
            )

        if not source and stops:
            source = stops[0].station_name
        if not destination and stops:
            destination = stops[-1].station_name

        logger.debug("[RapidAPI] Normalized search for train %s: %d stops", train_no, len(stops))
        return TrainSchedule(
            train_number=train_no,
            train_name=train_name,
            source=source,
            destination=destination,
            route=stops,
            running_days=running_days,
            classes=classes,
        )

    def get_live_status(self, train_number: str, departure_date: str) -> TrainStatus:
        """Fetch and normalize live status from RapidAPI."""
        cleaned_no = str(train_number).strip()
        cleaned_date = str(departure_date).strip().replace("-", "")

        if not self.is_configured():
            raise TrainProviderError("RapidAPI key not configured.", provider=self.name)

        params = {
            "departure_date": cleaned_date,
            "isH5": "true",
            "client": "web",
            "deviceIdentifier": "Mozilla Firefox-138.0.0.0",
            "train_number": cleaned_no,
        }
        url = f"https://{self._host}/api/trains/v1/train/status"

        t0 = time.perf_counter()
        try:
            resp = requests.get(url, headers=self._get_headers(), params=params, timeout=self._timeout)
        except requests.exceptions.Timeout as exc:
            raise TrainProviderError(f"RapidAPI live status timed out ({self._timeout}s): {exc}", provider=self.name) from exc
        except Exception as exc:
            raise TrainProviderError(f"RapidAPI live status connection error: {exc}", provider=self.name) from exc

        api_latency_ms = (time.perf_counter() - t0) * 1000

        if resp.status_code == 429:
            raise TrainProviderError("RapidAPI rate limit exceeded (HTTP 429).", status_code=429, provider=self.name)
        if resp.status_code in (401, 403):
            raise TrainProviderError(f"RapidAPI authorization failed (HTTP {resp.status_code}).", status_code=resp.status_code, provider=self.name)
        if resp.status_code != 200:
            raise TrainProviderError(f"RapidAPI live status returned HTTP {resp.status_code}: {resp.text[:200]}", status_code=resp.status_code, provider=self.name)

        try:
            data = resp.json()
        except Exception as exc:
            raise TrainProviderError(f"Malformed JSON from RapidAPI: {exc}", provider=self.name) from exc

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
        body = data.get("body", {})
        if not body:
            error_msg = data.get("error") or data.get("status", {}).get("message", {}).get("message", "Empty body")
            raise TrainProviderError(f"RapidAPI returned empty body: {error_msg}", provider=self.name)

        server_ts_str = body.get("server_timestamp")
        time_of_availability = body.get("time_of_availability")
        status_msg = _strip_html(body.get("train_status_message", ""))
        current_station_code = str(body.get("current_station") or "").strip().upper()
        terminated = bool(body.get("terminated", False))
        stations_data = body.get("stations", [])

        if not stations_data:
            raise TrainProviderError(f"RapidAPI returned no station list for train {train_no}.", provider=self.name)

        # Parse data age and freshness
        now = datetime.datetime.now()
        data_age = 0.0
        provider_dt: datetime.datetime | None = None
        if server_ts_str:
            try:
                # e.g. 2026-09-13T15:23:44+05:30
                clean_ts = server_ts_str.replace("Z", "+00:00")
                parsed_ts = datetime.datetime.fromisoformat(clean_ts)
                if parsed_ts.tzinfo is not None:
                    parsed_ts = parsed_ts.astimezone().replace(tzinfo=None)
                provider_dt = parsed_ts
                diff = (now - parsed_ts).total_seconds()
                data_age = max(0.0, diff)
            except Exception as exc:
                logger.debug("Failed to parse RapidAPI server_timestamp '%s': %s", server_ts_str, exc)

        if provider_dt is None:
            # Timestamp unknown -> fallback to zero age but lower confidence
            freshness = FreshnessLevel.FRESH.value
            confidence = ConfidenceLevel.MEDIUM.value
        elif data_age <= self._stale_sec:
            freshness = FreshnessLevel.FRESH.value
            confidence = ConfidenceLevel.HIGH.value
        elif data_age <= self._expired_sec:
            freshness = FreshnessLevel.STALE.value
            confidence = ConfidenceLevel.MEDIUM.value
        else:
            freshness = FreshnessLevel.EXPIRED.value
            confidence = ConfidenceLevel.LOW.value

        # Inspect stations and determine progress
        source = stations_data[0].get("stationName", "")
        destination = stations_data[-1].get("stationName", "")

        current_station_name: str | None = None
        current_idx = -1

        for idx, st in enumerate(stations_data):
            code = st.get("stationCode", "").upper()
            if code == current_station_code:
                current_station_name = st.get("stationName") or code
                current_idx = idx
                break

        # If current station code wasn't found, find last station with actual departure/arrival
        if current_idx == -1:
            for idx in reversed(range(len(stations_data))):
                st = stations_data[idx]
                if (st.get("actual_departure_time") and st.get("actual_departure_time") != "--") or (
                    st.get("actual_arrival_time") and st.get("actual_arrival_time") != "--"
                ):
                    current_station_name = st.get("stationName")
                    current_idx = idx
                    break

        if current_idx == -1:
            current_idx = 0
            current_station_name = stations_data[0].get("stationName")

        # Stations crossed vs remaining
        stations_crossed: list[str] = []
        last_crossed_station: str | None = None
        last_reached_station: str | None = None

        for i in range(current_idx + 1):
            st = stations_data[i]
            name = st.get("stationName") or st.get("stationCode")
            if name:
                stations_crossed.append(name)
            if st.get("actual_departure_time") and st.get("actual_departure_time") != "--":
                last_crossed_station = name
            if st.get("actual_arrival_time") and st.get("actual_arrival_time") != "--":
                last_reached_station = name

        if not last_reached_station and stations_crossed:
            last_reached_station = stations_crossed[-1]
        if not last_crossed_station and len(stations_crossed) > 1:
            last_crossed_station = stations_crossed[-2]

        stations_remaining: list[str] = []
        for i in range(current_idx + 1, len(stations_data)):
            name = stations_data[i].get("stationName") or stations_data[i].get("stationCode")
            if name:
                stations_remaining.append(name)

        previous_station: str | None = stations_crossed[-2] if len(stations_crossed) >= 2 else None
        next_station: str | None = stations_remaining[0] if stations_remaining else None

        # Check if current station is a scheduled halt
        curr_obj = stations_data[current_idx]
        halt_raw = curr_obj.get("haltTime")
        is_scheduled_halt = bool(halt_raw and halt_raw not in ("--", "00:00", "0", 0))

        # Compute delay in minutes from current/latest station with actual timing
        delay_minutes: int | None = None
        delay_verified: bool = False
        delay_discrepancy_minutes: int | None = None

        sched_time_str = curr_obj.get("departureTime") or curr_obj.get("arrivalTime")
        act_time_str = curr_obj.get("actual_departure_time") or curr_obj.get("actual_arrival_time")

        sched_mins = _parse_time_to_minutes(sched_time_str)
        act_mins = _parse_time_to_minutes(act_time_str)

        if sched_mins is not None and act_mins is not None:
            delay = act_mins - sched_mins
            if delay < -720:  # rolled over midnight
                delay += 1440
            elif delay > 720:
                delay -= 1440
            delay_minutes = max(0, delay)
            delay_verified = True

            # Compare against provider-reported delay if available
            prov_delay_raw = body.get("delay")
            if prov_delay_raw is not None:
                try:
                    prov_delay_val = int(prov_delay_raw)
                    diff_mins = abs(delay_minutes - prov_delay_val)
                    if diff_mins > 10:
                        delay_discrepancy_minutes = diff_mins
                        confidence = ConfidenceLevel.MEDIUM.value
                        logger.info(
                            "[DELAY_VALIDATION] Discrepancy detected: calculated=%dm vs provider=%dm",
                            delay_minutes,
                            prov_delay_val,
                        )
                    else:
                        delay_discrepancy_minutes = diff_mins
                except Exception:
                    pass

        # Destination arrival times
        dest_obj = stations_data[-1]
        sched_dest_arrival = dest_obj.get("arrivalTime") or dest_obj.get("departureTime")
        act_dest_arrival = dest_obj.get("actual_arrival_time")
        if act_dest_arrival == "--":
            act_dest_arrival = None

        # Estimated arrival computation
        estimated_arrival: str | None = None
        eta_label = ETALabel.UNKNOWN.value

        if terminated or (current_idx == len(stations_data) - 1 and act_dest_arrival):
            status = TrainStatusType.COMPLETED.value
            estimated_arrival = act_dest_arrival or sched_dest_arrival
            eta_label = ETALabel.EXPECTED.value
        else:
            status = TrainStatusType.RUNNING.value
            if delay_minutes is not None and sched_dest_arrival:
                sched_dest_mins = _parse_time_to_minutes(sched_dest_arrival)
                if sched_dest_mins is not None:
                    est_mins = sched_dest_mins + delay_minutes
                    estimated_arrival = _minutes_to_time_str(est_mins)
                    eta_label = ETALabel.ESTIMATED.value
            elif sched_dest_arrival:
                estimated_arrival = sched_dest_arrival
                eta_label = ETALabel.SCHEDULED.value

        # Train status classification
        if delay_minutes is not None and delay_minutes > 5 and status == TrainStatusType.RUNNING.value:
            status = TrainStatusType.DELAYED.value
        elif delay_minutes is not None and delay_minutes <= 5 and status == TrainStatusType.RUNNING.value:
            status = TrainStatusType.ON_TIME.value

        # Location presentation (truthful: NO GPS claimed unless coordinates supplied)
        loc_desc = status_msg if status_msg else f"Near {current_station_name or current_station_code}"

        return TrainStatus(
            train_number=train_no,
            train_name=f"Train {train_no}",
            journey_date=departure_date,
            source=source,
            destination=destination,
            current_station=current_station_name,
            current_location=loc_desc,
            last_reached_station=last_reached_station,
            last_crossed_station=last_crossed_station,
            current_station_is_scheduled_halt=is_scheduled_halt,
            previous_station=previous_station,
            next_station=next_station,
            stations_crossed=stations_crossed,
            stations_remaining=stations_remaining,
            status=status,
            delay_minutes=delay_minutes,
            delay_verified=delay_verified,
            delay_discrepancy_minutes=delay_discrepancy_minutes,
            scheduled_arrival=sched_dest_arrival,
            scheduled_departure=stations_data[0].get("departureTime"),
            actual_arrival=act_dest_arrival,
            actual_departure=stations_data[0].get("actual_departure_time"),
            estimated_arrival=estimated_arrival,
            eta_label=eta_label,
            provider=self.name,
            provider_timestamp=server_ts_str,
            server_timestamp=server_ts_str,
            time_of_availability=time_of_availability,
            retrieved_at=datetime.datetime.now().isoformat(),
            data_age=data_age,
            freshness=freshness,
            is_live=(freshness == FreshnessLevel.FRESH.value and status != TrainStatusType.COMPLETED.value),
            is_stale=(freshness in (FreshnessLevel.STALE.value, FreshnessLevel.EXPIRED.value)),
            confidence=confidence,
            temporal_anomaly=False,
            latency_metrics=LatencyMetrics(api_latency_ms=api_latency_ms),
        )
