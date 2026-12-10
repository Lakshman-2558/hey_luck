"""SQLite-backed Device Registry repository enforcing ownership, presence, and revocation."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.core.config import get_settings
from backend.core.logging import get_logger
from backend.devices.models import DeviceRecord, DeviceStatus, DeviceType
from backend.memory.storage.database import DB_PATH, get_connection, init_db

logger = get_logger(__name__)

_UNSET: Any = object()


class DeviceRevokedError(PermissionError):
    """Raised when an operation attempts to use a revoked device."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_utc(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def normalize_uuid_device_id(raw: str | None) -> str:
    """Validate and canonicalize a UUID device_id, generating a UUID4 when omitted."""
    clean = (raw or "").strip()
    if not clean:
        return str(uuid.uuid4())
    try:
        return str(uuid.UUID(clean))
    except ValueError as exc:
        raise ValueError("Invalid device_id: must be a valid UUID.") from exc


def sanitize_device_name(name: str | None, fallback: str = "Hey Luck Device") -> str:
    clean = " ".join((name or "").strip().split())[:64]
    return clean or fallback


def sanitize_capabilities(caps: list[str] | None) -> list[str]:
    if not caps:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for item in caps:
        clean = "".join(ch for ch in str(item).strip().lower() if ch.isalnum() or ch in ("_", "-", "."))[:40]
        if clean and clean not in seen:
            seen.add(clean)
            result.append(clean)
    return result


