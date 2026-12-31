"""Persistent conversation session routes with strict owner isolation."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from backend.core.logging import get_logger
from backend.memory.managers.chat_orchestrator import get_chat_orchestrator
from backend.memory.storage.session_repository import ActiveTaskConflictError, SessionRecord
from backend.security.rate_limiter import rate_limit_dependency
from backend.security.token_auth import AuthContext, require_api_auth, resolve_auth_device_id, resolve_session_owner
from backend.tools.execution_context import ExecutionContext

logger = get_logger(__name__)

router = APIRouter(
    prefix="/api/v1/sessions",
    tags=["sessions"],
    dependencies=[
        Depends(require_api_auth),
        Depends(
            rate_limit_dependency(
                "sessions",
                setting_attr="rate_limit_chat_per_minute",
                default_limit=60,
                window_seconds=60.0,
            )
        ),
    ],
)


class CreateSessionRequest(BaseModel):
    """Payload to create a new persistent conversation session."""

    session_id: str | None = Field(default=None, min_length=1, max_length=128)
    title: str | None = Field(default=None, max_length=120)
    previous_session_id: str | None = Field(default=None, min_length=1, max_length=128)
    reset_browser_state: bool = False


class RenameSessionRequest(BaseModel):
    """Payload to rename an owned conversation session."""

    title: str = Field(..., min_length=1, max_length=120)


class DeleteSessionResponse(BaseModel):
    """Confirmation payload returned after permanent deletion of a session."""

    deleted: bool
    session_id: str


class SessionSummaryResponse(BaseModel):
    """Metadata view of a persisted conversation session."""

    session_id: str
    owner_id: str
    device_id: str | None = None
    title: str | None = None
    status: str
    started_at: str
    ended_at: str | None = None
    last_activity_at: str
    summary: str | None = None
    has_pending_confirmation: bool = False
    updated_at: str

    @classmethod
    def from_record(cls, rec: SessionRecord) -> SessionSummaryResponse:
        return cls(
            session_id=rec.session_id,
            owner_id=rec.owner_id,
            device_id=getattr(rec, "device_id", None),
            title=rec.title,
            status=rec.status,
            started_at=rec.started_at,
            ended_at=rec.ended_at,
            last_activity_at=rec.last_activity_at,
            summary=rec.summary,
            has_pending_confirmation=rec.pending_confirmation is not None,
            updated_at=rec.updated_at,
        )


class TurnResponse(BaseModel):
    """Serialized conversation turn."""

    role: str
    content: str
    session_id: str | None = None
    timestamp: str


class TaskStatusResponse(BaseModel):
    """Serialized persistent task status for recovery/clarification awareness."""

    task_id: str
    session_id: str
    execution_id: str
    user_request: str
    state: str
    clarification_question: str | None = None
    result: str | None = None
    error: str | None = None
    needs_reconciliation: bool = False
    non_idempotent_in_flight: bool = False
    reconciled: bool = False
    tools_executed: list[str] = Field(default_factory=list)
    updated_at: str


class SessionDetailResponse(SessionSummaryResponse):
    """Full persisted session view including turns, task state, and safe context."""

    pending_confirmation: dict[str, Any] | None = None
    context_snapshot: dict[str, Any] = Field(default_factory=dict)
    history: list[TurnResponse] = Field(default_factory=list)
    active_task: TaskStatusResponse | None = None
    needs_reconciliation: bool = False


class ReconcileTaskRequest(BaseModel):
    """Optional task ID to acknowledge after an interrupted run."""

    task_id: str | None = Field(default=None, max_length=64)


def _to_task_response(task: Any | None) -> TaskStatusResponse | None:
    if task is None:
        return None
    state_val = task.state.value if hasattr(task.state, "value") else str(task.state)
    return TaskStatusResponse(
        task_id=str(task.task_id),
        session_id=str(task.session_id),
        execution_id=str(getattr(task, "execution_id", task.task_id)),
        user_request=str(task.user_request),
        state=state_val,
        clarification_question=getattr(task, "clarification_question", None),
        result=getattr(task, "result", None),
        error=getattr(task, "error", None),
        needs_reconciliation=bool(getattr(task, "needs_reconciliation", False)),
        non_idempotent_in_flight=bool(getattr(task, "non_idempotent_in_flight", False)),
        reconciled=bool(getattr(task, "reconciled", False)),
        tools_executed=list(getattr(task, "tools_executed", []) or []),
        updated_at=str(getattr(task, "updated_at", "")),
    )


def _get_owned_session_or_404(session_id: str, owner_id: str) -> tuple[Any, SessionRecord]:
    orchestrator = get_chat_orchestrator()
    try:
        record = orchestrator.session_manager.get_session(session_id, owner_id=owner_id)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found.",
        )
    return orchestrator, record


@router.post("", response_model=SessionSummaryResponse, status_code=status.HTTP_201_CREATED)
def create_session(
    payload: CreateSessionRequest | None = None,
    auth: AuthContext = Depends(require_api_auth),
) -> SessionSummaryResponse:
    """Create a new persistent conversation session owned by the authenticated caller."""
    owner_id = resolve_session_owner(auth)
    device_id = resolve_auth_device_id(auth)
    orchestrator = get_chat_orchestrator()
    req = payload or CreateSessionRequest()
    try:
        record = orchestrator.session_manager.create_session(
            owner_id=owner_id,
            device_id=device_id,
            title=req.title,
            session_id=req.session_id,
            activate=False,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    if req.reset_browser_state or req.previous_session_id:
        try:
            ExecutionContext.get_instance().clear_camera_frame()
        except Exception:
            pass
        prev_sid = (req.previous_session_id or "").strip() or None
        for sid_to_clear in [s for s in (prev_sid, record.session_id) if s]:
            try:
                orchestrator._transactional_by_session.pop(sid_to_clear, None)
                orchestrator._routes_by_session.pop(sid_to_clear, None)
                sid_ctx = ExecutionContext.for_session(sid_to_clear)
                sid_ctx.set_metadata("transactional_context", None)
                sid_ctx.clear_camera_frame()
                orchestrator._set_pending_confirmation(sid_to_clear, None, owner_id=owner_id)
            except Exception:
                pass
            try:
                from backend.browser.session_manager import get_browser_session_manager

                get_browser_session_manager().reset_goal_state(
                    session_id=sid_to_clear,
                    owner_id=owner_id,
                )
            except Exception:
                pass
    return SessionSummaryResponse.from_record(record)


@router.get("", response_model=list[SessionSummaryResponse])
def list_sessions(
    status_filter: str | None = Query(default=None, alias="status"),
    include_archived: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(require_api_auth),
) -> list[SessionSummaryResponse]:
    """List persistent sessions owned by the authenticated caller (active only by default)."""
    owner_id = resolve_session_owner(auth)
    orchestrator = get_chat_orchestrator()
    records = orchestrator.session_manager.list_sessions(
        owner_id=owner_id,
        status=status_filter,
        include_archived=include_archived,
        limit=limit,
        offset=offset,
    )
    return [SessionSummaryResponse.from_record(r) for r in records]


@router.get("/archived", response_model=list[SessionSummaryResponse])
def list_archived_sessions(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(require_api_auth),
) -> list[SessionSummaryResponse]:
    """List only archived conversations owned by the authenticated caller."""
    owner_id = resolve_session_owner(auth)
    orchestrator = get_chat_orchestrator()
    records = orchestrator.session_manager.list_archived_sessions(
        owner_id=owner_id,
        limit=limit,
        offset=offset,
    )
    return [SessionSummaryResponse.from_record(r) for r in records]


@router.get("/{session_id}", response_model=SessionDetailResponse)
def get_session(
    session_id: str,
    limit: int | None = Query(default=None, ge=1, le=500),
    auth: AuthContext = Depends(require_api_auth),
) -> SessionDetailResponse:
    """Retrieve a persistent session, its chronological history, and latest task state."""
    owner_id = resolve_session_owner(auth)
    orchestrator, record = _get_owned_session_or_404(session_id, owner_id)
    turns = orchestrator.session_manager.get_full_history(
        session_id,
        owner_id=owner_id,
        limit=limit,
    )
    latest_task = orchestrator.task_state_manager.get_session_task(session_id)
    task_resp = _to_task_response(latest_task)
    summary = SessionSummaryResponse.from_record(record)
    return SessionDetailResponse(
        **summary.model_dump(),
        pending_confirmation=record.pending_confirmation,
        context_snapshot=record.context_snapshot,
        history=[
            TurnResponse(
                role=t.role,
                content=t.content,
                session_id=t.session_id,
                timestamp=t.timestamp.isoformat(),
            )
            for t in turns
        ],
        active_task=task_resp,
        needs_reconciliation=bool(task_resp and task_resp.needs_reconciliation),
    )


@router.get("/{session_id}/history", response_model=list[TurnResponse])
def get_session_history(
    session_id: str,
    limit: int | None = Query(default=None, ge=1, le=500),
    auth: AuthContext = Depends(require_api_auth),
) -> list[TurnResponse]:
    """Return chronological conversation turns for ``session_id``."""
    owner_id = resolve_session_owner(auth)
    orchestrator, _ = _get_owned_session_or_404(session_id, owner_id)
    turns = orchestrator.session_manager.get_full_history(
        session_id,
        owner_id=owner_id,
        limit=limit,
    )
    return [
        TurnResponse(
            role=t.role,
            content=t.content,
            session_id=t.session_id,
            timestamp=t.timestamp.isoformat(),
        )
        for t in turns
    ]


@router.post("/{session_id}/resume", response_model=SessionDetailResponse)
def resume_session(
    session_id: str,
    auth: AuthContext = Depends(require_api_auth),
) -> SessionDetailResponse:
    """Resume a session, rehydrating its turns, pending clarification/confirmation, and task state."""
    owner_id = resolve_session_owner(auth)
    orchestrator = get_chat_orchestrator()
    try:
        record = orchestrator.session_manager.resume_session(session_id, owner_id=owner_id)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found.",
        )
    turns = orchestrator.session_manager.get_full_history(session_id, owner_id=owner_id)
    latest_task = orchestrator.task_state_manager.get_session_task(session_id)
    task_resp = _to_task_response(latest_task)
    summary = SessionSummaryResponse.from_record(record)
    return SessionDetailResponse(
        **summary.model_dump(),
        pending_confirmation=record.pending_confirmation,
        context_snapshot=record.context_snapshot,
        history=[
            TurnResponse(
                role=t.role,
                content=t.content,
                session_id=t.session_id,
                timestamp=t.timestamp.isoformat(),
            )
            for t in turns
        ],
        active_task=task_resp,
        needs_reconciliation=bool(task_resp and task_resp.needs_reconciliation),
    )


@router.post("/{session_id}/activity", response_model=SessionSummaryResponse)
def touch_session_activity(
    session_id: str,
    auth: AuthContext = Depends(require_api_auth),
) -> SessionSummaryResponse:
    """Update last-activity timestamp for an owned session."""
    owner_id = resolve_session_owner(auth)
    orchestrator = get_chat_orchestrator()
    try:
        record = orchestrator.session_manager.touch_session(session_id, owner_id=owner_id)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found.",
        )
    return SessionSummaryResponse.from_record(record)


@router.post("/{session_id}/archive", response_model=SessionSummaryResponse)
def archive_session(
    session_id: str,
    auth: AuthContext = Depends(require_api_auth),
) -> SessionSummaryResponse:
    """Archive an owned conversation session."""
    owner_id = resolve_session_owner(auth)
    orchestrator = get_chat_orchestrator()
    try:
        record = orchestrator.session_manager.archive_session(session_id, owner_id=owner_id, status="archived")
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found.",
        )
    return SessionSummaryResponse.from_record(record)


@router.post("/{session_id}/unarchive", response_model=SessionSummaryResponse)
def unarchive_session(
    session_id: str,
    auth: AuthContext = Depends(require_api_auth),
) -> SessionSummaryResponse:
    """Restore an archived conversation back to the active list without duplicating or erasing turns."""
    owner_id = resolve_session_owner(auth)
    orchestrator = get_chat_orchestrator()
    try:
        record = orchestrator.session_manager.unarchive_session(session_id, owner_id=owner_id)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found.",
        )
    return SessionSummaryResponse.from_record(record)


@router.patch("/{session_id}", response_model=SessionSummaryResponse)
def rename_session(
    session_id: str,
    payload: RenameSessionRequest,
    auth: AuthContext = Depends(require_api_auth),
) -> SessionSummaryResponse:
    """Rename an owned conversation session."""
    owner_id = resolve_session_owner(auth)
    orchestrator = get_chat_orchestrator()
    try:
        record = orchestrator.session_manager.rename_session(
            session_id,
            payload.title,
            owner_id=owner_id,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found.",
        )
    return SessionSummaryResponse.from_record(record)


@router.delete("/{session_id}", response_model=DeleteSessionResponse)
def delete_session(
    session_id: str,
    auth: AuthContext = Depends(require_api_auth),
) -> DeleteSessionResponse:
    """Permanently delete an owned session, its turns, and its task records cleanly."""
    owner_id = resolve_session_owner(auth)
    orchestrator = get_chat_orchestrator()
    try:
        deleted = orchestrator.session_manager.delete_session(session_id, owner_id=owner_id)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ActiveTaskConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found.",
        )
    orchestrator.task_state_manager.purge_session(session_id)
    if session_id != "default":
        ExecutionContext.reset_instance(session_id)
    if hasattr(orchestrator, "_tools_by_session"):
        orchestrator._tools_by_session.pop(session_id, None)
    return DeleteSessionResponse(deleted=True, session_id=session_id)


@router.post("/{session_id}/end", response_model=SessionSummaryResponse)
def end_session(
    session_id: str,
    auth: AuthContext = Depends(require_api_auth),
) -> SessionSummaryResponse:
    """Explicitly end an owned conversation session."""
    owner_id = resolve_session_owner(auth)
    orchestrator = get_chat_orchestrator()
    try:
        record = orchestrator.session_manager.archive_session(session_id, owner_id=owner_id, status="ended")
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found.",
        )
    return SessionSummaryResponse.from_record(record)


@router.post("/{session_id}/reconcile", response_model=TaskStatusResponse)
def reconcile_session_task(
    session_id: str,
    payload: ReconcileTaskRequest | None = None,
    auth: AuthContext = Depends(require_api_auth),
) -> TaskStatusResponse:
    """Acknowledge/reconcile an interrupted task belonging to ``session_id``."""
    owner_id = resolve_session_owner(auth)
    orchestrator, _ = _get_owned_session_or_404(session_id, owner_id)
    target_task_id = payload.task_id if (payload and payload.task_id) else None
    if target_task_id is None:
        latest = orchestrator.task_state_manager.get_session_task(session_id)
        if latest is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No task found for session.")
        target_task_id = latest.task_id
    else:
        existing = orchestrator.task_state_manager._get_or_load_by_id(target_task_id)
        if existing is None or existing.session_id != session_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found in session.")
    reconciled = orchestrator.task_state_manager.mark_reconciled(target_task_id)
    if reconciled is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found.")
    resp = _to_task_response(reconciled)
    assert resp is not None
    return resp
