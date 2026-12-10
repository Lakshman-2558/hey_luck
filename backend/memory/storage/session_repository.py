"""SQLite repository for persistent conversation sessions, turns, and task state.

Keeps raw transcripts, safe session execution snapshots, and task state strictly
separate from long-term extracted facts in ``MemoryRepository``.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from backend.memory.models.schemas import ConversationTurn
from backend.memory.storage.database import DB_PATH, get_connection, init_db

logger = logging.getLogger(__name__)

_UNSET: Any = object()


class ActiveTaskConflictError(RuntimeError):
    """Raised when attempting to delete a session that currently has an executing task."""

_SENSITIVE_KEYS = frozenset(
    {
        "token",
        "access_token",
        "refresh_token",
        "api_key",
        "secret",
        "password",
        "pin",
        "authorization",
        "raw_token",
        "raw_audio",
        "audio_bytes",
        "last_camera_image_bytes",
        "_active_word_doc_obj",
        "_active_ppt_pres_obj",
        "_mock_playback_signal",
    }
)


def _utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp with microsecond precision."""
    return datetime.now(timezone.utc).isoformat()


def _sanitize_json_value(value: Any) -> Any:
    """Strip secrets, binary blobs, and non-serializable objects before DB persistence."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, bytes):
        return None
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if key_str.lower() in _SENSITIVE_KEYS or key_str.startswith("_"):
                continue
            sanitized = _sanitize_json_value(v)
            if sanitized is not None or v is None:
                cleaned[key_str] = sanitized
        return cleaned
    if isinstance(value, (list, tuple)):
        return [_sanitize_json_value(item) for item in value if not isinstance(item, bytes)]
    if hasattr(value, "model_dump"):
        return _sanitize_json_value(value.model_dump())
    return str(value)


def _safe_json_dumps(data: Any) -> str | None:
    if data is None:
        return None
    sanitized = _sanitize_json_value(data)
    return json.dumps(sanitized, ensure_ascii=False, separators=(",", ":"))


def _safe_json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _derive_session_title(content: str, max_len: int = 60) -> str | None:
    cleaned = " ".join((content or "").strip().split())
    if not cleaned:
        return None
    if len(cleaned) <= max_len:
        return cleaned
    return f"{cleaned[: max_len - 3].rstrip()}..."


class SessionRecord(BaseModel):
    """Persistent session metadata stored in SQLite."""

    session_id: str
    owner_id: str = "local"
    device_id: str | None = None
    title: str | None = None
    status: str = "active"
    started_at: str
    ended_at: str | None = None
    last_activity_at: str
    summary: str | None = None
    context_snapshot: dict[str, Any] = Field(default_factory=dict)
    pending_confirmation: dict[str, Any] | None = None
    updated_at: str


class SessionRepository:
    """Thread-safe SQLite repository for sessions, turns, and task execution state."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path = db_path or DB_PATH
        self._lock = threading.RLock()
        init_db(self._db_path)

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _connect(self) -> sqlite3.Connection:
        return get_connection(self._db_path)

    @staticmethod
    def _row_to_session(row: sqlite3.Row) -> SessionRecord:
        keys = set(row.keys())
        ctx = _safe_json_loads(row["context_json"], {}) if "context_json" in keys else {}
        pending = (
            _safe_json_loads(row["pending_confirmation_json"], None)
            if "pending_confirmation_json" in keys
            else None
        )
        started_at = str(row["started_at"])
        last_activity = str(row["last_activity_at"] or started_at) if "last_activity_at" in keys else started_at
        updated_at = str(row["updated_at"] or last_activity) if "updated_at" in keys else last_activity
        return SessionRecord(
            session_id=str(row["id"]),
            owner_id=str(row["owner_id"] or "local") if "owner_id" in keys else "local",
            device_id=row["device_id"] if "device_id" in keys else None,
            title=row["title"] if "title" in keys else None,
            status=str(row["status"] or "active") if "status" in keys else "active",
            started_at=started_at,
            ended_at=row["ended_at"],
            last_activity_at=last_activity,
            summary=row["summary"],
            context_snapshot=ctx if isinstance(ctx, dict) else {},
            pending_confirmation=pending if isinstance(pending, dict) else None,
            updated_at=updated_at,
        )

    @staticmethod
    def _row_to_turn(row: sqlite3.Row) -> ConversationTurn:
        created_raw = str(row["created_at"])
        try:
            ts = datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
        except ValueError:
            ts = datetime.now()
        return ConversationTurn(
            role=row["role"],
            content=row["content"],
            session_id=row["session_id"],
            timestamp=ts,
        )

    @staticmethod
    def _row_to_task_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "task_id": str(row["task_id"]),
            "session_id": str(row["session_id"]),
            "execution_id": str(row["execution_id"]),
            "owner_id": str(row["owner_id"] or "local"),
            "user_request": str(row["user_request"]),
            "state": str(row["state"]),
            "acknowledgment": str(row["acknowledgment"] or ""),
            "clarification_question": row["clarification_question"],
            "progress_steps": _safe_json_loads(row["progress_steps_json"], []),
            "tools_executed": _safe_json_loads(row["tools_executed_json"], []),
            "completed_steps": _safe_json_loads(row["completed_steps_json"], []),
            "result": row["result"],
            "error": row["error"],
            "cancelled": bool(row["cancelled"]),
            "needs_reconciliation": bool(row["needs_reconciliation"]),
            "non_idempotent_in_flight": bool(row["non_idempotent_in_flight"]),
            "reconciled": bool(row["reconciled"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    @staticmethod
    def _assert_owner(row_owner: str | None, expected_owner: str | None) -> None:
        if expected_owner is not None and (row_owner or "local") != expected_owner:
            raise PermissionError("Access denied: session belongs to a different owner.")

    # ── Session CRUD ──────────────────────────────────────────────────────────

    def create_session(
        self,
        session_id: str | None = None,
        *,
        owner_id: str = "local",
        device_id: str | None = None,
        title: str | None = None,
        summary: str | None = None,
        status: str = "active",
        context_snapshot: dict[str, Any] | None = None,
    ) -> SessionRecord:
        sid = (session_id or "").strip() or uuid.uuid4().hex
        now = _utc_now_iso()
        clean_owner = (owner_id or "local").strip() or "local"
        clean_device = (device_id or "").strip() or None
        clean_status = status if status in ("active", "archived", "ended") else "active"
        ctx_json = _safe_json_dumps(context_snapshot) if context_snapshot is not None else None

        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                existing = conn.execute("SELECT * FROM sessions WHERE id = ?;", (sid,)).fetchone()
                if existing is not None:
                    self._assert_owner(existing["owner_id"], clean_owner)
                    conn.commit()
                    return self._row_to_session(existing)

                conn.execute(
                    """
                    INSERT INTO sessions (
                        id, owner_id, device_id, title, status, started_at, ended_at,
                        last_activity_at, summary, context_json, pending_confirmation_json, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, NULL, ?);
                    """,
                    (sid, clean_owner, clean_device, title, clean_status, now, now, summary, ctx_json, now),
                )
                row = conn.execute("SELECT * FROM sessions WHERE id = ?;", (sid,)).fetchone()
                conn.commit()
                assert row is not None
                return self._row_to_session(row)

    def get_session(self, session_id: str, *, owner_id: str | None = None) -> SessionRecord | None:
        sid = (session_id or "").strip()
        if not sid:
            return None
        with self._lock:
            with self._connect() as conn:
                row = conn.execute("SELECT * FROM sessions WHERE id = ?;", (sid,)).fetchone()
                if row is None:
                    return None
                self._assert_owner(row["owner_id"], owner_id)
                return self._row_to_session(row)

    def ensure_session(
        self,
        session_id: str,
        *,
        owner_id: str = "local",
        device_id: str | None = None,
        title: str | None = None,
    ) -> SessionRecord:
        sid = (session_id or "").strip() or uuid.uuid4().hex
        clean_owner = (owner_id or "local").strip() or "local"
        clean_device = (device_id or "").strip() or None
        now = _utc_now_iso()
        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                existing = conn.execute("SELECT * FROM sessions WHERE id = ?;", (sid,)).fetchone()
                if existing is not None:
                    self._assert_owner(existing["owner_id"], clean_owner)
                    conn.commit()
                    return self._row_to_session(existing)
                conn.execute(
                    """
                    INSERT INTO sessions (
                        id, owner_id, device_id, title, status, started_at, ended_at,
                        last_activity_at, summary, context_json, pending_confirmation_json, updated_at
                    )
                    VALUES (?, ?, ?, ?, 'active', ?, NULL, ?, NULL, NULL, NULL, ?);
                    """,
                    (sid, clean_owner, clean_device, title, now, now, now),
                )
                row = conn.execute("SELECT * FROM sessions WHERE id = ?;", (sid,)).fetchone()
                conn.commit()
                assert row is not None
                return self._row_to_session(row)

    def list_sessions(
        self,
        *,
        owner_id: str | None = None,
        status: str | None = None,
        include_archived: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> list[SessionRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if owner_id is not None:
            clauses.append("owner_id = ?")
            params.append(owner_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        elif not include_archived:
            clauses.append("status = 'active'")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            f"SELECT * FROM sessions {where_sql} "
            "ORDER BY COALESCE(last_activity_at, started_at) DESC, started_at DESC, rowid DESC "
            "LIMIT ? OFFSET ?;"
        )
        params.extend([max(1, min(int(limit), 200)), max(0, int(offset))])
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(sql, params).fetchall()
                return [self._row_to_session(r) for r in rows]

    def list_archived_sessions(
        self,
        *,
        owner_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[SessionRecord]:
        """List only archived sessions ordered by most recent activity."""
        return self.list_sessions(
            owner_id=owner_id,
            status="archived",
            include_archived=True,
            limit=limit,
            offset=offset,
        )

    def update_session(
        self,
        session_id: str,
        *,
        owner_id: str | None = None,
        title: str | None = _UNSET,
        status: str | None = _UNSET,
        summary: str | None = _UNSET,
        ended_at: str | None = _UNSET,
        context_snapshot: dict[str, Any] | None = _UNSET,
        pending_confirmation: dict[str, Any] | None = _UNSET,
        touch_activity: bool = True,
    ) -> SessionRecord | None:
        now = _utc_now_iso()
        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                existing = conn.execute("SELECT * FROM sessions WHERE id = ?;", (session_id,)).fetchone()
                if existing is None:
                    conn.commit()
                    return None
                self._assert_owner(existing["owner_id"], owner_id)

                updates: list[str] = ["updated_at = ?"]
                params: list[Any] = [now]
                if touch_activity:
                    updates.append("last_activity_at = ?")
                    params.append(now)
                if title is not _UNSET:
                    updates.append("title = ?")
                    params.append(title)
                if status is not _UNSET and status in ("active", "archived", "ended"):
                    updates.append("status = ?")
                    params.append(status)
                if summary is not _UNSET:
                    updates.append("summary = ?")
                    params.append(summary)
                if ended_at is not _UNSET:
                    updates.append("ended_at = ?")
                    params.append(ended_at)
                if context_snapshot is not _UNSET:
                    updates.append("context_json = ?")
                    params.append(_safe_json_dumps(context_snapshot))
                if pending_confirmation is not _UNSET:
                    updates.append("pending_confirmation_json = ?")
                    params.append(_safe_json_dumps(pending_confirmation))

                params.append(session_id)
                conn.execute(f"UPDATE sessions SET {', '.join(updates)} WHERE id = ?;", params)
                row = conn.execute("SELECT * FROM sessions WHERE id = ?;", (session_id,)).fetchone()
                conn.commit()
                return self._row_to_session(row) if row else None

    def touch_session(self, session_id: str, *, owner_id: str | None = None) -> SessionRecord | None:
        return self.update_session(session_id, owner_id=owner_id, touch_activity=True)

    def archive_session(
        self,
        session_id: str,
        *,
        owner_id: str | None = None,
        status: str = "archived",
    ) -> SessionRecord | None:
        target_status = "ended" if status == "ended" else "archived"
        now = _utc_now_iso()
        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                existing = conn.execute("SELECT * FROM sessions WHERE id = ?;", (session_id,)).fetchone()
                if existing is None:
                    conn.commit()
                    return None
                self._assert_owner(existing["owner_id"], owner_id)
                if existing["status"] == target_status:
                    conn.commit()
                    return self._row_to_session(existing)
                ended_at = now if target_status == "ended" else existing["ended_at"]
                conn.execute(
                    "UPDATE sessions SET status = ?, ended_at = ?, updated_at = ? WHERE id = ?;",
                    (target_status, ended_at, now, session_id),
                )
                row = conn.execute("SELECT * FROM sessions WHERE id = ?;", (session_id,)).fetchone()
                conn.commit()
                return self._row_to_session(row) if row else None

    def unarchive_session(
        self,
        session_id: str,
        *,
        owner_id: str | None = None,
    ) -> SessionRecord | None:
        """Restore an archived (or ended) session to active without altering turns or IDs."""
        now = _utc_now_iso()
        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                existing = conn.execute("SELECT * FROM sessions WHERE id = ?;", (session_id,)).fetchone()
                if existing is None:
                    conn.commit()
                    return None
                self._assert_owner(existing["owner_id"], owner_id)
                if existing["status"] == "active":
                    conn.commit()
                    return self._row_to_session(existing)
                conn.execute(
                    "UPDATE sessions SET status = 'active', ended_at = NULL, updated_at = ? WHERE id = ?;",
                    (now, session_id),
                )
                row = conn.execute("SELECT * FROM sessions WHERE id = ?;", (session_id,)).fetchone()
                conn.commit()
                return self._row_to_session(row) if row else None

    def rename_session(
        self,
        session_id: str,
        title: str,
        *,
        owner_id: str | None = None,
    ) -> SessionRecord | None:
        """Update session title while preserving timestamps, history, and ownership."""
        clean_title = " ".join((title or "").strip().split())[:120]
        if not clean_title:
            raise ValueError("Conversation title cannot be empty.")
        return self.update_session(
            session_id,
            owner_id=owner_id,
            title=clean_title,
            touch_activity=False,
        )

    def delete_session(
        self,
        session_id: str,
        *,
        owner_id: str | None = None,
    ) -> bool:
        """Permanently delete a session, its turns, and its task records inside a transaction.

        Refuses deletion with ``ActiveTaskConflictError`` if a task for this session is
        currently in ``pending`` or ``running`` state. Never deletes long-term memories.
        """
        sid = (session_id or "").strip()
        if not sid:
            return False
        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                existing = conn.execute("SELECT owner_id FROM sessions WHERE id = ?;", (sid,)).fetchone()
                if existing is None:
                    conn.commit()
                    return False
                self._assert_owner(existing["owner_id"], owner_id)

                running_task = conn.execute(
                    """
                    SELECT task_id, state FROM session_tasks
                    WHERE session_id = ? AND state IN ('pending', 'running')
                    LIMIT 1;
                    """,
                    (sid,),
                ).fetchone()
                if running_task is not None:
                    conn.rollback()
                    raise ActiveTaskConflictError(
                        f"Cannot delete session '{sid}': task '{running_task['task_id']}' is currently "
                        f"{running_task['state']}. Cancel or wait for it to finish before deleting."
                    )

                conn.execute("DELETE FROM browser_sessions WHERE session_id = ? AND owner_id = ?;", (sid, existing["owner_id"] or "local"))
                conn.execute("DELETE FROM session_tasks WHERE session_id = ?;", (sid,))
                conn.execute("DELETE FROM conversation_turns WHERE session_id = ?;", (sid,))
                conn.execute("DELETE FROM sessions WHERE id = ?;", (sid,))
                conn.commit()
                return True

    def resume_session(self, session_id: str, *, owner_id: str | None = None) -> SessionRecord | None:
        return self.update_session(
            session_id,
            owner_id=owner_id,
            status="active",
            ended_at=None,
            touch_activity=True,
        )

    # ── Turns & Idempotency ───────────────────────────────────────────────────

    def append_turn(
        self,
        session_id: str,
        role: str,
        content: str,
        *,
        owner_id: str = "local",
        client_message_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        touch_activity: bool = True,
    ) -> tuple[ConversationTurn, bool]:
        """Append a conversation turn atomically. Returns ``(turn, created)``."""
        clean_id = (client_message_id or "").strip() or None
        clean_meta = _safe_json_dumps(metadata) if metadata is not None else None
        now = _utc_now_iso()

        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                session_row = conn.execute("SELECT * FROM sessions WHERE id = ?;", (session_id,)).fetchone()
                if session_row is None:
                    title = _derive_session_title(content) if role == "user" else None
                    conn.execute(
                        """
                        INSERT INTO sessions (
                            id, owner_id, title, status, started_at, ended_at,
                            last_activity_at, summary, context_json, pending_confirmation_json, updated_at
                        )
                        VALUES (?, ?, ?, 'active', ?, NULL, ?, NULL, NULL, NULL, ?);
                        """,
                        (session_id, owner_id or "local", title, now, now, now),
                    )
                else:
                    self._assert_owner(session_row["owner_id"], owner_id)
                    if clean_id is not None:
                        existing_turn = conn.execute(
                            "SELECT * FROM conversation_turns WHERE session_id = ? AND client_message_id = ?;",
                            (session_id, clean_id),
                        ).fetchone()
                        if existing_turn is not None:
                            conn.commit()
                            return self._row_to_turn(existing_turn), False

                conn.execute(
                    """
                    INSERT INTO conversation_turns (
                        session_id, role, content, client_message_id, metadata_json, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?);
                    """,
                    (session_id, role, content, clean_id, clean_meta, now),
                )
                row_id = conn.execute("SELECT last_insert_rowid() AS id;").fetchone()["id"]

                # Populate initial title if missing on first user message, and update activity.
                title_update = ""
                params: list[Any] = [now]
                if touch_activity:
                    activity_sql = ", last_activity_at = ?"
                    params.append(now)
                else:
                    activity_sql = ""
                if role == "user":
                    derived = _derive_session_title(content)
                    if derived:
                        title_update = ", title = COALESCE(title, ?)"
                        params.append(derived)
                params.append(session_id)
                conn.execute(
                    f"UPDATE sessions SET updated_at = ?{activity_sql}{title_update} WHERE id = ?;",
                    params,
                )

                inserted = conn.execute("SELECT * FROM conversation_turns WHERE id = ?;", (row_id,)).fetchone()
                conn.commit()
                assert inserted is not None
                return self._row_to_turn(inserted), True

    def get_turn_by_client_id(self, session_id: str, client_message_id: str) -> dict[str, Any] | None:
        clean_id = (client_message_id or "").strip()
        if not clean_id:
            return None
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT * FROM conversation_turns WHERE session_id = ? AND client_message_id = ?;",
                    (session_id, clean_id),
                ).fetchone()
                if row is None:
                    return None
                return {
                    "id": int(row["id"]),
                    "session_id": str(row["session_id"]),
                    "role": str(row["role"]),
                    "content": str(row["content"]),
                    "client_message_id": row["client_message_id"],
                    "metadata": _safe_json_loads(row["metadata_json"], {}),
                    "created_at": str(row["created_at"]),
                }

    def get_reply_for_client_message(self, session_id: str, client_message_id: str) -> dict[str, Any] | None:
        """Return the persisted assistant reply linked to a prior ``client_message_id`` if present."""
        clean_id = (client_message_id or "").strip()
        if not clean_id:
            return None
        with self._lock:
            with self._connect() as conn:
                user_row = conn.execute(
                    "SELECT id FROM conversation_turns WHERE session_id = ? AND client_message_id = ?;",
                    (session_id, clean_id),
                ).fetchone()
                if user_row is None:
                    return None
                following = conn.execute(
                    """
                    SELECT * FROM conversation_turns
                    WHERE session_id = ? AND id > ? AND role = 'assistant'
                    ORDER BY id ASC;
                    """,
                    (session_id, int(user_row["id"])),
                ).fetchall()
                for row in following:
                    meta = _safe_json_loads(row["metadata_json"], {})
                    if isinstance(meta, dict) and meta.get("reply_to_client_message_id") == clean_id:
                        return {
                            "reply": str(row["content"]),
                            "tools_used": meta.get("tools_used") or [],
                            "clarification_pending": bool(meta.get("clarification_pending", False)),
                        }
                # Fallback: immediate assistant turn right after user turn with matching reply_to absent
                return None

    def get_turns(self, session_id: str, *, limit: int | None = None, owner_id: str | None = None) -> list[ConversationTurn]:
        sid = (session_id or "").strip()
        if not sid:
            return []
        with self._lock:
            with self._connect() as conn:
                if owner_id is not None:
                    session_row = conn.execute("SELECT owner_id FROM sessions WHERE id = ?;", (sid,)).fetchone()
                    if session_row is not None:
                        self._assert_owner(session_row["owner_id"], owner_id)
                if limit is not None and limit > 0:
                    rows = conn.execute(
                        """
                        SELECT * FROM (
                            SELECT * FROM conversation_turns
                            WHERE session_id = ?
                            ORDER BY id DESC
                            LIMIT ?
                        ) sub
                        ORDER BY id ASC;
                        """,
                        (sid, int(limit)),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM conversation_turns WHERE session_id = ? ORDER BY id ASC;",
                        (sid,),
                    ).fetchall()
                return [self._row_to_turn(r) for r in rows]

    def delete_turns(self, session_id: str, *, owner_id: str | None = None) -> None:
        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                if owner_id is not None:
                    session_row = conn.execute("SELECT owner_id FROM sessions WHERE id = ?;", (session_id,)).fetchone()
                    if session_row is not None:
                        self._assert_owner(session_row["owner_id"], owner_id)
                conn.execute("DELETE FROM conversation_turns WHERE session_id = ?;", (session_id,))
                conn.execute(
                    "UPDATE sessions SET pending_confirmation_json = NULL, context_json = NULL, updated_at = ? WHERE id = ?;",
                    (_utc_now_iso(), session_id),
                )
                conn.commit()

    # ── Task Persistence & Crash Reconciliation ───────────────────────────────

    def upsert_task(self, task_data: dict[str, Any]) -> dict[str, Any]:
        task_id = str(task_data["task_id"])
        session_id = str(task_data.get("session_id") or "default")
        execution_id = str(task_data.get("execution_id") or task_id)
        owner_id = str(task_data.get("owner_id") or "local")
        now = _utc_now_iso()

        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                session_row = conn.execute("SELECT owner_id FROM sessions WHERE id = ?;", (session_id,)).fetchone()
                if session_row is None:
                    conn.execute(
                        """
                        INSERT INTO sessions (
                            id, owner_id, title, status, started_at, ended_at,
                            last_activity_at, summary, context_json, pending_confirmation_json, updated_at
                        )
                        VALUES (?, ?, ?, 'active', ?, NULL, ?, NULL, NULL, NULL, ?);
                        """,
                        (
                            session_id,
                            owner_id,
                            _derive_session_title(str(task_data.get("user_request") or "")),
                            now,
                            now,
                            now,
                        ),
                    )
                else:
                    self._assert_owner(session_row["owner_id"], owner_id)

                conn.execute(
                    """
                    INSERT INTO session_tasks (
                        task_id, session_id, execution_id, owner_id, user_request, state,
                        acknowledgment, clarification_question, progress_steps_json,
                        tools_executed_json, completed_steps_json, result, error,
                        cancelled, needs_reconciliation, non_idempotent_in_flight,
                        reconciled, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(task_id) DO UPDATE SET
                        state = excluded.state,
                        acknowledgment = excluded.acknowledgment,
                        clarification_question = excluded.clarification_question,
                        progress_steps_json = excluded.progress_steps_json,
                        tools_executed_json = excluded.tools_executed_json,
                        completed_steps_json = excluded.completed_steps_json,
                        result = excluded.result,
                        error = excluded.error,
                        cancelled = excluded.cancelled,
                        needs_reconciliation = excluded.needs_reconciliation,
                        non_idempotent_in_flight = excluded.non_idempotent_in_flight,
                        reconciled = excluded.reconciled,
                        updated_at = excluded.updated_at;
                    """,
                    (
                        task_id,
                        session_id,
                        execution_id,
                        owner_id,
                        str(task_data.get("user_request") or ""),
                        str(task_data.get("state") or "pending"),
                        str(task_data.get("acknowledgment") or ""),
                        task_data.get("clarification_question"),
                        _safe_json_dumps(task_data.get("progress_steps") or []) or "[]",
                        _safe_json_dumps(task_data.get("tools_executed") or []) or "[]",
                        _safe_json_dumps(task_data.get("completed_steps") or []) or "[]",
                        task_data.get("result"),
                        task_data.get("error"),
                        int(bool(task_data.get("cancelled", False))),
                        int(bool(task_data.get("needs_reconciliation", False))),
                        int(bool(task_data.get("non_idempotent_in_flight", False))),
                        int(bool(task_data.get("reconciled", False))),
                        str(task_data.get("created_at") or now),
                        now,
                    ),
                )
                conn.execute(
                    "UPDATE sessions SET last_activity_at = ?, updated_at = ? WHERE id = ?;",
                    (now, now, session_id),
                )
                row = conn.execute("SELECT * FROM session_tasks WHERE task_id = ?;", (task_id,)).fetchone()
                conn.commit()
                assert row is not None
                return self._row_to_task_dict(row)

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            with self._connect() as conn:
                row = conn.execute("SELECT * FROM session_tasks WHERE task_id = ?;", (task_id,)).fetchone()
                return self._row_to_task_dict(row) if row else None

    def get_latest_task(
        self,
        session_id: str,
        *,
        states: tuple[str, ...] | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            with self._connect() as conn:
                if states:
                    placeholders = ", ".join("?" for _ in states)
                    row = conn.execute(
                        f"""
                        SELECT * FROM session_tasks
                        WHERE session_id = ? AND state IN ({placeholders})
                        ORDER BY updated_at DESC, created_at DESC, rowid DESC
                        LIMIT 1;
                        """,
                        (session_id, *states),
                    ).fetchone()
                else:
                    row = conn.execute(
                        """
                        SELECT * FROM session_tasks
                        WHERE session_id = ?
                        ORDER BY updated_at DESC, created_at DESC, rowid DESC
                        LIMIT 1;
                        """,
                        (session_id,),
                    ).fetchone()
                return self._row_to_task_dict(row) if row else None

    def list_tasks(
        self,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
        states: tuple[str, ...] | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if owner_id is not None:
            clauses.append("owner_id = ?")
            params.append(owner_id)
        if states:
            placeholders = ", ".join("?" for _ in states)
            clauses.append(f"state IN ({placeholders})")
            params.extend(states)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 200)))
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    f"""
                    SELECT * FROM session_tasks {where_sql}
                    ORDER BY updated_at DESC, created_at DESC, rowid DESC
                    LIMIT ?;
                    """,
                    params,
                ).fetchall()
                return [self._row_to_task_dict(r) for r in rows]

    def reconcile_interrupted_tasks(
        self,
        *,
        session_id: str | None = None,
        reason: str = "Interrupted by restart before completion could be verified.",
    ) -> list[dict[str, Any]]:
        """Mark interrupted pending/running tasks as failed needing manual reconciliation.

        Never marks interrupted tasks as completed and never leaves them spinning
        as active/running across restarts. ``waiting_for_input`` tasks stay resumable.
        """
        now = _utc_now_iso()
        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                if session_id is not None:
                    rows = conn.execute(
                        "SELECT * FROM session_tasks WHERE session_id = ? AND state IN ('pending', 'running');",
                        (session_id,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM session_tasks WHERE state IN ('pending', 'running');"
                    ).fetchall()

                if not rows:
                    conn.commit()
                    return []

                reconciled: list[dict[str, Any]] = []
                for row in rows:
                    task_id = str(row["task_id"])
                    conn.execute(
                        """
                        UPDATE session_tasks
                        SET state = 'failed',
                            error = COALESCE(error, ?),
                            needs_reconciliation = 1,
                            updated_at = ?
                        WHERE task_id = ?;
                        """,
                        (reason, now, task_id),
                    )
                    updated = conn.execute("SELECT * FROM session_tasks WHERE task_id = ?;", (task_id,)).fetchone()
                    if updated is not None:
                        reconciled.append(self._row_to_task_dict(updated))
                conn.commit()
                if reconciled:
                    logger.warning("Reconciled %d interrupted session task(s) to failed.", len(reconciled))
                return reconciled

    # ── General-Purpose Browser Task & Session Persistence (Phase D) ──────────

    @staticmethod
    def _row_to_browser_dict(row: sqlite3.Row) -> dict[str, Any]:
        payload = _safe_json_loads(row["state_json"], {})
        if not isinstance(payload, dict):
            payload = {}
        payload.setdefault("task_id", str(row["task_id"]))
        payload.setdefault("session_id", str(row["session_id"]))
        payload.setdefault("owner_id", str(row["owner_id"] or "local"))
        payload["task_category"] = str(row["task_category"] or payload.get("task_category") or "general")
        payload["status"] = str(row["status"] or payload.get("status") or "idle")
        payload["original_goal"] = str(row["original_goal"] or payload.get("original_goal") or "")
        payload["latest_instruction"] = str(row["latest_instruction"] or payload.get("latest_instruction") or "")
        payload["current_url"] = str(row["current_url"] or payload.get("current_url") or "about:blank")
        payload["current_title"] = str(row["current_title"] or payload.get("current_title") or "")
        payload["active_tab_id"] = row["active_tab_id"]
        payload["pending_confirmation"] = _safe_json_loads(row["pending_confirmation_json"], None)
        payload["needs_reconciliation"] = bool(row["needs_reconciliation"])
        payload["has_blocker"] = bool(row["has_blocker"])
        payload["recovery_attempts"] = int(row["recovery_attempts"] or 0)
        payload["expires_at"] = row["expires_at"]
        payload["created_at"] = str(row["created_at"])
        payload["updated_at"] = str(row["updated_at"])
        payload["last_screenshot_b64"] = None
        return payload

    def upsert_browser_session(self, state_data: dict[str, Any]) -> dict[str, Any]:
        """Persist or update a browser session/task snapshot for (owner_id, session_id)."""
        sid = (str(state_data.get("session_id") or "")).strip() or "default"
        owner = (str(state_data.get("owner_id") or "")).strip() or "local"
        task_id = (str(state_data.get("task_id") or "")).strip() or f"btask_{uuid.uuid4().hex[:10]}"
        now = _utc_now_iso()

        snapshot = dict(state_data)
        snapshot["session_id"] = sid
        snapshot["owner_id"] = owner
        snapshot["task_id"] = task_id
        raw_status = snapshot.get("status") or "idle"
        if hasattr(raw_status, "value"):
            norm_status = str(raw_status.value)
        else:
            norm_status = str(raw_status)
            if norm_status.startswith("BrowserTaskStatus."):
                norm_status = norm_status.split(".", 1)[1].lower()
        snapshot["status"] = norm_status
        # Never persist binary base64 screenshots or raw secrets into SQLite
        snapshot["last_screenshot_b64"] = None
        pending_conf = snapshot.get("pending_confirmation")

        state_json = _safe_json_dumps(snapshot) or "{}"
        pending_json = _safe_json_dumps(pending_conf) if pending_conf is not None else None

        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO browser_sessions (
                        session_id, owner_id, task_id, task_category, status,
                        original_goal, latest_instruction, current_url, current_title,
                        active_tab_id, state_json, pending_confirmation_json,
                        needs_reconciliation, has_blocker, recovery_attempts,
                        expires_at, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(owner_id, session_id) DO UPDATE SET
                        task_id = excluded.task_id,
                        task_category = excluded.task_category,
                        status = excluded.status,
                        original_goal = excluded.original_goal,
                        latest_instruction = excluded.latest_instruction,
                        current_url = excluded.current_url,
                        current_title = excluded.current_title,
                        active_tab_id = excluded.active_tab_id,
                        state_json = excluded.state_json,
                        pending_confirmation_json = excluded.pending_confirmation_json,
                        needs_reconciliation = excluded.needs_reconciliation,
                        has_blocker = excluded.has_blocker,
                        recovery_attempts = excluded.recovery_attempts,
                        expires_at = excluded.expires_at,
                        updated_at = excluded.updated_at;
                    """,
                    (
                        sid,
                        owner,
                        task_id,
                        str(snapshot.get("task_category") or "general"),
                        norm_status,
                        str(snapshot.get("original_goal") or ""),
                        str(snapshot.get("latest_instruction") or ""),
                        str(snapshot.get("current_url") or "about:blank"),
                        str(snapshot.get("current_title") or ""),
                        snapshot.get("active_tab_id"),
                        state_json,
                        pending_json,
                        int(bool(snapshot.get("needs_reconciliation", False))),
                        int(bool(snapshot.get("has_blocker", False))),
                        int(snapshot.get("recovery_attempts") or 0),
                        snapshot.get("expires_at"),
                        str(snapshot.get("created_at") or now),
                        str(snapshot.get("updated_at") or now),
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM browser_sessions WHERE owner_id = ? AND session_id = ?;",
                    (owner, sid),
                ).fetchone()
                conn.commit()
                assert row is not None
                return self._row_to_browser_dict(row)

    def get_browser_session(
        self,
        session_id: str,
        *,
        owner_id: str = "local",
    ) -> dict[str, Any] | None:
        sid = (session_id or "").strip() or "default"
        owner = (owner_id or "").strip() or "local"
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT * FROM browser_sessions WHERE owner_id = ? AND session_id = ?;",
                    (owner, sid),
                ).fetchone()
                return self._row_to_browser_dict(row) if row else None

    def list_browser_sessions(
        self,
        *,
        owner_id: str | None = None,
        states: tuple[str, ...] | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if owner_id is not None:
            clauses.append("owner_id = ?")
            params.append(owner_id)
        if states:
            placeholders = ", ".join("?" for _ in states)
            clauses.append(f"status IN ({placeholders})")
            params.extend(states)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 200)))
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    f"""
                    SELECT * FROM browser_sessions {where_sql}
                    ORDER BY updated_at DESC, id DESC
                    LIMIT ?;
                    """,
                    params,
                ).fetchall()
                return [self._row_to_browser_dict(r) for r in rows]

    def delete_browser_session(
        self,
        session_id: str,
        *,
        owner_id: str = "local",
    ) -> bool:
        sid = (session_id or "").strip() or "default"
        owner = (owner_id or "").strip() or "local"
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute(
                    "DELETE FROM browser_sessions WHERE owner_id = ? AND session_id = ?;",
                    (owner, sid),
                )
                conn.commit()
                return cur.rowcount > 0

    def reconcile_interrupted_browser_sessions(
        self,
        *,
        session_id: str | None = None,
        owner_id: str | None = None,
        max_age_seconds: int = 86400,
    ) -> list[dict[str, Any]]:
        """Transition interrupted/expired browser sessions safely on backend restart.

        - Interrupted executing/planning/waiting_confirmation tasks transition to ``paused``
          with ``needs_reconciliation = True`` and stale ``pending_confirmation`` cleared.
        - Abandoned non-terminal tasks past ``expires_at`` or ``max_age_seconds`` expire to ``cancelled``.
        """
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                clauses = [
                    "(status IN ('planning', 'executing', 'waiting_confirmation', 'waiting_for_user', 'paused', 'blocked') "
                    "OR state_json LIKE '%\"browser_authorized\":true%' OR state_json LIKE '%\"browser_authorized\": true%' "
                    "OR state_json LIKE '%\"control_active\":true%' OR state_json LIKE '%\"control_active\": true%')"
                ]
                params: list[Any] = []
                if session_id is not None:
                    clauses.append("session_id = ?")
                    params.append(session_id)
                if owner_id is not None:
                    clauses.append("owner_id = ?")
                    params.append(owner_id)
                rows = conn.execute(
                    f"SELECT * FROM browser_sessions WHERE {' AND '.join(clauses)};",
                    params,
                ).fetchall()
                if not rows:
                    conn.commit()
                    return []

                changed: list[dict[str, Any]] = []
                for row in rows:
                    data = self._row_to_browser_dict(row)
                    cur_status = str(data.get("status") or "idle")
                    updated_dt: datetime | None = None
                    expires_dt: datetime | None = None
                    try:
                        updated_dt = datetime.fromisoformat(str(data.get("updated_at") or "").replace("Z", "+00:00"))
                        if updated_dt.tzinfo is None:
                            updated_dt = updated_dt.replace(tzinfo=timezone.utc)
                    except Exception:
                        updated_dt = None
                    if data.get("expires_at"):
                        try:
                            expires_dt = datetime.fromisoformat(str(data["expires_at"]).replace("Z", "+00:00"))
                            if expires_dt.tzinfo is None:
                                expires_dt = expires_dt.replace(tzinfo=timezone.utc)
                        except Exception:
                            expires_dt = None

                    is_expired = bool(expires_dt and now_dt >= expires_dt) or bool(
                        max_age_seconds > 0
                        and updated_dt is not None
                        and (now_dt - updated_dt).total_seconds() > max_age_seconds
                    )

                    rec_meta = dict(data.get("recovery_metadata") or {})
                    if is_expired:
                        data["status"] = "cancelled"
                        data["pending_confirmation"] = None
                        data["needs_reconciliation"] = False
                        data["browser_authorized"] = False
                        data["control_active"] = False
                        data["controller_role"] = "user"
                        data["connection_state"] = "disconnected"
                        data["final_outcome"] = "Expired due to inactivity."
                        rec_meta["expired_at"] = now
                    elif cur_status in ("planning", "executing", "waiting_confirmation"):
                        if data.get("pending_confirmation"):
                            rec_meta["expired_confirmation"] = data["pending_confirmation"]
                            data["pending_confirmation"] = None
                        rec_meta["interrupted_before_restart"] = True
                        rec_meta["previous_status"] = cur_status
                        rec_meta["last_url_before_restart"] = data.get("current_url", "about:blank")
                        data["status"] = "paused"
                        data["browser_authorized"] = False
                        data["control_active"] = False
                        data["controller_role"] = "user"
                        data["connection_state"] = "disconnected"
                        data["paused_reason"] = (
                            "Interrupted by restart; live website state must be reconciled before continuing."
                        )
                        data["needs_reconciliation"] = True
                    elif cur_status in ("waiting_for_user", "paused", "blocked"):
                        # Keep paused/waiting/blocked tasks restorable, marking live site check needed
                        rec_meta["rehydrated_at"] = now
                        data["browser_authorized"] = False
                        data["control_active"] = False
                        data["controller_role"] = "user"
                        data["connection_state"] = "disconnected"
                        data["needs_reconciliation"] = True
                    elif data.get("browser_authorized") or data.get("control_active"):
                        # Idle CDP-attached session: clear stale live authorization across backend restart while preserving tabs
                        rec_meta["rehydrated_at"] = now
                        data["browser_authorized"] = False
                        data["control_active"] = False
                        data["controller_role"] = "user"
                        data["connection_state"] = "disconnected"
                    else:
                        continue

                    data["recovery_metadata"] = rec_meta
                    data["updated_at"] = now
                    state_json = _safe_json_dumps(data) or "{}"
                    conn.execute(
                        """
                        UPDATE browser_sessions
                        SET status = ?,
                            state_json = ?,
                            pending_confirmation_json = NULL,
                            needs_reconciliation = ?,
                            updated_at = ?
                        WHERE owner_id = ? AND session_id = ?;
                        """,
                        (
                            data["status"],
                            state_json,
                            int(bool(data["needs_reconciliation"])),
                            now,
                            data["owner_id"],
                            data["session_id"],
                        ),
                    )
                    updated_row = conn.execute(
                        "SELECT * FROM browser_sessions WHERE owner_id = ? AND session_id = ?;",
                        (data["owner_id"], data["session_id"]),
                    ).fetchone()
                    if updated_row is not None:
                        changed.append(self._row_to_browser_dict(updated_row))

                conn.commit()
                if changed:
                    logger.info("Reconciled %d persisted browser session(s) on startup.", len(changed))
                return changed
