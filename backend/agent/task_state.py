"""Persistent Task State Manager tracking multi-step execution lifecycle across turns and restarts."""

from __future__ import annotations

import logging
import threading
import uuid
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from backend.memory.storage.session_repository import SessionRepository

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class TaskState(str, Enum):
    """Lifecycle states of an orchestrated user task."""

    IDLE = "idle"
    PENDING = "pending"
    RUNNING = "running"
    WAITING_FOR_INPUT = "waiting_for_input"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TaskExecutionRecord(BaseModel):
    """Structured state snapshot of an orchestrated user task."""

    task_id: str
    session_id: str
    execution_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    owner_id: str = "local"
    user_request: str
    state: TaskState = TaskState.PENDING
    acknowledgment: str = ""
    clarification_question: str | None = None
    transactional_context: dict[str, Any] = Field(default_factory=dict)
    progress_steps: list[str] = Field(default_factory=list)
    tools_executed: list[str] = Field(default_factory=list)
    completed_steps: list[dict[str, Any]] = Field(default_factory=list)
    result: str | None = None
    error: str | None = None
    cancelled: bool = False
    needs_reconciliation: bool = False
    non_idempotent_in_flight: bool = False
    reconciled: bool = False
    created_at: str = Field(default_factory=_utc_now_iso)
    updated_at: str = Field(default_factory=_utc_now_iso)

    def is_active(self) -> bool:
        """Return True if the task has not reached a terminal state."""
        return self.state in (TaskState.PENDING, TaskState.RUNNING, TaskState.WAITING_FOR_INPUT)


