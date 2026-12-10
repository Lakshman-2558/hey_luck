"""Short-term session manager backed by SQLite persistence (with optional RAM-only test mode).

Manages chronological conversation turns, per-session locks, pending
confirmations, and owner-scoped active/archived session metadata while
keeping raw transcripts strictly separate from long-term extracted facts.
"""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from backend.memory.models.schemas import ConversationTurn
from backend.memory.storage.session_repository import (
    ActiveTaskConflictError,
    SessionRecord,
    SessionRepository,
)


class SessionManager:
    """Manages per-session conversation transcripts and session metadata."""

    def __init__(
        self,
        max_history_turns: int = 20,
        *,
        session_repository: SessionRepository | None = None,
        db_path: Path | None = None,
        persist: bool = False,
    ) -> None:
        self._max_history_turns = max_history_turns
        if session_repository is not None:
            self._repo: SessionRepository | None = session_repository
        elif db_path is not None or persist:
            self._repo = SessionRepository(db_path=db_path)
        else:
            self._repo = None

        self._lock = threading.RLock()
        self._session_locks: dict[str, threading.RLock] = {}
        self._sessions: dict[str, list[ConversationTurn]] = {"default": []}
        self._session_owners: dict[str, str] = {"default": "local"}
        self._session_meta: dict[str, SessionRecord] = {}
        self._pending_confirmations: dict[str, dict[str, Any]] = {}
        self._active_session_id: str = "default"

    @property
    def repository(self) -> SessionRepository | None:
        """Return the underlying SQLite SessionRepository when persistence is enabled."""
        return self._repo

    def get_session_lock(self, session_id: str | None = None) -> threading.RLock:
        """Return an independent reentrant lock dedicated to a single ``session_id``."""
        sid = (session_id or "").strip() or self._active_session_id
        with self._lock:
            lock = self._session_locks.get(sid)
            if lock is None:
                lock = threading.RLock()
                self._session_locks[sid] = lock
            return lock

    def _assert_cached_owner(self, sid: str, owner_id: str | None) -> None:
        if owner_id is None:
            return
        known_owner = self._session_owners.get(sid)
        if known_owner is not None and known_owner != owner_id:
            raise PermissionError("Access denied: session belongs to a different owner.")

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    def create_session(
        self,
        *,
        owner_id: str = "local",
        device_id: str | None = None,
        title: str | None = None,
        session_id: str | None = None,
        activate: bool = True,
    ) -> SessionRecord:
        """Create a persistent (or RAM-only) session record and return it."""
        sid = (session_id or "").strip() or uuid.uuid4().hex
        clean_owner = (owner_id or "local").strip() or "local"
        clean_device = (device_id or "").strip() or None

        if self._repo is not None:
            record = self._repo.create_session(
                session_id=sid,
                owner_id=clean_owner,
                device_id=clean_device,
                title=title,
                status="active",
            )
        else:
            now = self._now_iso()
            record = SessionRecord(
                session_id=sid,
                owner_id=clean_owner,
                device_id=clean_device,
                title=title,
                status="active",
                started_at=now,
                ended_at=None,
                last_activity_at=now,
                summary=None,
                context_snapshot={},
                pending_confirmation=None,
                updated_at=now,
            )

        with self._lock:
            self._sessions.setdefault(sid, [])
            self._session_owners[sid] = record.owner_id
            self._session_meta[sid] = record
            if activate:
                self._active_session_id = sid
        return record

    def start_session(
        self,
        session_id: str | None = None,
        *,
        owner_id: str = "local",
        title: str | None = None,
    ) -> str:
        """Start or initialize a session cleanly and return its session ID."""
        record = self.create_session(
            owner_id=owner_id,
            title=title,
            session_id=session_id,
            activate=True,
        )
        return record.session_id

    @property
    def active_session_id(self) -> str:
        """Return currently active session ID."""
        return self._active_session_id

    def get_session(self, session_id: str, *, owner_id: str | None = None) -> SessionRecord | None:
        """Retrieve session metadata, enforcing owner isolation when ``owner_id`` is provided."""
        sid = (session_id or "").strip()
        if not sid:
            return None
        if self._repo is not None:
            record = self._repo.get_session(sid, owner_id=owner_id)
            if record is not None:
                with self._lock:
                    self._session_owners[sid] = record.owner_id
                    self._session_meta[sid] = record
            return record

        with self._lock:
            self._assert_cached_owner(sid, owner_id)
            return self._session_meta.get(sid)

    def ensure_session(
        self,
        session_id: str | None = None,
        *,
        owner_id: str = "local",
        device_id: str | None = None,
        title: str | None = None,
    ) -> SessionRecord:
        """Fetch an existing session (verifying ownership) or create a new active one."""
        sid = (session_id or "").strip() or self._active_session_id
        clean_owner = (owner_id or "local").strip() or "local"

        if self._repo is not None:
            record = self._repo.ensure_session(sid, owner_id=clean_owner, device_id=device_id, title=title)
            with self._lock:
                self._session_owners[sid] = record.owner_id
                self._session_meta[sid] = record
                if sid not in self._sessions:
                    self._sessions[sid] = self._repo.get_turns(sid, limit=self._max_history_turns)
            return record

        with self._lock:
            if sid in self._session_meta:
                self._assert_cached_owner(sid, clean_owner)
                return self._session_meta[sid]
        return self.create_session(
            owner_id=clean_owner,
            device_id=device_id,
            title=title,
            session_id=sid,
            activate=False,
        )

    def list_sessions(
        self,
        *,
        owner_id: str | None = None,
        status: str | None = None,
        include_archived: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> list[SessionRecord]:
        """List persisted sessions ordered by recent activity (excluding archived by default)."""
        if self._repo is not None:
            return self._repo.list_sessions(
                owner_id=owner_id,
                status=status,
                include_archived=include_archived,
                limit=limit,
                offset=offset,
            )

        with self._lock:
            items = list(self._session_meta.values())
        if owner_id is not None:
            items = [s for s in items if s.owner_id == owner_id]
        if status is not None:
            items = [s for s in items if s.status == status]
        elif not include_archived:
            items = [s for s in items if s.status == "active"]
        items.sort(key=lambda s: s.last_activity_at, reverse=True)
        return items[offset : offset + limit]

    def list_archived_sessions(
        self,
        *,
        owner_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[SessionRecord]:
        """List archived conversations ordered by recent activity."""
        return self.list_sessions(
            owner_id=owner_id,
            status="archived",
            include_archived=True,
            limit=limit,
            offset=offset,
        )

    def resume_session(self, session_id: str, *, owner_id: str | None = None) -> SessionRecord | None:
        """Resume an existing session, hydrate RAM history, and set it active."""
        sid = (session_id or "").strip()
        if not sid:
            return None
        if self._repo is not None:
            record = self._repo.resume_session(sid, owner_id=owner_id)
            if record is None:
                return None
            turns = self._repo.get_turns(sid, limit=self._max_history_turns)
            with self._lock:
                self._sessions[sid] = turns
                self._session_owners[sid] = record.owner_id
                self._session_meta[sid] = record
                if record.pending_confirmation is not None:
                    self._pending_confirmations[sid] = dict(record.pending_confirmation)
                self._active_session_id = sid
            return record

        with self._lock:
            record = self._session_meta.get(sid)
            if record is None:
                return None
            self._assert_cached_owner(sid, owner_id)
            resumed = record.model_copy(update={"status": "active", "ended_at": None, "last_activity_at": self._now_iso()})
            self._session_meta[sid] = resumed
            self._active_session_id = sid
            return resumed

    def archive_session(
        self,
        session_id: str,
        *,
        owner_id: str | None = None,
        status: str = "archived",
    ) -> SessionRecord | None:
        """Archive or end an existing session."""
        sid = (session_id or "").strip()
        if not sid:
            return None
        with self.get_session_lock(sid):
            if self._repo is not None:
                record = self._repo.archive_session(sid, owner_id=owner_id, status=status)
                if record is not None:
                    with self._lock:
                        self._session_meta[sid] = record
                return record

            with self._lock:
                record = self._session_meta.get(sid)
                if record is None:
                    return None
                self._assert_cached_owner(sid, owner_id)
                target_status = "ended" if status == "ended" else "archived"
                if record.status == target_status:
                    return record
                updated = record.model_copy(
                    update={
                        "status": target_status,
                        "ended_at": self._now_iso() if target_status == "ended" else record.ended_at,
                    }
                )
                self._session_meta[sid] = updated
                return updated

    def unarchive_session(
        self,
        session_id: str,
        *,
        owner_id: str | None = None,
    ) -> SessionRecord | None:
        """Restore an archived session back to the active list preserving history & ID."""
        sid = (session_id or "").strip()
        if not sid:
            return None
        with self.get_session_lock(sid):
            if self._repo is not None:
                record = self._repo.unarchive_session(sid, owner_id=owner_id)
                if record is not None:
                    turns = self._repo.get_turns(sid, limit=self._max_history_turns)
                    with self._lock:
                        self._sessions[sid] = turns
                        self._session_owners[sid] = record.owner_id
                        self._session_meta[sid] = record
                return record

            with self._lock:
                record = self._session_meta.get(sid)
                if record is None:
                    return None
                self._assert_cached_owner(sid, owner_id)
                if record.status == "active":
                    return record
                restored = record.model_copy(update={"status": "active", "ended_at": None})
                self._session_meta[sid] = restored
                return restored

    def rename_session(
        self,
        session_id: str,
        title: str,
        *,
        owner_id: str | None = None,
    ) -> SessionRecord | None:
        """Rename a conversation session while preserving history and ownership."""
        sid = (session_id or "").strip()
        if not sid:
            return None
        with self.get_session_lock(sid):
            if self._repo is not None:
                record = self._repo.rename_session(sid, title, owner_id=owner_id)
                if record is not None:
                    with self._lock:
                        self._session_meta[sid] = record
                return record

            clean_title = " ".join((title or "").strip().split())[:120]
            if not clean_title:
                raise ValueError("Conversation title cannot be empty.")
            with self._lock:
                record = self._session_meta.get(sid)
                if record is None:
                    return None
                self._assert_cached_owner(sid, owner_id)
                updated = record.model_copy(update={"title": clean_title})
                self._session_meta[sid] = updated
                return updated

    def delete_session(
        self,
        session_id: str,
        *,
        owner_id: str | None = None,
    ) -> bool:
        """Permanently delete a session and its turns/tasks while protecting active tasks & long-term memories."""
        sid = (session_id or "").strip()
        if not sid:
            return False
        with self.get_session_lock(sid):
            if self._repo is not None:
                deleted = self._repo.delete_session(sid, owner_id=owner_id)
            else:
                with self._lock:
                    self._assert_cached_owner(sid, owner_id)
                    deleted = sid in self._session_meta or sid in self._sessions
            if deleted:
                with self._lock:
                    self._sessions.pop(sid, None)
                    self._session_owners.pop(sid, None)
                    self._session_meta.pop(sid, None)
                    self._pending_confirmations.pop(sid, None)
                    if self._active_session_id == sid:
                        self._active_session_id = "default"
            return deleted

    def touch_session(self, session_id: str, *, owner_id: str | None = None) -> SessionRecord | None:
        """Update session ``last_activity_at`` timestamp."""
        sid = (session_id or "").strip()
        if not sid:
            return None
        if self._repo is not None:
            return self._repo.touch_session(sid, owner_id=owner_id)
        with self._lock:
            rec = self._session_meta.get(sid)
            if rec is None:
                return None
            self._assert_cached_owner(sid, owner_id)
            updated = rec.model_copy(update={"last_activity_at": self._now_iso()})
            self._session_meta[sid] = updated
            return updated

    def get_pending_confirmation(
        self,
        session_id: str | None = None,
        *,
        owner_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Return pending confirmation payload for ``session_id`` (hydrated from DB if needed)."""
        sid = (session_id or "").strip() or self._active_session_id
        if self._repo is not None:
            rec = self._repo.get_session(sid, owner_id=owner_id)
            if rec is not None:
                with self._lock:
                    self._session_owners[sid] = rec.owner_id
                    if rec.pending_confirmation is not None:
                        self._pending_confirmations[sid] = dict(rec.pending_confirmation)
                    else:
                        self._pending_confirmations.pop(sid, None)
                return dict(rec.pending_confirmation) if rec.pending_confirmation is not None else None

        with self._lock:
            self._assert_cached_owner(sid, owner_id)
            pending = self._pending_confirmations.get(sid)
            return dict(pending) if pending is not None else None

    def set_pending_confirmation(
        self,
        session_id: str | None,
        confirmation: dict[str, Any] | None,
        *,
        owner_id: str = "local",
    ) -> None:
        """Persist or clear a pending confirmation for ``session_id``."""
        sid = (session_id or "").strip() or self._active_session_id
        if self._repo is not None:
            self._repo.ensure_session(sid, owner_id=owner_id)
            self._repo.update_session(sid, owner_id=owner_id, pending_confirmation=confirmation)
        with self._lock:
            self._session_owners.setdefault(sid, owner_id)
            if confirmation is None:
                self._pending_confirmations.pop(sid, None)
            else:
                self._pending_confirmations[sid] = dict(confirmation)

    def get_context_snapshot(
        self,
        session_id: str | None = None,
        *,
        owner_id: str | None = None,
    ) -> dict[str, Any]:
        """Return persisted safe execution context snapshot for ``session_id``."""
        sid = (session_id or "").strip() or self._active_session_id
        if self._repo is None:
            return {}
        rec = self._repo.get_session(sid, owner_id=owner_id)
        return dict(rec.context_snapshot) if rec else {}

    def save_context_snapshot(
        self,
        session_id: str | None,
        snapshot: dict[str, Any],
        *,
        owner_id: str = "local",
    ) -> None:
        """Persist safe non-secret execution context snapshot to SQLite."""
        sid = (session_id or "").strip() or self._active_session_id
        if self._repo is None:
            return
        self._repo.ensure_session(sid, owner_id=owner_id)
        self._repo.update_session(sid, owner_id=owner_id, context_snapshot=snapshot, touch_activity=False)

    def check_duplicate_reply(self, session_id: str, client_message_id: str | None) -> dict[str, Any] | None:
        """Return persisted reply info if ``client_message_id`` was already answered in ``session_id``."""
        if self._repo is None or not client_message_id:
            return None
        return self._repo.get_reply_for_client_message(session_id, client_message_id)

    def add_message(
        self,
        role: Literal["user", "assistant", "system"],
        content: str,
        session_id: str | None = None,
        *,
        owner_id: str = "local",
        client_message_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ConversationTurn:
        """Append a turn to the session transcript (and SQLite when persistence is enabled)."""
        sid = (session_id or "").strip() or self._active_session_id
        session_lock = self.get_session_lock(sid)

        with session_lock:
            if self._repo is not None:
                turn, created = self._repo.append_turn(
                    sid,
                    role,
                    content,
                    owner_id=owner_id,
                    client_message_id=client_message_id,
                    metadata=metadata,
                )
                with self._lock:
                    if sid not in self._sessions:
                        # Hydrate existing prior turns on first RAM touch so cache stays accurate.
                        self._sessions[sid] = self._repo.get_turns(sid, limit=self._max_history_turns)
                    elif created:
                        self._sessions[sid].append(turn)
                        if len(self._sessions[sid]) > self._max_history_turns:
                            self._sessions[sid] = self._sessions[sid][-self._max_history_turns :]
                    self._session_owners.setdefault(sid, owner_id)
                return turn

            turn = ConversationTurn(
                role=role,
                content=content,
                session_id=sid,
            )
            with self._lock:
                self._assert_cached_owner(sid, owner_id)
                self._session_owners.setdefault(sid, owner_id)
                history = self._sessions.setdefault(sid, [])
                history.append(turn)
                if len(history) > self._max_history_turns:
                    self._sessions[sid] = history[-self._max_history_turns :]
            return turn

    def get_history(self, session_id: str | None = None, *, owner_id: str | None = None) -> list[ConversationTurn]:
        """Return bounded chronological history (hydrating from SQLite if not yet cached)."""
        sid = (session_id or "").strip() or self._active_session_id
        with self._lock:
            if sid in self._sessions:
                self._assert_cached_owner(sid, owner_id)
                # Empty seeded "default" session in persistent mode may still have DB rows from previous runs.
                if self._sessions[sid] or self._repo is None:
                    return list(self._sessions[sid])

        if self._repo is not None:
            record = self._repo.get_session(sid, owner_id=owner_id)
            if record is None:
                return []
            turns = self._repo.get_turns(sid, limit=self._max_history_turns, owner_id=owner_id)
            with self._lock:
                self._sessions[sid] = turns
                self._session_owners[sid] = record.owner_id
                self._session_meta[sid] = record
            return list(turns)

        return []

    def get_full_history(
        self,
        session_id: str,
        *,
        owner_id: str | None = None,
        limit: int | None = None,
    ) -> list[ConversationTurn]:
        """Return full persisted chronological transcript for ``session_id``."""
        sid = (session_id or "").strip()
        if not sid:
            return []
        if self._repo is not None:
            return self._repo.get_turns(sid, limit=limit, owner_id=owner_id)
        turns = self.get_history(sid, owner_id=owner_id)
        return turns[-limit:] if limit and limit > 0 else turns

    def get_recent_history(
        self,
        session_id: str | None = None,
        limit: int = 10,
        *,
        owner_id: str | None = None,
    ) -> list[dict[str, str]]:
        """Format recent conversation turns as standard Gemini-compatible role/content dicts."""
        if limit <= 0:
            return []
        history = self.get_history(session_id, owner_id=owner_id)
        recent = history[-limit:]
        return [{"role": turn.role, "content": turn.content} for turn in recent]

    def clear_session(self, session_id: str | None = None, *, owner_id: str | None = None) -> None:
        """Clear RAM turns (and persisted turns when backed by SQLite) for ``session_id``."""
        sid = (session_id or "").strip() or self._active_session_id
        session_lock = self.get_session_lock(sid)
        with session_lock:
            if self._repo is not None:
                self._repo.delete_turns(sid, owner_id=owner_id)
            with self._lock:
                self._assert_cached_owner(sid, owner_id)
                self._sessions[sid] = []
                self._pending_confirmations.pop(sid, None)

    def list_active_sessions(self, *, owner_id: str | None = None) -> list[str]:
        """Return currently active session IDs."""
        if self._repo is not None:
            records = self._repo.list_sessions(owner_id=owner_id, status="active", include_archived=False)
            if records:
                return [r.session_id for r in records]
        with self._lock:
            if owner_id is not None:
                return [sid for sid in self._sessions if self._session_owners.get(sid) == owner_id]
            return list(self._sessions.keys())