class DeviceRegistryRepository:
    """Thread-safe SQLite repository for registered user devices."""

    def __init__(self, db_path: Path | None = None, *, offline_timeout_seconds: int | None = None) -> None:
        self._db_path = db_path or DB_PATH
        self._offline_timeout_override = offline_timeout_seconds
        self._lock = threading.RLock()
        self._last_passive_touch: dict[str, float] = {}
        init_db(self._db_path)

    @property
    def offline_timeout_seconds(self) -> int:
        if self._offline_timeout_override is not None:
            return max(5, int(self._offline_timeout_override))
        try:
            return max(5, int(get_settings().device_offline_timeout_seconds))
        except Exception:
            return 90

    def _connect(self) -> sqlite3.Connection:
        return get_connection(self._db_path)

    @staticmethod
    def _assert_owner(row_owner: str | None, expected_owner: str | None) -> None:
        if expected_owner is not None and (row_owner or "local") != expected_owner:
            raise PermissionError("Access denied: device belongs to a different owner.")

    def _compute_is_online(self, status_val: str, stored_conn: str, last_seen_at: str) -> bool:
        if status_val == DeviceStatus.REVOKED.value:
            return False
        if stored_conn == "offline":
            return False
        last_dt = _parse_utc(last_seen_at)
        if last_dt is None:
            return False
        age = (datetime.now(timezone.utc) - last_dt).total_seconds()
        return age <= float(self.offline_timeout_seconds)

    def _row_to_record(self, row: sqlite3.Row) -> DeviceRecord:
        try:
            caps = json.loads(row["capabilities_json"] or "[]")
            if not isinstance(caps, list):
                caps = []
        except Exception:
            caps = []

        status_val = str(row["status"] or "active")
        stored_conn = str(row["connection_status"] or "offline")
        last_seen = str(row["last_seen_at"])
        online = self._compute_is_online(status_val, stored_conn, last_seen)

        return DeviceRecord(
            device_id=str(row["device_id"]),
            owner_id=str(row["owner_id"] or "local"),
            device_name=str(row["device_name"]),
            device_type=DeviceType.normalize(row["device_type"]),
            platform_os=str(row["platform_os"] or ""),
            platform_arch=str(row["platform_arch"] or ""),
            app_version=str(row["app_version"] or ""),
            status=DeviceStatus.REVOKED if status_val == DeviceStatus.REVOKED.value else DeviceStatus.ACTIVE,
            connection_status="online" if online else "offline",
            is_online=online,
            capabilities=[str(c) for c in caps],
            credential_version=int(row["credential_version"] or 1),
            registered_at=str(row["registered_at"]),
            last_seen_at=last_seen,
            revoked_at=row["revoked_at"],
            revoked_reason=row["revoked_reason"],
            updated_at=str(row["updated_at"]),
        )

    def register_device(
        self,
        *,
        device_id: str | None = None,
        owner_id: str = "local",
        device_name: str | None = None,
        device_type: str | DeviceType = DeviceType.OTHER,
        platform_os: str | None = None,
        platform_arch: str | None = None,
        app_version: str | None = None,
        capabilities: list[str] | None = None,
        mark_online: bool = True,
        allow_reactivate_revoked: bool = False,
    ) -> DeviceRecord:
        """Register a new device or update an existing owned device safely."""
        clean_id = normalize_uuid_device_id(device_id)
        clean_owner = (owner_id or "local").strip() or "local"
        clean_type = (
            device_type
            if isinstance(device_type, DeviceType)
            else DeviceType.normalize(str(device_type))
        )
        clean_name = sanitize_device_name(device_name, fallback=f"Hey Luck {clean_type.value.title()}")
        clean_os = " ".join((platform_os or "").strip().split())[:64]
        clean_arch = " ".join((platform_arch or "").strip().split())[:32]
        clean_ver = " ".join((app_version or "").strip().split())[:32]
        clean_caps = sanitize_capabilities(capabilities)
        conn_state = "online" if mark_online else "offline"
        now = _utc_now_iso()

        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                existing = conn.execute(
                    "SELECT * FROM devices WHERE device_id = ?;",
                    (clean_id,),
                ).fetchone()

                if existing is not None:
                    self._assert_owner(existing["owner_id"], clean_owner)
                    if existing["status"] == DeviceStatus.REVOKED.value and not allow_reactivate_revoked:
                        conn.rollback()
                        raise DeviceRevokedError(
                            "Device has been revoked. Explicit re-pairing by owner is required."
                        )
                    new_ver = int(existing["credential_version"] or 1) + (
                        1 if existing["status"] == DeviceStatus.REVOKED.value else 0
                    )
                    merged_caps = json.dumps(clean_caps) if capabilities is not None else existing["capabilities_json"]
                    conn.execute(
                        """
                        UPDATE devices
                        SET device_name = ?,
                            device_type = ?,
                            platform_os = COALESCE(NULLIF(?, ''), platform_os),
                            platform_arch = COALESCE(NULLIF(?, ''), platform_arch),
                            app_version = COALESCE(NULLIF(?, ''), app_version),
                            status = 'active',
                            connection_status = ?,
                            capabilities_json = ?,
                            credential_version = ?,
                            last_seen_at = ?,
                            revoked_at = NULL,
                            revoked_reason = NULL,
                            updated_at = ?
                        WHERE device_id = ?;
                        """,
                        (
                            clean_name,
                            clean_type.value,
                            clean_os,
                            clean_arch,
                            clean_ver,
                            conn_state,
                            merged_caps,
                            new_ver,
                            now,
                            now,
                            clean_id,
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO devices (
                            device_id, owner_id, device_name, device_type,
                            platform_os, platform_arch, app_version,
                            status, connection_status, capabilities_json,
                            credential_version, registered_at, last_seen_at,
                            revoked_at, revoked_reason, updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, 1, ?, ?, NULL, NULL, ?);
                        """,
                        (
                            clean_id,
                            clean_owner,
                            clean_name,
                            clean_type.value,
                            clean_os,
                            clean_arch,
                            clean_ver,
                            conn_state,
                            json.dumps(clean_caps),
                            now,
                            now,
                            now,
                        ),
                    )

                row = conn.execute("SELECT * FROM devices WHERE device_id = ?;", (clean_id,)).fetchone()
                conn.commit()
                assert row is not None
                return self._row_to_record(row)

    def get_device(self, device_id: str, *, owner_id: str | None = None) -> DeviceRecord | None:
        clean = (device_id or "").strip()
        if not clean:
            return None
        with self._lock:
            with self._connect() as conn:
                row = conn.execute("SELECT * FROM devices WHERE device_id = ?;", (clean,)).fetchone()
                if row is None:
                    return None
                self._assert_owner(row["owner_id"], owner_id)
                return self._row_to_record(row)

    def list_devices(
        self,
        *,
        owner_id: str | None = None,
        include_revoked: bool = True,
    ) -> list[DeviceRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if owner_id is not None:
            clauses.append("owner_id = ?")
            params.append(owner_id)
        if not include_revoked:
            clauses.append("status = 'active'")
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            f"SELECT * FROM devices {where_sql} "
            "ORDER BY CASE status WHEN 'active' THEN 0 ELSE 1 END, last_seen_at DESC, registered_at DESC;"
        )
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(sql, params).fetchall()
                return [self._row_to_record(r) for r in rows]

    def update_device(
        self,
        device_id: str,
        *,
        owner_id: str | None = None,
        device_name: str | None = _UNSET,
        device_type: str | DeviceType | None = _UNSET,
        platform_os: str | None = _UNSET,
        platform_arch: str | None = _UNSET,
        app_version: str | None = _UNSET,
        capabilities: list[str] | None = _UNSET,
    ) -> DeviceRecord | None:
        now = _utc_now_iso()
        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                existing = conn.execute("SELECT * FROM devices WHERE device_id = ?;", (device_id,)).fetchone()
                if existing is None:
                    conn.commit()
                    return None
                self._assert_owner(existing["owner_id"], owner_id)

                updates: list[str] = ["updated_at = ?"]
                params: list[Any] = [now]

                if device_name is not _UNSET and device_name is not None:
                    clean_name = " ".join(device_name.strip().split())[:64]
                    if not clean_name:
                        raise ValueError("Device name cannot be empty.")
                    updates.append("device_name = ?")
                    params.append(clean_name)
                if device_type is not _UNSET and device_type is not None:
                    dt = (
                        device_type
                        if isinstance(device_type, DeviceType)
                        else DeviceType.normalize(str(device_type))
                    )
                    updates.append("device_type = ?")
                    params.append(dt.value)
                if platform_os is not _UNSET and platform_os is not None:
                    updates.append("platform_os = ?")
                    params.append(" ".join(platform_os.strip().split())[:64])
                if platform_arch is not _UNSET and platform_arch is not None:
                    updates.append("platform_arch = ?")
                    params.append(" ".join(platform_arch.strip().split())[:32])
                if app_version is not _UNSET and app_version is not None:
                    updates.append("app_version = ?")
                    params.append(" ".join(app_version.strip().split())[:32])
                if capabilities is not _UNSET and capabilities is not None:
                    updates.append("capabilities_json = ?")
                    params.append(json.dumps(sanitize_capabilities(capabilities)))

                params.append(device_id)
                conn.execute(f"UPDATE devices SET {', '.join(updates)} WHERE device_id = ?;", params)
                row = conn.execute("SELECT * FROM devices WHERE device_id = ?;", (device_id,)).fetchone()
                conn.commit()
                return self._row_to_record(row) if row else None

    def heartbeat(
        self,
        device_id: str,
        *,
        owner_id: str | None = None,
        connection_status: str = "online",
        capabilities: list[str] | None = None,
    ) -> DeviceRecord | None:
        """Record device presence and update ``last_seen_at`` (rejecting revoked devices)."""
        conn_val = "offline" if str(connection_status).strip().lower() == "offline" else "online"
        now = _utc_now_iso()
        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                existing = conn.execute("SELECT * FROM devices WHERE device_id = ?;", (device_id,)).fetchone()
                if existing is None:
                    conn.commit()
                    return None
                self._assert_owner(existing["owner_id"], owner_id)
                if existing["status"] == DeviceStatus.REVOKED.value:
                    conn.rollback()
                    raise DeviceRevokedError("Revoked device cannot report presence.")

                if capabilities is not None:
                    caps_json = json.dumps(sanitize_capabilities(capabilities))
                    conn.execute(
                        """
                        UPDATE devices
                        SET last_seen_at = ?, connection_status = ?, capabilities_json = ?, updated_at = ?
                        WHERE device_id = ?;
                        """,
                        (now, conn_val, caps_json, now, device_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE devices
                        SET last_seen_at = ?, connection_status = ?, updated_at = ?
                        WHERE device_id = ?;
                        """,
                        (now, conn_val, now, device_id),
                    )
                self._last_passive_touch[device_id] = time.monotonic()
                row = conn.execute("SELECT * FROM devices WHERE device_id = ?;", (device_id,)).fetchone()
                conn.commit()
                return self._row_to_record(row) if row else None

    def touch_seen_if_needed(self, device_id: str, *, min_interval_seconds: float = 10.0) -> None:
        """Throttled passive presence update during authenticated requests."""
        now_mono = time.monotonic()
        with self._lock:
            last = self._last_passive_touch.get(device_id, 0.0)
            if (now_mono - last) < min_interval_seconds:
                return
            self._last_passive_touch[device_id] = now_mono
            now = _utc_now_iso()
            try:
                with self._connect() as conn:
                    conn.execute("BEGIN IMMEDIATE;")
                    conn.execute(
                        """
                        UPDATE devices
                        SET last_seen_at = ?, connection_status = 'online', updated_at = ?
                        WHERE device_id = ? AND status = 'active';
                        """,
                        (now, now, device_id),
                    )
                    conn.commit()
            except Exception as exc:
                logger.debug("Passive device touch skipped for %s: %s", device_id, exc)

    def mark_offline(self, device_id: str, *, owner_id: str | None = None) -> DeviceRecord | None:
        """Mark an active device offline cleanly on shutdown without revoking it."""
        now = _utc_now_iso()
        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                existing = conn.execute("SELECT * FROM devices WHERE device_id = ?;", (device_id,)).fetchone()
                if existing is None:
                    conn.commit()
                    return None
                self._assert_owner(existing["owner_id"], owner_id)
                if existing["status"] == DeviceStatus.REVOKED.value:
                    conn.commit()
                    return self._row_to_record(existing)
                conn.execute(
                    "UPDATE devices SET connection_status = 'offline', updated_at = ? WHERE device_id = ?;",
                    (now, device_id),
                )
                row = conn.execute("SELECT * FROM devices WHERE device_id = ?;", (device_id,)).fetchone()
                conn.commit()
                return self._row_to_record(row) if row else None

    def rotate_credentials(self, device_id: str, *, owner_id: str | None = None) -> DeviceRecord | None:
        """Increment credential_version inside transaction, invalidating prior tokens for this device."""
        now = _utc_now_iso()
        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                existing = conn.execute("SELECT * FROM devices WHERE device_id = ?;", (device_id,)).fetchone()
                if existing is None:
                    conn.commit()
                    return None
                self._assert_owner(existing["owner_id"], owner_id)
                if existing["status"] == DeviceStatus.REVOKED.value:
                    conn.rollback()
                    raise DeviceRevokedError("Cannot rotate credentials for a revoked device.")
                new_ver = int(existing["credential_version"] or 1) + 1
                conn.execute(
                    "UPDATE devices SET credential_version = ?, updated_at = ? WHERE device_id = ?;",
                    (new_ver, now, device_id),
                )
                row = conn.execute("SELECT * FROM devices WHERE device_id = ?;", (device_id,)).fetchone()
                conn.commit()
                return self._row_to_record(row) if row else None

    def revoke_device(
        self,
        device_id: str,
        *,
        owner_id: str | None = None,
        reason: str = "Revoked by user",
    ) -> DeviceRecord | None:
        """Permanently revoke access for ``device_id`` and increment its credential version."""
        now = _utc_now_iso()
        clean_reason = " ".join((reason or "Revoked by user").strip().split())[:200]
        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                existing = conn.execute("SELECT * FROM devices WHERE device_id = ?;", (device_id,)).fetchone()
                if existing is None:
                    conn.commit()
                    return None
                self._assert_owner(existing["owner_id"], owner_id)
                new_ver = int(existing["credential_version"] or 1) + 1
                conn.execute(
                    """
                    UPDATE devices
                    SET status = 'revoked',
                        connection_status = 'offline',
                        credential_version = ?,
                        revoked_at = COALESCE(revoked_at, ?),
                        revoked_reason = ?,
                        updated_at = ?
                    WHERE device_id = ?;
                    """,
                    (new_ver, now, clean_reason, now, device_id),
                )
                row = conn.execute("SELECT * FROM devices WHERE device_id = ?;", (device_id,)).fetchone()
                conn.commit()
                return self._row_to_record(row) if row else None

    def remove_device(self, device_id: str, *, owner_id: str | None = None) -> bool:
        """Delete a device entry from the registry (sessions remain shared across remaining devices)."""
        clean = (device_id or "").strip()
        if not clean:
            return False
        with self._lock:
            self._last_passive_touch.pop(clean, None)
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                existing = conn.execute("SELECT owner_id FROM devices WHERE device_id = ?;", (clean,)).fetchone()
                if existing is None:
                    conn.commit()
                    return False
                self._assert_owner(existing["owner_id"], owner_id)
                conn.execute("DELETE FROM devices WHERE device_id = ?;", (clean,))
                conn.commit()
                return True


_global_device_registry: DeviceRegistryRepository | None = None
_registry_lock = threading.Lock()


def get_device_registry() -> DeviceRegistryRepository:
    """Return process-wide DeviceRegistryRepository singleton."""
    global _global_device_registry
    with _registry_lock:
        if _global_device_registry is None:
            _global_device_registry = DeviceRegistryRepository()
        return _global_device_registry


def reset_device_registry() -> None:
    """Reset the global DeviceRegistryRepository singleton (for tests)."""
    global _global_device_registry
    with _registry_lock:
        _global_device_registry = None
