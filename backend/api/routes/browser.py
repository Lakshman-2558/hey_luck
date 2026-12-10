"""Persistent Browser Session status, safe workspace controls, and teardown API routes."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from backend.browser.models import BrowserConnectionState
from backend.browser.session_manager import get_browser_session_manager
from backend.security import (
    AuthContext,
    get_security_manager,
    rate_limit_dependency,
    require_api_auth,
)
from backend.security.token_auth import resolve_session_owner

router = APIRouter(
    prefix="/api/v1/browser",
    tags=["browser"],
    dependencies=[
        Depends(require_api_auth),
        Depends(
            rate_limit_dependency(
                "browser",
                setting_attr="rate_limit_mobile_per_minute",
                default_limit=120,
                window_seconds=60.0,
            )
        ),
    ],
)


def _resolve_sid(session_id: str | None, owner_id: str) -> str:
    return (session_id or "").strip() or ("default" if owner_id == "local" else f"default:{owner_id}")


def _ensure_not_blackout(detail: str = "Browser action is blocked in BLACKOUT mode.") -> None:
    if get_security_manager().is_blackout:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
        )


class BrowserTabActionRequest(BaseModel):
    tab_id: str = Field(..., min_length=1, max_length=64)
    session_id: str | None = Field(default=None, max_length=128)


class BrowserNavigateActionRequest(BaseModel):
    action: Literal["back", "refresh"]
    session_id: str | None = Field(default=None, max_length=128)


class BrowserSelectResultRequest(BaseModel):
    reference: str = Field(..., min_length=1, max_length=128)
    session_id: str | None = Field(default=None, max_length=128)


class BrowserConnectRequest(BaseModel):
    mode: Literal["user_edge_cdp", "managed_profile"] = "user_edge_cdp"
    authorized: bool = True
    cdp_url: str | None = Field(default=None, max_length=256)
    session_id: str | None = Field(default=None, max_length=128)


@router.get("/edge/status")
def get_edge_connection_status(
    cdp_url: str | None = Query(default=None, max_length=256),
    auth: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    """Detect running local Microsoft Edge and whether an authorized CDP endpoint is reachable."""
    _ensure_not_blackout("Browser inspection is blocked in BLACKOUT mode.")
    _ = resolve_session_owner(auth)
    return get_browser_session_manager().detect_edge_browser(cdp_url=cdp_url)


@router.post("/connect")
def connect_browser(
    payload: BrowserConnectRequest,
    auth: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    """Authorize and connect Hey Luck to the user's existing Edge browser (or explicit fallback)."""
    _ensure_not_blackout("Browser connection is blocked in BLACKOUT mode.")
    owner_id = resolve_session_owner(auth)
    sid = _resolve_sid(payload.session_id, owner_id)
    state, ok, msg = get_browser_session_manager().connect_browser(
        mode=payload.mode,
        authorized=payload.authorized,
        cdp_url=payload.cdp_url,
        session_id=sid,
        owner_id=owner_id,
    )
    return {
        "active": True,
        "connected": ok,
        "message": msg,
        "browser_state": state.to_public_dict(include_screenshot=True),
    }


