"""Persistent Browser Session status, safe workspace controls, and teardown API routes."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Literal

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel, Field

from backend.browser.extension_bridge import (
    get_edge_extension_bridge,
    is_loopback_client_host,
)
from backend.browser.models import BrowserConnectionMode, BrowserConnectionState
from backend.browser.session_manager import get_browser_session_manager
from backend.security import (
    AuthContext,
    get_security_manager,
    get_token_manager,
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

extension_ws_router = APIRouter(prefix="/api/v1/browser", tags=["browser"])


def _resolve_sid(session_id: str | None, owner_id: str) -> str:
    return (session_id or "").strip() or ("default" if owner_id == "local" else f"default:{owner_id}")


def _ensure_not_blackout(detail: str = "Browser action is blocked in BLACKOUT mode.") -> None:
    if get_security_manager().is_blackout:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
        )


def _ensure_loopback_request(request: Request) -> None:
    host = request.client.host if request.client else None
    if not is_loopback_client_host(host):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Edge Companion Extension bridge accepts strictly local loopback connections only.",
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
    mode: Literal["auto", "user_edge_extension", "user_edge_cdp", "managed_profile"] = "managed_profile"
    authorized: bool = True
    cdp_url: str | None = Field(default=None, max_length=256)
    tab_id: str | None = Field(default=None, max_length=64)
    session_id: str | None = Field(default=None, max_length=128)


class BrowserExtensionRegisterRequest(BaseModel):
    extension_id: str = Field(..., min_length=1, max_length=64)
    browser_name: str = Field(default="Microsoft Edge", max_length=64)
    browser_version: str = Field(default="", max_length=256)
    tabs: list[dict[str, Any]] = Field(default_factory=list)


class BrowserExtensionTabsRequest(BaseModel):
    extension_id: str = Field(default="edge_default", min_length=1, max_length=64)
    tabs: list[dict[str, Any]] = Field(default_factory=list)


class BrowserExtensionCommandResultRequest(BaseModel):
    request_id: str = Field(..., min_length=1, max_length=128)
    ok: bool = True
    data: dict[str, Any] = Field(default_factory=dict)
    error: str | None = Field(default=None, max_length=1000)


@router.get("/edge/status")
def get_edge_connection_status(
    cdp_url: str | None = Query(default=None, max_length=256),
    auth: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    """Detect running local Microsoft Edge and whether Extension or CDP is reachable."""
    _ensure_not_blackout("Browser inspection is blocked in BLACKOUT mode.")
    owner_id = resolve_session_owner(auth)
    return get_browser_session_manager().detect_edge_browser(
        cdp_url=cdp_url,
        owner_id=owner_id,
    )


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
        tab_id=payload.tab_id,
        session_id=sid,
        owner_id=owner_id,
    )
    return {
        "active": True,
        "connected": ok,
        "message": msg,
        "browser_state": state.to_public_dict(include_screenshot=True),
    }


@router.post("/start-control")
def start_browser_control(
    session_id: str | None = Query(default=None, max_length=128),
    auth: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    """Explicitly start Hey Luck control on the authorized & selected Edge tab."""
    _ensure_not_blackout("Browser control is blocked in BLACKOUT mode.")
    owner_id = resolve_session_owner(auth)
    sid = _resolve_sid(session_id, owner_id)
    state, ok, msg = get_browser_session_manager().start_browser_control(
        session_id=sid,
        owner_id=owner_id,
    )
    if state is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=msg)
    return {
        "active": True,
        "started": ok,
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


# ---------------------------------------------------------------------------
# Authenticated Loopback Edge Companion Extension Bridge Endpoints
# ---------------------------------------------------------------------------


@router.post("/extension/register")
def register_edge_extension(
    payload: BrowserExtensionRegisterRequest,
    request: Request,
    auth: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    """Register a loopback Microsoft Edge Companion Extension instance for the authenticated owner."""
    _ensure_loopback_request(request)
    owner_id = resolve_session_owner(auth)
    status_info = get_edge_extension_bridge().register_extension(
        owner_id=owner_id,
        extension_id=payload.extension_id,
        browser_name=payload.browser_name,
        browser_version=payload.browser_version,
        tabs=payload.tabs,
    )
    return {"connected": True, **status_info}


@router.post("/extension/tabs")
def update_edge_extension_tabs(
    payload: BrowserExtensionTabsRequest,
    request: Request,
    auth: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    """Update discovered tabs from the local authenticated Edge Companion Extension."""
    _ensure_loopback_request(request)
    owner_id = resolve_session_owner(auth)
    tabs = get_edge_extension_bridge().update_tabs(
        owner_id=owner_id,
        extension_id=payload.extension_id,
        tabs=payload.tabs,
    )
    return {
        "updated": True,
        "tab_count": len(tabs),
        "tabs": [t.model_dump(mode="json") for t in tabs],
    }


@router.get("/extension/commands/next")
def poll_next_extension_command(
    request: Request,
    extension_id: str = Query(default="edge_default", min_length=1, max_length=64),
    auth: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    """Poll next authorized command queued for the Edge Companion Extension."""
    _ensure_loopback_request(request)
    _ensure_not_blackout("Browser extension control is blocked in BLACKOUT mode.")
    owner_id = resolve_session_owner(auth)
    cmd = get_edge_extension_bridge().pop_next_command(
        owner_id=owner_id,
        extension_id=extension_id,
    )
    return {"has_command": cmd is not None, "command": cmd}


@router.post("/extension/commands/result")
def submit_extension_command_result(
    payload: BrowserExtensionCommandResultRequest,
    request: Request,
    auth: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    """Submit execution result for an awaited Edge Companion Extension command."""
    _ensure_loopback_request(request)
    owner_id = resolve_session_owner(auth)
    matched = get_edge_extension_bridge().submit_command_result(
        owner_id=owner_id,
        request_id=payload.request_id,
        ok=payload.ok,
        data=payload.data,
        error=payload.error,
    )
    return {"accepted": matched, "request_id": payload.request_id}


@extension_ws_router.websocket("/extension/ws")
async def edge_extension_websocket(websocket: WebSocket) -> None:
    """Authenticated local-loopback WebSocket bridge for the Microsoft Edge Companion Extension."""
    client_host = websocket.client.host if websocket.client else None
    if not is_loopback_client_host(client_host):
        await websocket.close(code=1008)
        return

    await websocket.accept()
    bridge = get_edge_extension_bridge()
    owner_id: str | None = None
    extension_id = "edge_default"
    loop = asyncio.get_running_loop()
    outbound_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    def _ws_sender(payload: dict[str, Any]) -> None:
        if loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(outbound_queue.put_nowait, payload)
        except Exception:
            pass

    async def _sender_loop() -> None:
        while True:
            msg = await outbound_queue.get()
            await websocket.send_text(json.dumps(msg))

    sender_task = asyncio.create_task(_sender_loop())
    try:
        raw_first = await asyncio.wait_for(websocket.receive_text(), timeout=10.0)
        first_msg = json.loads(raw_first or "{}")
        if not isinstance(first_msg, dict) or first_msg.get("type") != "auth":
            await websocket.send_text(json.dumps({"type": "error", "error": "Authentication frame required."}))
            await websocket.close(code=1008)
            return

        token = str(first_msg.get("token") or "").strip()
        try:
            claims = get_token_manager().verify_token(token)
            owner_id = (claims.owner or claims.subject or "local").strip() or "local"
        except Exception:
            await websocket.send_text(json.dumps({"type": "error", "error": "Invalid or expired token."}))
            await websocket.close(code=1008)
            return

        extension_id = str(first_msg.get("extension_id") or "edge_default").strip() or "edge_default"
        reg_status = bridge.register_extension(
            owner_id=owner_id,
            extension_id=extension_id,
            browser_name=str(first_msg.get("browser_name") or "Microsoft Edge"),
            browser_version=str(first_msg.get("browser_version") or ""),
            tabs=list(first_msg.get("tabs") or []),
            ws_sender=_ws_sender,
        )
        await websocket.send_text(json.dumps({"type": "auth_ok", **reg_status}))

        while True:
            raw_msg = await websocket.receive_text()
            msg = json.loads(raw_msg or "{}")
            if not isinstance(msg, dict):
                continue
            mtype = str(msg.get("type") or "")
            if mtype == "tabs_update":
                bridge.update_tabs(
                    owner_id=owner_id,
                    extension_id=extension_id,
                    tabs=list(msg.get("tabs") or []),
                )
            elif mtype == "command_result":
                bridge.submit_command_result(
                    owner_id=owner_id,
                    request_id=str(msg.get("request_id") or ""),
                    ok=bool(msg.get("ok", True)),
                    data=msg.get("data") if isinstance(msg.get("data"), dict) else {},
                    error=str(msg.get("error")) if msg.get("error") is not None else None,
                )
            elif mtype == "ping":
                await websocket.send_text(json.dumps({"type": "pong"}))
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        sender_task.cancel()
        if owner_id is not None:
            bridge.disconnect_extension(owner_id=owner_id, extension_id=extension_id)
            mgr = get_browser_session_manager()
            for entry in mgr.list_sessions(owner_id=owner_id):
                if entry.connection_mode == BrowserConnectionMode.USER_EDGE_EXTENSION and entry.browser_authorized:
                    mgr.handle_disconnect_failure(
                        "Hey Luck Edge Extension connection closed.",
                        session_id=entry.session_id,
                        owner_id=owner_id,
                    )
