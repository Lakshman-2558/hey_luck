"""Durable local reminders engine with offline persistence and startup recovery."""

from __future__ import annotations

import datetime
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.core.logging import get_logger
from backend.memory.storage.database import DB_PATH, get_connection

logger = get_logger(__name__)


@dataclass
class Reminder:
    id: int
    message: str
    trigger_time: str
    original_time: str
    recurrence: str | None
    status: str
    missed_notified: bool
    snooze_count: int
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "message": self.message,
            "trigger_time": self.trigger_time,
            "original_time": self.original_time,
            "recurrence": self.recurrence,
            "status": self.status,
            "missed_notified": self.missed_notified,
            "snooze_count": self.snooze_count,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


def parse_datetime_expression(expr: str | datetime.datetime) -> tuple[datetime.datetime, str | None]:
    """Parses natural time expressions or ISO strings into a concrete datetime and optional recurrence."""
    if isinstance(expr, datetime.datetime):
        return expr, None

    raw = (expr or "").strip()
    if not raw:
        raise ValueError("Time expression cannot be empty.")

    recurrence = None
    lower_expr = raw.lower()

    if "every day" in lower_expr or "daily" in lower_expr:
        recurrence = "daily"
    elif "every hour" in lower_expr or "hourly" in lower_expr:
        recurrence = "hourly"
    elif "every week" in lower_expr or "weekly" in lower_expr:
        recurrence = "weekly"
    elif "weekday" in lower_expr:
        recurrence = "weekdays"

    now = datetime.datetime.now()

    # Match: "in X minutes" / "in X mins" / "in X min"
    m_min = re.search(r"in\s+(\d+)\s*(?:minutes?|mins?)", lower_expr)
    if m_min:
        return now + datetime.timedelta(minutes=int(m_min.group(1))), recurrence

    # Match: "in X seconds" / "in X secs" / "in X s"
    m_sec = re.search(r"in\s+(\d+)\s*(?:seconds?|secs?)", lower_expr)
    if m_sec:
        return now + datetime.timedelta(seconds=int(m_sec.group(1))), recurrence

    # Match: "in X hours" / "in X hrs"
    m_hr = re.search(r"in\s+(\d+)\s*(?:hours?|hrs?)", lower_expr)
    if m_hr:
        return now + datetime.timedelta(hours=int(m_hr.group(1))), recurrence

    # Match: "tomorrow at HH:MM" or "tomorrow at H am/pm"
    if "tomorrow" in lower_expr:
        target_date = now.date() + datetime.timedelta(days=1)
        m_time = re.search(r"(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", lower_expr)
        if m_time:
            hr = int(m_time.group(1))
            mn = int(m_time.group(2) or 0)
            ampm = (m_time.group(3) or "").lower()
            if ampm == "pm" and hr < 12:
                hr += 12
            elif ampm == "am" and hr == 12:
                hr = 0
            return datetime.datetime.combine(target_date, datetime.time(hr, mn)), recurrence
        return datetime.datetime.combine(target_date, datetime.time(9, 0)), recurrence

    # Match: "at HH:MM" or "at H am/pm"
    m_time_today = re.search(r"(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)", lower_expr)
    if m_time_today:
        hr = int(m_time_today.group(1))
        mn = int(m_time_today.group(2) or 0)
        ampm = m_time_today.group(3).lower()
        if ampm == "pm" and hr < 12:
            hr += 12
        elif ampm == "am" and hr == 12:
            hr = 0
        target = datetime.datetime.combine(now.date(), datetime.time(hr, mn))
        if target <= now:
            target += datetime.timedelta(days=1)
        return target, recurrence

    # Standard ISO format fallback
    try:
        cleaned_iso = raw.replace("Z", "+00:00")
        dt = datetime.datetime.fromisoformat(cleaned_iso)
        if dt.tzinfo is not None:
            dt = dt.astimezone().replace(tzinfo=None)
        return dt, recurrence
    except Exception:
        pass

    # Generic fallback: in 10 minutes
    logger.warning("Unrecognized time expression '%s'. Defaulting to 10 minutes from now.", raw)
    return now + datetime.timedelta(minutes=10), recurrence


def compute_next_recurrence(current_dt: datetime.datetime, recurrence: str | None) -> datetime.datetime | None:
    """Computes the next future datetime occurrence for a recurring schedule."""
    if not recurrence:
        return None

    rec = recurrence.lower()
    now = datetime.datetime.now()
    next_dt = current_dt

    if rec == "hourly":
        while next_dt <= now:
            next_dt += datetime.timedelta(hours=1)
        return next_dt
    elif rec == "daily":
        while next_dt <= now:
            next_dt += datetime.timedelta(days=1)
        return next_dt
    elif rec == "weekly":
        while next_dt <= now:
            next_dt += datetime.timedelta(weeks=1)
        return next_dt
    elif rec == "weekdays":
        while True:
            next_dt += datetime.timedelta(days=1)
            if next_dt.weekday() < 5 and next_dt > now:
                break
        return next_dt

    return None


