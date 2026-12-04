"""Core TrainTrackingService coordinating providers, fast path, SQLite persistence, and scheduler integration."""

from __future__ import annotations

import datetime
import json
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from backend.core.config import get_settings
from backend.core.logging import get_logger
from backend.integrations.railway.change_detector import TrainChangeDetector, TrainChangeEvent, TrainEventType
from backend.integrations.railway.comparison import ProviderComparator
from backend.integrations.railway.models import (
    ConfidenceLevel,
    FreshnessLevel,
    TrainSchedule,
    TrainStatus,
    TrainStatusType,
    TrainTrackingRecord,
)
from backend.integrations.railway.provider import TrainProviderError, TrainStatusProvider
from backend.integrations.railway.rapidapi_provider import RapidAPIIndianRailwayProvider
from backend.integrations.railway.rappid_provider import RappidProvider
from backend.integrations.railway.verifier import TrainTaskVerifier
from backend.memory.storage.database import DB_PATH, get_connection

logger = get_logger(__name__)


def normalize_departure_date(date_expr: str | None) -> str:
    """Normalizes natural date strings or date expressions into YYYYMMDD format.

    Supports 'today', 'tomorrow', 'yesterday', and standard date formats.
    Raises ValueError if date cannot be determined safely.
    """
    raw = (date_expr or "").strip().lower()
    now = datetime.datetime.now()

    if not raw or raw in ("today", "now", "current"):
        return now.strftime("%Y%m%d")
    if raw == "tomorrow":
        return (now + datetime.timedelta(days=1)).strftime("%Y%m%d")
    if raw == "yesterday":
        return (now - datetime.timedelta(days=1)).strftime("%Y%m%d")

    # Pure 8-digit string: YYYYMMDD
    if re.match(r"^\d{8}$", raw):
        return raw

    # YYYY-MM-DD or YYYY/MM/DD
    m_iso = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$", raw)
    if m_iso:
        y, m, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        return f"{y:04d}{m:02d}{d:02d}"

    # DD-MM-YYYY or DD/MM/YYYY
    m_dmy = re.match(r"^(\d{1,2})[-/](\d{1,2})[-/](\d{4})$", raw)
    if m_dmy:
        d, m, y = int(m_dmy.group(1)), int(m_dmy.group(2)), int(m_dmy.group(3))
        return f"{y:04d}{m:02d}{d:02d}"

    raise ValueError(
        f"Cannot determine journey date safely from '{date_expr}'. Please specify a valid date (e.g. 'today', 'tomorrow', or 'YYYY-MM-DD')."
    )