@router.post("/disconnect")
def disconnect_browser(
    session_id: str | None = Query(default=None, max_length=128),
    auth: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    """Disconnect Hey Luck cleanly without closing the user's running Edge or login sessions."""
    owner_id = resolve_session_owner(auth)
    sid = _resolve_sid(session_id, owner_id)
    state = get_browser_session_manager().disconnect_browser(session_id=sid, owner_id=owner_id)
    if state is None:
        return {"active": False, "disconnected": True, "browser_state": None}
    return {
        "active": True,
        "disconnected": True,
        "message": state.connection_message,
        "browser_state": state.to_public_dict(include_screenshot=False),
    }


@router.post("/stop-control")
def stop_browser_control(
    session_id: str | None = Query(default=None, max_length=128),
    auth: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    """Immediately halt automated control and hand the tab back to the user without closing Edge."""
    owner_id = resolve_session_owner(auth)
    sid = _resolve_sid(session_id, owner_id)
    state = get_browser_session_manager().stop_browser_control(session_id=sid, owner_id=owner_id)
    if state is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No active browser session.")
    try:
        from backend.agent.task_state import get_task_state_manager
        get_task_state_manager().cancel_active_task(sid, reason="Browser control stopped by user.")
    except Exception:
        pass
    return {
        "active": True,
        "stopped": True,
        "browser_state": state.to_public_dict(include_screenshot=True),
    }


@router.get("/state")
def get_browser_state(
    session_id: str | None = Query(default=None, max_length=128),
    include_screenshot: bool = Query(default=True),
    auth: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    """Return current persistent browser task state for the authenticated owner + session."""
    _ensure_not_blackout("Browser inspection is blocked in BLACKOUT mode.")
    owner_id = resolve_session_owner(auth)
    sid = _resolve_sid(session_id, owner_id)
    mgr = get_browser_session_manager()
    entry = mgr.get_entry(session_id=sid, owner_id=owner_id)
    state = (
        entry.state.model_copy(deep=True)
        if entry is not None
        else mgr.get_state(session_id=sid, owner_id=owner_id)
    )
    if state is None:
        return {"active": False, "browser_state": None}
    if (
        entry is not None
        and state.browser_authorized
        and state.connection_state
        not in (
            BrowserConnectionState.DISCONNECTED,
            BrowserConnectionState.AWAITING_AUTHORIZATION,
            BrowserConnectionState.DISCONNECTED_AFTER_FAILURE,
        )
    ):
        try:
            tabs, active_id = entry.driver.list_tabs()
            if tabs:
                with entry.lock:
                    entry.state.tabs = tabs
                    if active_id:
                        entry.state.active_tab_id = active_id
                    state = entry.state.model_copy(deep=True)
        except Exception:
            pass
    return {
        "active": True,
        "browser_state": state.to_public_dict(include_screenshot=include_screenshot),
    }


@router.post("/tabs/switch")
def switch_browser_tab(
    payload: BrowserTabActionRequest,
    auth: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    """Switch and select the active controlled tab inside the user's browser session."""
    _ensure_not_blackout("Browser tab switching is blocked in BLACKOUT mode.")
    owner_id = resolve_session_owner(auth)
    sid = _resolve_sid(payload.session_id, owner_id)
    state, ok, msg = get_browser_session_manager().select_controlled_tab(
        payload.tab_id,
        session_id=sid,
        owner_id=owner_id,
    )
    if state is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=msg)
    return {
        "active": True,
        "success": ok,
        "message": msg,
        "browser_state": state.to_public_dict(include_screenshot=True),
    }


@router.post("/tabs/select")
def select_browser_tab(
    payload: BrowserTabActionRequest,
    auth: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    """Explicitly select which open Edge tab Hey Luck can inspect and control."""
    return switch_browser_tab(payload, auth=auth)


@router.post("/tabs/close")
def close_browser_tab(
    payload: BrowserTabActionRequest,
    auth: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    """Close a tab inside the user's persistent browser session."""
    _ensure_not_blackout("Browser tab closing is blocked in BLACKOUT mode.")
    owner_id = resolve_session_owner(auth)
    sid = _resolve_sid(payload.session_id, owner_id)
    state, ok, msg = get_browser_session_manager().close_tab(
        payload.tab_id,
        session_id=sid,
        owner_id=owner_id,
    )
    if state is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=msg)
    return {
        "active": True,
        "success": ok,
        "message": msg,
        "browser_state": state.to_public_dict(include_screenshot=True),
    }


@router.post("/navigate")
def navigate_browser(
    payload: BrowserNavigateActionRequest,
    auth: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    """Perform safe history navigation (back or refresh) on the active persistent tab."""
    _ensure_not_blackout("Browser navigation is blocked in BLACKOUT mode.")
    owner_id = resolve_session_owner(auth)
    sid = _resolve_sid(payload.session_id, owner_id)
    mgr = get_browser_session_manager()
    if payload.action == "back":
        state, ok, msg = mgr.navigate_back(session_id=sid, owner_id=owner_id)
    else:
        state, ok, msg = mgr.refresh_observation(
            include_screenshot=True,
            session_id=sid,
            owner_id=owner_id,
        )
    if state is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=msg)
    return {
        "active": True,
        "success": ok,
        "message": msg,
        "browser_state": state.to_public_dict(include_screenshot=True),
    }


@router.post("/select-result")
def select_browser_result(
    payload: BrowserSelectResultRequest,
    auth: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    """Open a preserved search result directly from the Browser Workspace UI."""
    _ensure_not_blackout("Browser result selection is blocked in BLACKOUT mode.")
    owner_id = resolve_session_owner(auth)
    sid = _resolve_sid(payload.session_id, owner_id)
    state, ok, msg = get_browser_session_manager().select_search_result(
        payload.reference,
        session_id=sid,
        owner_id=owner_id,
    )
    if state is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=msg)
    return {
        "active": True,
        "success": ok,
        "message": msg,
        "browser_state": state.to_public_dict(include_screenshot=True),
    }


@router.post("/pause")
def pause_browser_session(
    session_id: str | None = Query(default=None, max_length=128),
    reason: str = Query(default="Paused by user", max_length=200),
    auth: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    """Safely pause the persistent browser session while preserving state in SQLite."""
    _ensure_not_blackout("Browser control is blocked in BLACKOUT mode.")
    owner_id = resolve_session_owner(auth)
    sid = _resolve_sid(session_id, owner_id)
    state = get_browser_session_manager().pause_session(reason, session_id=sid, owner_id=owner_id)
    if state is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No active browser session.")
    return {
        "active": True,
        "browser_state": state.to_public_dict(include_screenshot=True),
    }


@router.post("/resume")
def resume_browser_session(
    session_id: str | None = Query(default=None, max_length=128),
    auth: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    """Reconcile live webpage state and safely resume a paused or restored browser task."""
    _ensure_not_blackout("Browser resumption is blocked in BLACKOUT mode.")
    owner_id = resolve_session_owner(auth)
    sid = _resolve_sid(session_id, owner_id)
    state, report = get_browser_session_manager().reconcile_session_on_resume(
        session_id=sid,
        owner_id=owner_id,
    )
    if state is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=report.get("reason", "Session not found."))
    return {
        "active": state.status.value != "cancelled",
        "reconciliation": report,
        "browser_state": state.to_public_dict(include_screenshot=True),
    }


@router.post("/close")
def close_browser_session(
    session_id: str | None = Query(default=None, max_length=128),
    auth: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    """Close and clean up the persistent browser session for the authenticated owner + session."""
    owner_id = resolve_session_owner(auth)
    sid = _resolve_sid(session_id, owner_id)
    closed = get_browser_session_manager().close_session(session_id=sid, owner_id=owner_id)
    return {"closed": closed, "session_id": sid}