class TaskStateManager:
    """Thread-safe task registry with optional SQLite persistence and crash reconciliation."""

    def __init__(
        self,
        *,
        session_repository: SessionRepository | None = None,
        db_path: Path | None = None,
        persist: bool = False,
    ) -> None:
        if session_repository is not None:
            self._repo: SessionRepository | None = session_repository
        elif db_path is not None or persist:
            self._repo = SessionRepository(db_path=db_path)
        else:
            self._repo = None

        self._lock = threading.RLock()
        self._tasks_by_id: dict[str, TaskExecutionRecord] = {}
        self._active_by_session: dict[str, str] = {}

    @property
    def repository(self) -> SessionRepository | None:
        return self._repo

    @staticmethod
    def _from_dict(data: dict[str, Any]) -> TaskExecutionRecord:
        try:
            state = TaskState(str(data.get("state") or "pending"))
        except ValueError:
            state = TaskState.FAILED
        return TaskExecutionRecord(
            task_id=str(data["task_id"]),
            session_id=str(data["session_id"]),
            execution_id=str(data.get("execution_id") or data["task_id"]),
            owner_id=str(data.get("owner_id") or "local"),
            user_request=str(data.get("user_request") or ""),
            state=state,
            acknowledgment=str(data.get("acknowledgment") or ""),
            clarification_question=data.get("clarification_question"),
            progress_steps=list(data.get("progress_steps") or []),
            tools_executed=list(data.get("tools_executed") or []),
            completed_steps=list(data.get("completed_steps") or []),
            result=data.get("result"),
            error=data.get("error"),
            cancelled=bool(data.get("cancelled", False)),
            needs_reconciliation=bool(data.get("needs_reconciliation", False)),
            non_idempotent_in_flight=bool(data.get("non_idempotent_in_flight", False)),
            reconciled=bool(data.get("reconciled", False)),
            created_at=str(data.get("created_at") or _utc_now_iso()),
            updated_at=str(data.get("updated_at") or _utc_now_iso()),
        )

    def _save(self, rec: TaskExecutionRecord) -> None:
        if self._repo is None:
            return
        self._repo.upsert_task(
            {
                "task_id": rec.task_id,
                "session_id": rec.session_id,
                "execution_id": rec.execution_id,
                "owner_id": rec.owner_id,
                "user_request": rec.user_request,
                "state": rec.state.value,
                "acknowledgment": rec.acknowledgment,
                "clarification_question": rec.clarification_question,
                "progress_steps": rec.progress_steps,
                "tools_executed": rec.tools_executed,
                "completed_steps": rec.completed_steps,
                "result": rec.result,
                "error": rec.error,
                "cancelled": rec.cancelled,
                "needs_reconciliation": rec.needs_reconciliation,
                "non_idempotent_in_flight": rec.non_idempotent_in_flight,
                "reconciled": rec.reconciled,
                "created_at": rec.created_at,
            }
        )

    def _get_or_load_by_id(self, task_id: str) -> TaskExecutionRecord | None:
        rec = self._tasks_by_id.get(task_id)
        if rec is not None or self._repo is None:
            return rec
        row = self._repo.get_task(task_id)
        if row is None:
            return None
        rec = self._from_dict(row)
        self._tasks_by_id[rec.task_id] = rec
        self._active_by_session.setdefault(rec.session_id, rec.task_id)
        return rec

    def _hydrate_latest_for_session(
        self,
        sid: str,
        *,
        states: tuple[str, ...] | None = None,
    ) -> TaskExecutionRecord | None:
        if self._repo is None:
            return None
        row = self._repo.get_latest_task(sid, states=states)
        if row is None:
            return None
        rec = self._from_dict(row)
        self._tasks_by_id[rec.task_id] = rec
        self._active_by_session[sid] = rec.task_id
        return rec

    @staticmethod
    def _is_non_idempotent_tool(tool_name: str | None) -> bool:
        if not tool_name:
            return False
        try:
            from backend.tools.execution_context import ExecutionContext
            return ExecutionContext.is_destructive_action(tool_name)
        except Exception:
            return False

    def start_task(
        self,
        session_id: str | None,
        user_request: str,
        *,
        owner_id: str = "local",
    ) -> TaskExecutionRecord:
        sid = session_id or "default"
        with self._lock:
            prev_id = self._active_by_session.get(sid)
            prev = self._tasks_by_id.get(prev_id) if prev_id else None
            if prev is None:
                prev = self._hydrate_latest_for_session(
                    sid,
                    states=(
                        TaskState.PENDING.value,
                        TaskState.RUNNING.value,
                        TaskState.WAITING_FOR_INPUT.value,
                    ),
                )
            if prev is not None and prev.is_active():
                prev.cancelled = True
                prev.state = TaskState.CANCELLED
                prev.non_idempotent_in_flight = False
                prev.error = "Superseded by a new request."
                prev.updated_at = _utc_now_iso()
                self._save(prev)

            now = _utc_now_iso()
            record = TaskExecutionRecord(
                task_id=uuid.uuid4().hex[:12],
                session_id=sid,
                execution_id=uuid.uuid4().hex,
                owner_id=(owner_id or "local").strip() or "local",
                user_request=user_request,
                state=TaskState.PENDING,
                created_at=now,
                updated_at=now,
            )
            self._tasks_by_id[record.task_id] = record
            self._active_by_session[sid] = record.task_id
            self._save(record)
            return record

    def mark_running(self, task_id: str, acknowledgment: str = "") -> TaskExecutionRecord | None:
        with self._lock:
            rec = self._get_or_load_by_id(task_id)
            if rec and not rec.cancelled:
                rec.state = TaskState.RUNNING
                if acknowledgment:
                    rec.acknowledgment = acknowledgment
                rec.updated_at = _utc_now_iso()
                self._save(rec)
            return rec

    def mark_non_idempotent_in_flight(self, task_id: str, in_flight: bool = True) -> TaskExecutionRecord | None:
        with self._lock:
            rec = self._get_or_load_by_id(task_id)
            if rec:
                rec.non_idempotent_in_flight = in_flight
                rec.updated_at = _utc_now_iso()
                self._save(rec)
            return rec

    def add_progress(
        self,
        task_id: str,
        step_description: str,
        tool_name: str | None = None,
        *,
        step_record: dict[str, Any] | None = None,
    ) -> TaskExecutionRecord | None:
        with self._lock:
            rec = self._get_or_load_by_id(task_id)
            if rec:
                rec.progress_steps.append(step_description)
                if tool_name:
                    rec.tools_executed.append(tool_name)
                    if self._is_non_idempotent_tool(tool_name):
                        rec.non_idempotent_in_flight = True
                if step_record is not None:
                    rec.completed_steps.append(dict(step_record))
                rec.updated_at = _utc_now_iso()
                self._save(rec)
            return rec

    def mark_waiting_for_input(self, task_id: str, question: str) -> TaskExecutionRecord | None:
        with self._lock:
            rec = self._get_or_load_by_id(task_id)
            if rec and not rec.cancelled:
                rec.state = TaskState.WAITING_FOR_INPUT
                rec.clarification_question = question
                rec.updated_at = _utc_now_iso()
                self._save(rec)
            return rec

    def get_waiting_task(self, session_id: str | None) -> TaskExecutionRecord | None:
        sid = session_id or "default"
        with self._lock:
            tid = self._active_by_session.get(sid)
            rec = self._tasks_by_id.get(tid) if tid else None
            if rec is None:
                rec = self._hydrate_latest_for_session(sid, states=(TaskState.WAITING_FOR_INPUT.value,))
            if rec and rec.state == TaskState.WAITING_FOR_INPUT and not rec.cancelled:
                return rec
            return None

    def get_retryable_task(self, session_id: str | None) -> TaskExecutionRecord | None:
        """Return latest WAITING_FOR_INPUT task or uncancelled FAILED task for retry/continue turns."""
        waiting = self.get_waiting_task(session_id)
        if waiting is not None:
            return waiting
        sid = session_id or "default"
        with self._lock:
            rec = self.get_session_task(sid)
            if rec is not None and rec.state == TaskState.FAILED and not rec.cancelled:
                return rec
            return None

    def set_transactional_context(self, task_id: str, tx_context: dict[str, Any] | None) -> None:
        with self._lock:
            rec = self._get_or_load_by_id(task_id)
            if rec is not None:
                rec.transactional_context = dict(tx_context or {})
                rec.updated_at = _utc_now_iso()

    def resume_task(self, task_id: str, *, allow_failed: bool = False) -> TaskExecutionRecord | None:
        with self._lock:
            rec = self._get_or_load_by_id(task_id)
            resumable = (TaskState.WAITING_FOR_INPUT, TaskState.FAILED) if allow_failed else (TaskState.WAITING_FOR_INPUT,)
            if rec and rec.state in resumable and not rec.cancelled:
                rec.state = TaskState.RUNNING
                rec.error = None
                rec.updated_at = _utc_now_iso()
                self._save(rec)
                return rec
            return None

    def mark_completed(self, task_id: str, result: str = "") -> TaskExecutionRecord | None:
        with self._lock:
            rec = self._get_or_load_by_id(task_id)
            if rec and not rec.cancelled:
                rec.state = TaskState.COMPLETED
                rec.result = result
                rec.non_idempotent_in_flight = False
                rec.needs_reconciliation = False
                rec.updated_at = _utc_now_iso()
                self._save(rec)
            return rec

    def mark_failed(self, task_id: str, error: str) -> TaskExecutionRecord | None:
        with self._lock:
            rec = self._get_or_load_by_id(task_id)
            if rec and not rec.cancelled:
                rec.state = TaskState.FAILED
                rec.error = error
                rec.updated_at = _utc_now_iso()
                self._save(rec)
            return rec

    def mark_reconciled(self, task_id: str) -> TaskExecutionRecord | None:
        """Acknowledge an interrupted task so it no longer reports ``needs_reconciliation``."""
        with self._lock:
            rec = self._get_or_load_by_id(task_id)
            if rec:
                rec.needs_reconciliation = False
                rec.reconciled = True
                rec.updated_at = _utc_now_iso()
                self._save(rec)
            return rec

    def reconcile_interrupted_tasks(self, *, session_id: str | None = None) -> list[TaskExecutionRecord]:
        """Mark interrupted ``PENDING``/``RUNNING`` tasks after a crash/restart as ``FAILED``.

        Interrupted tasks are never marked completed and never automatically re-executed.
        ``WAITING_FOR_INPUT`` clarification tasks stay intact so users can resume them cleanly.
        """
        with self._lock:
            reconciled_records: list[TaskExecutionRecord] = []
            if self._repo is not None:
                rows = self._repo.reconcile_interrupted_tasks(session_id=session_id)
                for row in rows:
                    rec = self._from_dict(row)
                    self._tasks_by_id[rec.task_id] = rec
                    self._active_by_session[rec.session_id] = rec.task_id
                    reconciled_records.append(rec)
                return reconciled_records

            now = _utc_now_iso()
            for rec in self._tasks_by_id.values():
                if session_id is not None and rec.session_id != session_id:
                    continue
                if rec.state in (TaskState.PENDING, TaskState.RUNNING):
                    rec.state = TaskState.FAILED
                    rec.needs_reconciliation = True
                    if not rec.error:
                        rec.error = "Interrupted before completion could be verified."
                    rec.updated_at = now
                    reconciled_records.append(rec)
            return reconciled_records

    def cancel_active_task(self, session_id: str | None = None, reason: str = "Interrupted by user.") -> bool:
        with self._lock:
            if session_id is not None:
                target_sids = [session_id]
            else:
                target_sids = list(self._active_by_session.keys()) or ["default"]

            cancelled_any = False
            for sid in target_sids:
                tid = self._active_by_session.get(sid)
                rec = self._tasks_by_id.get(tid) if tid else None
                if rec is None:
                    rec = self._hydrate_latest_for_session(sid)
                if rec and rec.is_active():
                    rec.cancelled = True
                    rec.state = TaskState.FAILED
                    rec.error = reason
                    rec.non_idempotent_in_flight = False
                    rec.updated_at = _utc_now_iso()
                    self._save(rec)
                    logger.info("[TASK] Cancelled task %s for session %s (%s)", rec.task_id, sid, reason)
                    cancelled_any = True
            return cancelled_any

    def is_cancelled(self, task_id: str) -> bool:
        with self._lock:
            rec = self._get_or_load_by_id(task_id)
            return bool(rec and rec.cancelled)

    def get_session_task(self, session_id: str | None = None) -> TaskExecutionRecord | None:
        sid = session_id or "default"
        with self._lock:
            tid = self._active_by_session.get(sid)
            if tid and tid in self._tasks_by_id:
                return self._tasks_by_id.get(tid)
            return self._hydrate_latest_for_session(sid)

    def list_session_tasks(self, session_id: str, *, limit: int = 20) -> list[TaskExecutionRecord]:
        with self._lock:
            if self._repo is not None:
                rows = self._repo.list_tasks(session_id=session_id, limit=limit)
                return [self._from_dict(r) for r in rows]
            tasks = [t for t in self._tasks_by_id.values() if t.session_id == session_id]
            tasks.sort(key=lambda t: t.updated_at, reverse=True)
            return tasks[:limit]

    def get_state(self, session_id: str | None = None) -> TaskState:
        rec = self.get_session_task(session_id)
        return rec.state if rec else TaskState.IDLE

    def has_active_task(self, session_id: str | None = None) -> bool:
        rec = self.get_session_task(session_id)
        return bool(rec and rec.is_active())

    def has_executing_task(self, session_id: str | None = None) -> bool:
        """Return True if a task in ``session_id`` is currently ``PENDING`` or ``RUNNING``."""
        rec = self.get_session_task(session_id)
        return bool(rec and rec.state in (TaskState.PENDING, TaskState.RUNNING))

    def purge_session(self, session_id: str) -> None:
        """Evict cached task state for a permanently deleted session."""
        with self._lock:
            self._active_by_session.pop(session_id, None)
            to_remove = [tid for tid, rec in self._tasks_by_id.items() if rec.session_id == session_id]
            for tid in to_remove:
                self._tasks_by_id.pop(tid, None)

    def reset(self) -> None:
        with self._lock:
            self._tasks_by_id.clear()
            self._active_by_session.clear()


_global_task_manager: TaskStateManager | None = None
_global_task_lock = threading.Lock()


def get_task_state_manager() -> TaskStateManager:
    """Return the process-wide persistent TaskStateManager singleton."""
    global _global_task_manager
    with _global_task_lock:
        if _global_task_manager is None:
            _global_task_manager = TaskStateManager(persist=True)
        return _global_task_manager


def reset_task_state_manager() -> None:
    """Reset the global TaskStateManager singleton (for tests)."""
    global _global_task_manager
    with _global_task_lock:
        _global_task_manager = None