class TrainTrackingService:
    """Provider-agnostic manager for Indian Railway train search, live status, and durable tracking."""

    _instance: TrainTrackingService | None = None

    @classmethod
    def get_instance(cls, db_path: Path | None = None) -> TrainTrackingService:
        if cls._instance is None:
            cls._instance = TrainTrackingService(db_path=db_path)
        return cls._instance

    def __init__(
        self,
        primary_provider: TrainStatusProvider | None = None,
        fallback_provider: TrainStatusProvider | None = None,
        db_path: Path | None = None,
        on_notification_callback: Callable[[str, TrainChangeEvent], None] | None = None,
    ) -> None:
        self._primary = primary_provider or RapidAPIIndianRailwayProvider()
        self._fallback = fallback_provider or RappidProvider()
        self._db_path = db_path or DB_PATH
        self._on_notify = on_notification_callback
        self._ensure_table()

    def set_notification_callback(self, callback: Callable[[str, TrainChangeEvent], None] | None) -> None:
        self._on_notify = callback

    def _ensure_table(self) -> None:
        with get_connection(self._db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS train_trackings (
                    tracking_id             TEXT PRIMARY KEY,
                    train_number            TEXT NOT NULL,
                    journey_date            TEXT NOT NULL,
                    notification_preferences TEXT NOT NULL DEFAULT '{}',
                    last_verified_status    TEXT,
                    last_check_time         TEXT,
                    last_notification_state TEXT NOT NULL DEFAULT '{}',
                    active                  INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
                    created_at              TEXT NOT NULL DEFAULT (datetime('now')),
                    updated_at              TEXT NOT NULL DEFAULT (datetime('now'))
                );
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_train_trackings_active ON train_trackings(active);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_train_trackings_train ON train_trackings(train_number);")
            conn.commit()

    # -------------------------------------------------------------------------
    # 1. Train Search
    # -------------------------------------------------------------------------
    def search_train(self, train_number: str) -> TrainSchedule:
        """Search train stops and timetable with primary (RapidAPI) and optional fallback if enabled."""
        self._check_blackout_mode()
        settings = get_settings()

        if self._primary.is_configured():
            try:
                res = self._primary.get_train_search(train_number)
                TrainTaskVerifier.verify_train_search(res)
                return res
            except Exception as exc:
                logger.warning("Primary provider train search failed: %s", exc)
                if not settings.train_rappid_enabled:
                    raise TrainProviderError(
                        f"Train {train_number} timetable could not be retrieved from RapidAPI.",
                        provider="RapidAPI",
                    ) from exc

        # Fallback to Rappid only when explicitly enabled
        if settings.train_rappid_enabled and self._fallback.is_configured():
            try:
                res = self._fallback.get_train_search(train_number)
                TrainTaskVerifier.verify_train_search(res)
                return res
            except Exception as exc:
                logger.error("Fallback provider train search failed: %s", exc)
                raise TrainProviderError(
                    f"Train {train_number} not found on any railway provider.",
                    provider="TrainTrackingService",
                ) from exc

        raise TrainProviderError(
            f"Train {train_number} search failed and no fallback provider is enabled.",
            provider="TrainTrackingService",
        )

    # -------------------------------------------------------------------------
    # 2. Live Status (Latency-Optimized Fast Path)
    # -------------------------------------------------------------------------
    def get_live_status(
        self,
        train_number: str,
        departure_date: str | None = None,
        force_comparison: bool = False,
    ) -> TrainStatus:
        """Fetch live train status using the sub-2s fast path.

        Fast path:
        1. Call primary (RapidAPI).
        2. If valid and not expired -> return immediately.
        3. If Rappid is disabled, NEVER invoke Rappid or comparison.
        4. If primary fails and Rappid is disabled -> raise clean unavailable error.
        """
        self._check_blackout_mode()
        settings = get_settings()
        date_str = normalize_departure_date(departure_date)

        t_start = time.perf_counter()

        # Concurrent comparison path only when both providers are explicitly enabled
        if force_comparison and settings.train_rappid_enabled and self._primary.is_configured() and self._fallback.is_configured():
            providers = [self._primary, self._fallback]
            results = ProviderComparator.fetch_concurrent(providers, train_number, date_str)
            p_res = results.get(self._primary.name)
            f_res = results.get(self._fallback.name)

            p_status = p_res if isinstance(p_res, TrainStatus) else None
            f_status = f_res if isinstance(f_res, TrainStatus) else None

            selected = ProviderComparator.compare_and_select(p_status, f_status)
            selected.latency_metrics.tool_execution_ms = (time.perf_counter() - t_start) * 1000
            TrainTaskVerifier.verify_live_status(selected)
            return selected

        # Standard Path: Primary (RapidAPI)
        primary_status: TrainStatus | None = None
        primary_exc: Exception | None = None

        if self._primary.is_configured():
            try:
                primary_status = self._primary.get_live_status(train_number, date_str)
                # Check if genuinely usable and not expired
                if primary_status.freshness != FreshnessLevel.EXPIRED.value and primary_status.current_station:
                    primary_status.latency_metrics.tool_execution_ms = (time.perf_counter() - t_start) * 1000
                    TrainTaskVerifier.verify_live_status(primary_status)
                    return primary_status

                if not settings.train_rappid_enabled:
                    # Return primary status despite stale condition if fallback is disabled
                    primary_status.latency_metrics.tool_execution_ms = (time.perf_counter() - t_start) * 1000
                    return primary_status

                logger.warning(
                    "[TRAIN_FAST_PATH] Primary status returned stale/incomplete (freshness=%s, station=%s), trying fallback.",
                    primary_status.freshness,
                    primary_status.current_station,
                )
            except Exception as exc:
                primary_exc = exc
                logger.warning("[TRAIN_FAST_PATH] Primary provider live status failed: %s", exc)
                if not settings.train_rappid_enabled:
                    raise TrainProviderError(
                        "Live train data is temporarily unavailable. I’ll try again on the next monitoring cycle.",
                        provider="RapidAPI",
                    ) from exc

        # Fallback to Rappid only when explicitly enabled
        if settings.train_rappid_enabled and self._fallback.is_configured():
            try:
                fallback_status = self._fallback.get_live_status(train_number, date_str)
                if primary_status is not None:
                    selected = ProviderComparator.compare_and_select(primary_status, fallback_status)
                else:
                    selected = fallback_status

                selected.latency_metrics.tool_execution_ms = (time.perf_counter() - t_start) * 1000
                TrainTaskVerifier.verify_live_status(selected)
                return selected
            except Exception as fb_exc:
                if primary_status is not None:
                    primary_status.latency_metrics.tool_execution_ms = (time.perf_counter() - t_start) * 1000
                    return primary_status
                logger.error("[TRAIN_STATUS] Both providers failed: primary=%s, fallback=%s", primary_exc, fb_exc)
                raise TrainProviderError(
                    f"Live status for train {train_number} is currently UNAVAILABLE across all railway providers.",
                    provider="TrainTrackingService",
                ) from fb_exc

        if primary_status is not None:
            primary_status.latency_metrics.tool_execution_ms = (time.perf_counter() - t_start) * 1000
            return primary_status

        raise TrainProviderError(
            "Live train data is temporarily unavailable. I’ll try again on the next monitoring cycle.",
            provider="RapidAPI",
        )

    # -------------------------------------------------------------------------
    # 3. Durable Tracking Lifecycle (Persisted in SQLite)
    # -------------------------------------------------------------------------
    def _validate_temporal_progression(self, previous: TrainStatus | None, current: TrainStatus) -> bool:
        """Validates that train station progression does not move backwards along the route.

        Returns True if progression is consistent, or False if an anomalous backwards jump was detected.
        """
        if not previous or not previous.current_station or not current.current_station:
            return True

        prev_st = previous.current_station.strip().lower()
        curr_st = current.current_station.strip().lower()

        if prev_st == curr_st:
            return True

        if current.stations_crossed:
            crossed_lower = [s.strip().lower() for s in current.stations_crossed]
            if prev_st in crossed_lower and curr_st in crossed_lower:
                prev_idx = crossed_lower.index(prev_st)
                curr_idx = crossed_lower.index(curr_st)
                if curr_idx < prev_idx:
                    logger.warning(
                        "[TEMPORAL_ANOMALY] Train %s moved backwards from '%s' (idx %d) to '%s' (idx %d)!",
                        current.train_number,
                        previous.current_station,
                        prev_idx,
                        current.current_station,
                        curr_idx,
                    )
                    return False

        return True

    def start_tracking(
        self,
        train_number: str,
        departure_date: str | None = None,
        stations_to_notify: list[str] | None = None,
        notify_crossings: bool = True,
        notify_on_delay: bool = True,
    ) -> TrainTrackingRecord:
        """Starts background tracking of a train, persisting state to SQLite."""
        self._check_blackout_mode()
        date_str = normalize_departure_date(departure_date)
        clean_no = str(train_number).strip()

        # Check initial live status to verify train and capture starting point
        initial_status = self.get_live_status(clean_no, date_str)

        prefs = {
            "stations_to_notify": stations_to_notify or [],
            "notify_crossings": notify_crossings,
            "notify_on_delay": notify_on_delay,
        }
        now_iso = datetime.datetime.now().isoformat()
        tracking_id = f"TRK-{clean_no}-{uuid.uuid4().hex[:8].upper()}"

        # Check if train has already completed today's journey
        is_already_completed = (
            initial_status.status == TrainStatusType.COMPLETED.value
            or (
                initial_status.destination
                and initial_status.current_station
                and initial_status.destination.strip().lower() in initial_status.current_station.strip().lower()
            )
            or (len(initial_status.stations_remaining) == 0 and len(initial_status.stations_crossed) > 0)
        )

        if is_already_completed:
            logger.info(
                "[TRAIN_TRACKING] Train %s has already completed its journey to %s. Not creating active tracker.",
                clean_no,
                initial_status.destination,
            )
            return TrainTrackingRecord(
                tracking_id=f"TRK-{clean_no}-COMPLETED",
                train_number=clean_no,
                journey_date=date_str,
                notification_preferences=prefs,
                last_verified_status=initial_status,
                last_check_time=now_iso,
                last_notification_state={"dest_alerted": True, "already_completed": True},
                active=False,
                created_at=now_iso,
                updated_at=now_iso,
            )

        init_notification_state: dict[str, Any] = {
            "notified_stations": [initial_status.current_station.lower()] if initial_status.current_station else [],
            "last_delay_minutes": initial_status.delay_minutes,
            "last_eta": initial_status.estimated_arrival,
        }

        with get_connection(self._db_path) as conn:
            conn.execute(
                """
                INSERT INTO train_trackings (
                    tracking_id, train_number, journey_date, notification_preferences,
                    last_verified_status, last_check_time, last_notification_state, active
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    tracking_id,
                    clean_no,
                    date_str,
                    json.dumps(prefs),
                    json.dumps(initial_status.to_dict()),
                    now_iso,
                    json.dumps(init_notification_state),
                ),
            )
            conn.commit()

        # Connect to existing reminder scheduler periodic hook
        self._ensure_scheduler_hook()

        record = TrainTrackingRecord(
            tracking_id=tracking_id,
            train_number=clean_no,
            journey_date=date_str,
            notification_preferences=prefs,
            last_verified_status=initial_status,
            last_check_time=now_iso,
            last_notification_state=init_notification_state,
            active=True,
            created_at=now_iso,
            updated_at=now_iso,
        )
        logger.info("[TRAIN_TRACKING] Started tracking id=%s train=%s date=%s", tracking_id, clean_no, date_str)
        return record

    def stop_tracking(self, tracking_id: str = "", train_number: str = "") -> bool:
        """Deactivates tracking by tracking_id or train_number."""
        with get_connection(self._db_path) as conn:
            if tracking_id:
                cursor = conn.execute(
                    "UPDATE train_trackings SET active = 0, updated_at = datetime('now') WHERE tracking_id = ? AND active = 1",
                    (tracking_id.strip(),),
                )
            elif train_number:
                cursor = conn.execute(
                    "UPDATE train_trackings SET active = 0, updated_at = datetime('now') WHERE train_number = ? AND active = 1",
                    (str(train_number).strip(),),
                )
            else:
                return False
            conn.commit()
            stopped = cursor.rowcount > 0
            if stopped:
                logger.info("[TRAIN_TRACKING] Stopped tracking id=%s train=%s", tracking_id, train_number)
                self._check_and_cleanup_hook()
            return stopped

    def get_tracking(self, tracking_id: str = "", train_number: str = "") -> TrainTrackingRecord | None:
        """Fetches tracking record by tracking_id or train_number."""
        with get_connection(self._db_path) as conn:
            if tracking_id:
                row = conn.execute("SELECT * FROM train_trackings WHERE tracking_id = ?", (tracking_id.strip(),)).fetchone()
            elif train_number:
                row = conn.execute(
                    "SELECT * FROM train_trackings WHERE train_number = ? ORDER BY created_at DESC LIMIT 1",
                    (str(train_number).strip(),),
                ).fetchone()
            else:
                return None

            if row:
                return self._row_to_record(row)
        return None

    def list_trackings(self, active_only: bool = True) -> list[TrainTrackingRecord]:
        """Lists tracked trains."""
        with get_connection(self._db_path) as conn:
            if active_only:
                rows = conn.execute("SELECT * FROM train_trackings WHERE active = 1 ORDER BY created_at DESC").fetchall()
            else:
                rows = conn.execute("SELECT * FROM train_trackings ORDER BY created_at DESC").fetchall()
            return [self._row_to_record(r) for r in rows]

    # -------------------------------------------------------------------------
    # 4. Background Monitoring & Scheduler Hook
    # -------------------------------------------------------------------------
    def _ensure_scheduler_hook(self) -> None:
        """Registers periodic hook with the existing ReminderService scheduler."""
        try:
            from backend.services.reminder_service import ReminderService
            rs = ReminderService.get_instance(self._db_path)
            settings = get_settings()
            interval = settings.train_poll_interval_seconds
            rs.register_periodic_hook("train_tracking", interval, self.poll_active_trackings)
            rs.start_scheduler()
        except Exception as exc:
            logger.debug("Failed to register train tracking hook with ReminderService: %s", exc)

    def _check_and_cleanup_hook(self) -> None:
        """Unregisters periodic hook from ReminderService if no active trackings remain."""
        try:
            active = self.list_trackings(active_only=True)
            if not active:
                from backend.services.reminder_service import ReminderService
                rs = ReminderService.get_instance(self._db_path)
                rs.unregister_periodic_hook("train_tracking")
                logger.info("[TRAIN_TRACKING] No active trackings remain. Unregistered periodic hook from ReminderService.")
        except Exception as exc:
            logger.debug("Hook cleanup notice: %s", exc)

    def poll_active_trackings(self) -> list[TrainChangeEvent]:
        """Evaluates active train trackings, detects state changes, and dispatches notifications."""
        # Suppress in blackout
        try:
            from backend.security.manager import get_security_manager
            if get_security_manager().is_blackout:
                logger.info("[TRAIN_TRACKING] Polling suppressed due to BLACKOUT mode.")
                return []
        except Exception:
            pass

        active_records = self.list_trackings(active_only=True)
        if not active_records:
            self._check_and_cleanup_hook()
            return []

        all_events: list[TrainChangeEvent] = []
        now_iso = datetime.datetime.now().isoformat()

        for rec in active_records:
            try:
                # Fast path status query
                try:
                    current_status = self.get_live_status(rec.train_number, rec.journey_date)
                except Exception as status_err:
                    logger.warning(
                        "[TRAIN_TRACKING] Live status check failed for %s (%s): %s. Will retry on next cycle.",
                        rec.tracking_id,
                        rec.train_number,
                        status_err,
                    )
                    continue

                # Temporal progression check: reject backwards jumps
                if not self._validate_temporal_progression(rec.last_verified_status, current_status):
                    current_status.temporal_anomaly = True
                    logger.warning(
                        "[TRAIN_TRACKING] Anomaly: train %s moved backwards. Retaining previous verified state.",
                        rec.train_number,
                    )
                    # Persist check time but do not adopt anomalous location as verified
                    with get_connection(self._db_path) as conn:
                        conn.execute(
                            "UPDATE train_trackings SET last_check_time = ?, updated_at = datetime('now') WHERE tracking_id = ?",
                            (now_iso, rec.tracking_id),
                        )
                        conn.commit()
                    continue

                events, updated_state = TrainChangeDetector.detect_changes(
                    previous=rec.last_verified_status,
                    current=current_status,
                    last_notification_state=rec.last_notification_state,
                    notification_preferences=rec.notification_preferences,
                )

                # If destination reached -> auto-stop tracking
                is_completed = any(e.event_type == TrainEventType.DESTINATION_REACHED for e in events)
                new_active = 0 if is_completed else 1

                # Update database
                with get_connection(self._db_path) as conn:
                    conn.execute(
                        """
                        UPDATE train_trackings
                        SET last_verified_status = ?,
                            last_check_time = ?,
                            last_notification_state = ?,
                            active = ?,
                            updated_at = datetime('now')
                        WHERE tracking_id = ?
                        """,
                        (
                            json.dumps(current_status.to_dict()),
                            now_iso,
                            json.dumps(updated_state),
                            new_active,
                            rec.tracking_id,
                        ),
                    )
                    conn.commit()

                # Dispatch notifications for generated events
                for event in events:
                    notif_text = self._format_notification_text(event, current_status)
                    self._dispatch_notification(notif_text, event)
                    all_events.append(event)

            except Exception as exc:
                logger.warning("[TRAIN_TRACKING] Error polling tracking %s (%s): %s", rec.tracking_id, rec.train_number, exc)

        # Cleanup periodic hook if all trackings have now completed
        self._check_and_cleanup_hook()
        return all_events

    def startup_recovery(self) -> int:
        """Recovers active trackings after application restart and ensures scheduler hook is active."""
        active = self.list_trackings(active_only=True)
        if active:
            logger.info("[TRAIN_TRACKING] Recovered %d active train trackings upon startup.", len(active))
            self._ensure_scheduler_hook()
            # Perform a safe non-duplicating fresh status check
            try:
                self.poll_active_trackings()
            except Exception as poll_exc:
                logger.debug("Startup status check exception: %s", poll_exc)
        return len(active)

    def _format_notification_text(self, event: TrainChangeEvent, status: TrainStatus) -> str:
        """Builds truthful, natural language notification messages."""
        if event.event_type == TrainEventType.DESTINATION_REACHED:
            return f"Train {status.train_number} has reached its destination. Tracking has been stopped."

        if event.event_type == TrainEventType.DATA_STALE:
            age_mins = int(status.data_age / 60)
            return f"Train {status.train_number} tracking is active, but the latest railway data is {age_mins} minutes old. I’ll continue checking for a fresh update."

        if event.event_type == TrainEventType.NEXT_STATION_CHANGED:
            parts = [f"Train {status.train_number} next station is now {status.next_station}."]
        elif event.event_type in (TrainEventType.SIGNIFICANT_DELAY, TrainEventType.DELAY_INCREASED, TrainEventType.DELAY_DECREASED):
            parts = [f"Train {status.train_number} delay update: {event.description}"]
        else:
            parts = [f"Train {status.train_number} has crossed {status.current_station}."]
        if status.delay_minutes is not None:
            if status.delay_minutes > 0:
                parts.append(f"Delay: {status.delay_minutes} minutes.")
            else:
                parts.append("Running on time.")
        if status.next_station:
            parts.append(f"Next station: {status.next_station}.")
        if status.estimated_arrival:
            parts.append(f"Expected destination arrival: {status.estimated_arrival}.")

        if status.data_age > 60:
            age_mins = int(status.data_age / 60)
            parts.append(f"Railway data updated {age_mins} minutes ago.")
        else:
            parts.append("Railway data updated just now.")

        if status.conflict_metadata:
            parts.append("Railway data sources currently disagree. I'm using the freshest verified update.")

        return " ".join(parts)

    def _dispatch_notification(self, message: str, event: TrainChangeEvent) -> None:
        """Dispatches notification to callback and platform desktop notification."""
        # Suppress in blackout
        try:
            from backend.security.manager import get_security_manager
            if get_security_manager().is_blackout:
                logger.info("[TRAIN_TRACKING] Notification suppressed in BLACKOUT mode: %s", message)
                return
        except Exception:
            pass

        logger.info("[TRAIN_NOTIFICATION] %s", message)

        if self._on_notify:
            try:
                self._on_notify(message, event)
            except Exception as exc:
                logger.debug("Train notification callback error: %s", exc)

        # Platform desktop notification
        try:
            from backend.platform.manager import get_platform_manager
            notif = get_platform_manager().get_notification_platform()
            if notif:
                notif.show_notification(title=f"Train {event.train_number} Update", message=message)
        except Exception as exc:
            logger.debug("Desktop notification platform dispatch error: %s", exc)

    def _check_blackout_mode(self) -> None:
        try:
            from backend.security.manager import get_security_manager
            if get_security_manager().is_blackout:
                raise PermissionError("Railway network operations are blocked while BLACKOUT privacy mode is active.")
        except ImportError:
            pass

    def _row_to_record(self, row: sqlite3.Row) -> TrainTrackingRecord:
        status_dict = json.loads(row["last_verified_status"]) if row["last_verified_status"] else None
        status = TrainStatus.from_dict(status_dict) if status_dict else None
        prefs = json.loads(row["notification_preferences"]) if row["notification_preferences"] else {}
        notif_state = json.loads(row["last_notification_state"]) if row["last_notification_state"] else {}

        return TrainTrackingRecord(
            tracking_id=row["tracking_id"],
            train_number=row["train_number"],
            journey_date=row["journey_date"],
            notification_preferences=prefs,
            last_verified_status=status,
            last_check_time=row["last_check_time"],
            last_notification_state=notif_state,
            active=bool(row["active"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