class ReminderService:
    """Local, durable reminder engine supporting offline persistence, startup recovery, and recurring schedules."""

    _instance: ReminderService | None = None
    _singleton_lock = threading.Lock()

    @classmethod
    def get_instance(cls, db_path: Path | None = None) -> ReminderService:
        with cls._singleton_lock:
            if cls._instance is None:
                cls._instance = ReminderService(db_path=db_path)
            return cls._instance

    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path = db_path or DB_PATH
        self._lock = threading.RLock()
        self._scheduler_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._on_notify_callback: Callable[[str, Reminder], None] | None = None
        self._periodic_hooks: dict[str, tuple[float, Callable[[], Any], float]] = {}
        self._ensure_table()

    def set_notification_callback(self, callback: Callable[[str, Reminder], None]) -> None:
        self._on_notify_callback = callback

    def register_periodic_hook(self, name: str, interval_seconds: float, callback: Callable[[], Any]) -> None:
        """Registers a background periodic task executed inside the existing scheduler loop."""
        with self._lock:
            self._periodic_hooks[name] = (interval_seconds, callback, 0.0)
            logger.info("[REMINDER_SCHEDULER] registered periodic hook '%s' interval=%.1fs", name, interval_seconds)

    def unregister_periodic_hook(self, name: str) -> None:
        """Removes a registered periodic task."""
        with self._lock:
            self._periodic_hooks.pop(name, None)
            logger.info("[REMINDER_SCHEDULER] unregistered periodic hook '%s'", name)

    def _ensure_table(self) -> None:
        with get_connection(self._db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS reminders (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    message         TEXT NOT NULL,
                    trigger_time    TEXT NOT NULL,
                    original_time   TEXT NOT NULL,
                    recurrence      TEXT,
                    status          TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'FIRED', 'MISSED', 'CANCELLED')),
                    missed_notified INTEGER NOT NULL DEFAULT 0 CHECK (missed_notified IN (0, 1)),
                    snooze_count    INTEGER NOT NULL DEFAULT 0,
                    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
                    updated_at      TEXT NOT NULL DEFAULT (datetime('now'))
                );
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_reminders_status ON reminders(status);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_reminders_trigger ON reminders(trigger_time);")
            conn.commit()

    def create_reminder(
        self,
        message: str,
        trigger_time: str | datetime.datetime,
        recurrence: str | None = None,
    ) -> Reminder:
        """Create and persist a new reminder in PENDING status."""
        cleaned_msg = self._sanitize_reminder_text(message)
        if not cleaned_msg:
            raise ValueError("Reminder message cannot be empty.")

        dt, parsed_rec = parse_datetime_expression(trigger_time)
        final_rec = recurrence or parsed_rec
        if final_rec is not None and str(final_rec).lower() not in {"hourly", "daily", "weekly", "weekdays"}:
            raise ValueError(f"Invalid reminder recurrence '{final_rec}'.")
        final_rec_norm = str(final_rec).lower() if final_rec else None
        trigger_iso = dt.isoformat()

        with self._lock, get_connection(self._db_path) as conn:
            cursor = conn.execute(
                """
                INSERT INTO reminders (message, trigger_time, original_time, recurrence, status, missed_notified, snooze_count)
                VALUES (?, ?, ?, ?, 'PENDING', 0, 0)
                """,
                (cleaned_msg, trigger_iso, trigger_iso, final_rec_norm),
            )
            reminder_id = cursor.lastrowid
            conn.commit()

        logger.info("[REMINDER] created id=%s time='%s' rec=%s msg='%s'", reminder_id, trigger_iso, final_rec_norm, cleaned_msg)
        self.start_scheduler()
        return self.get_reminder(reminder_id)  # type: ignore

    @staticmethod
    def _sanitize_reminder_text(text: str, *, max_len: int = 500) -> str:
        """Strip ASCII control characters and bound length for safe storage & notifications."""
        cleaned = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", str(text or ""))
        return cleaned.strip()[:max_len]

    def get_reminder(self, reminder_id: int) -> Reminder | None:
        with get_connection(self._db_path) as conn:
            row = conn.execute("SELECT * FROM reminders WHERE id = ?", (reminder_id,)).fetchone()
            if row:
                return self._row_to_reminder(row)
        return None

    def list_reminders(self, status: str | None = "PENDING") -> list[Reminder]:
        """List reminders, optionally filtered by status."""
        with get_connection(self._db_path) as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM reminders WHERE status = ? ORDER BY trigger_time ASC",
                    (status.upper(),),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM reminders ORDER BY trigger_time ASC").fetchall()
            return [self._row_to_reminder(r) for r in rows]

    def cancel_reminder(
        self,
        reminder_id: int | None = None,
        message_query: str | None = None,
        query: str | None = None,
    ) -> bool:
        """Cancel matching reminder(s) by ID or substring query."""
        search_query = message_query or query
        with self._lock, get_connection(self._db_path) as conn:
            if reminder_id is not None:
                cursor = conn.execute(
                    "UPDATE reminders SET status = 'CANCELLED', updated_at = datetime('now') WHERE id = ? AND status = 'PENDING'",
                    (reminder_id,),
                )
            elif search_query:
                cursor = conn.execute(
                    "UPDATE reminders SET status = 'CANCELLED', updated_at = datetime('now') WHERE message LIKE ? AND status = 'PENDING'",
                    (f"%{search_query.strip()}%",),
                )
            else:
                return False
            conn.commit()
            cancelled = cursor.rowcount > 0
            if cancelled:
                logger.info("[REMINDER] cancelled id=%s query='%s'", reminder_id, message_query)
            return cancelled

    def startup_recovery(self) -> list[str]:
        """Inspect all PENDING reminders upon startup and handle any overdue offline occurrences."""
        now_iso = datetime.datetime.now().isoformat()
        missed_alerts: list[str] = []

        with self._lock, get_connection(self._db_path) as conn:
            # 1. Fetch overdue PENDING reminders that occurred while offline
            rows = conn.execute(
                "SELECT * FROM reminders WHERE status = 'PENDING' AND trigger_time <= ?",
                (now_iso,),
            ).fetchall()

            for row in rows:
                r = self._row_to_reminder(row)
                # Parse formatted display time
                try:
                    dt = datetime.datetime.fromisoformat(r.original_time)
                    formatted_time = dt.strftime("%Y-%m-%d %I:%M %p")
                except Exception:
                    formatted_time = r.original_time

                alert_text = f"You missed a reminder: {r.message}, scheduled for {formatted_time}."
                missed_alerts.append(alert_text)
                logger.info("[REMINDER] startup recovery missed id=%s alert='%s'", r.id, alert_text)

                # Mark MISSED and missed_notified = 1 to never duplicate-alert
                conn.execute(
                    "UPDATE reminders SET status = 'MISSED', missed_notified = 1, updated_at = datetime('now') WHERE id = ?",
                    (r.id,),
                )

                # If recurring, advance to next occurrence in the future
                if r.recurrence:
                    try:
                        due_dt = datetime.datetime.fromisoformat(r.trigger_time)
                        next_dt = compute_next_recurrence(due_dt, r.recurrence)
                        if next_dt:
                            next_iso = next_dt.isoformat()
                            conn.execute(
                                """
                                INSERT INTO reminders (message, trigger_time, original_time, recurrence, status, missed_notified, snooze_count)
                                VALUES (?, ?, ?, ?, 'PENDING', 0, 0)
                                """,
                                (r.message, next_iso, next_iso, r.recurrence),
                            )
                            logger.info("[REMINDER] advanced recurring reminder '%s' to %s", r.message, next_iso)
                    except Exception as exc:
                        logger.warning("Failed to advance recurring reminder: %s", exc)

            conn.commit()

        # Start background evaluation for remaining and future reminders
        self.start_scheduler()

        # Trigger railway tracking startup recovery if registered/available
        try:
            from backend.integrations.railway.service import TrainTrackingService
            TrainTrackingService.get_instance(self._db_path).startup_recovery()
        except Exception as train_exc:
            logger.debug("Railway tracking startup recovery notice: %s", train_exc)

        # Dispatch alerts if callback is configured
        for alert in missed_alerts:
            self._dispatch_notification(alert)

        return missed_alerts

    def set_notify_callback(self, callback: Callable[[str, Reminder], None] | None) -> None:
        """Register callback invoked whenever a reminder triggers."""
        with self._lock:
            self._on_notify_callback = callback

    def start_scheduler(self) -> None:
        """Start local background daemon thread evaluating active reminders."""
        with self._lock:
            if self._scheduler_thread is None or not self._scheduler_thread.is_alive():
                self._stop_event.clear()
                self._scheduler_thread = threading.Thread(target=self._scheduler_loop, daemon=True)
                self._scheduler_thread.start()
                logger.info("[REMINDER] scheduler background daemon thread started.")

    def stop_scheduler(self) -> None:
        with self._lock:
            self._stop_event.set()

    def _scheduler_loop(self) -> None:
        """Continuously checks for due PENDING reminders, executes periodic tasks, and dispatches notifications."""
        while not self._stop_event.is_set():
            try:
                # In BLACKOUT mode, suppress notifications and defer firing to preserve state
                try:
                    from backend.security.manager import get_security_manager
                    if get_security_manager().is_blackout:
                        time.sleep(1.0)
                        continue
                except Exception:
                    pass

                # 1. Execute registered periodic hooks (e.g. TrainTrackingService background polling)
                now_ts = time.time()
                with self._lock:
                    hooks_snapshot = list(self._periodic_hooks.items())

                for hook_name, (interval_sec, hook_fn, last_run) in hooks_snapshot:
                    if now_ts - last_run >= interval_sec:
                        with self._lock:
                            if hook_name in self._periodic_hooks:
                                self._periodic_hooks[hook_name] = (interval_sec, hook_fn, now_ts)
                        try:
                            hook_fn()
                        except Exception as hook_exc:
                            logger.debug("Scheduler periodic hook '%s' error: %s", hook_name, hook_exc)

                # 2. Check due PENDING reminders
                now_iso = datetime.datetime.now().isoformat()
                with get_connection(self._db_path) as conn:
                    rows = conn.execute(
                        "SELECT * FROM reminders WHERE status = 'PENDING' AND trigger_time <= ?",
                        (now_iso,),
                    ).fetchall()

                    for row in rows:
                        r = self._row_to_reminder(row)
                        logger.info("[REMINDER] FIRED id=%s msg='%s'", r.id, r.message)

                        # Mark FIRED
                        conn.execute(
                            "UPDATE reminders SET status = 'FIRED', updated_at = datetime('now') WHERE id = ?",
                            (r.id,),
                        )

                        # If recurring, spawn next occurrence
                        if r.recurrence:
                            try:
                                due_dt = datetime.datetime.fromisoformat(r.trigger_time)
                                next_dt = compute_next_recurrence(due_dt, r.recurrence)
                                if next_dt:
                                    next_iso = next_dt.isoformat()
                                    conn.execute(
                                        """
                                        INSERT INTO reminders (message, trigger_time, original_time, recurrence, status, missed_notified, snooze_count)
                                        VALUES (?, ?, ?, ?, 'PENDING', 0, 0)
                                        """,
                                        (r.message, next_iso, next_iso, r.recurrence),
                                    )
                                    logger.info("[REMINDER] scheduled next recurrence for '%s' at %s", r.message, next_iso)
                            except Exception as exc:
                                logger.warning("Failed to schedule next recurrence: %s", exc)

                        conn.commit()
                        notification_msg = f"Reminder: {r.message}"
                        self._dispatch_notification(notification_msg, reminder=r)

            except Exception as exc:
                logger.debug("Reminder scheduler loop notice: %s", exc)

            time.sleep(1.0)

    def _dispatch_notification(self, text: str, reminder: Reminder | None = None) -> None:
        """Dispatches notification via registered callback and platform desktop toast."""
        try:
            from backend.security.manager import get_security_manager
            if get_security_manager().is_blackout:
                logger.info("[REMINDER] Notification suppressed due to BLACKOUT mode: '%s'", text)
                return
        except Exception:
            pass

        logger.info("[REMINDER] NOTIFICATION: %s", text)
        if self._on_notify_callback and reminder is not None:
            try:
                self._on_notify_callback(text, reminder)
            except Exception as exc:
                logger.debug("Reminder notification callback error: %s", exc)

        # Platform desktop notification (static script + environment variable; zero shell/script interpolation)
        try:
            import subprocess
            safe_notify_text = self._sanitize_reminder_text(text, max_len=256)
            if not safe_notify_text:
                return

            static_ps_script = (
                '[reflection.assembly]::loadwithpartialname("System.Windows.Forms") | Out-Null; '
                '$notify = New-Object System.Windows.Forms.NotifyIcon; '
                '$notify.Icon = [System.Drawing.SystemIcons]::Information; '
                '$notify.Visible = $True; '
                '$notify.ShowBalloonTip(5000, "Hey Luck Reminder", $env:HEY_LUCK_NOTIFY_TEXT, '
                '[System.Windows.Forms.ToolTipIcon]::Info); '
                'Start-Sleep -Seconds 1; '
                '$notify.Dispose()'
            )
            env = os.environ.copy()
            env["HEY_LUCK_NOTIFY_TEXT"] = safe_notify_text
            subprocess.Popen(
                [
                    "powershell",
                    "-NoProfile",
                    "-NonInteractive",
                    "-WindowStyle",
                    "Hidden",
                    "-Command",
                    static_ps_script,
                ],
                shell=False,
                env=env,
            )
        except Exception:
            pass

    def _row_to_reminder(self, row: sqlite3.Row) -> Reminder:
        return Reminder(
            id=row["id"],
            message=row["message"],
            trigger_time=row["trigger_time"],
            original_time=row["original_time"],
            recurrence=row["recurrence"],
            status=row["status"],
            missed_notified=bool(row["missed_notified"]),
            snooze_count=row["snooze_count"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
