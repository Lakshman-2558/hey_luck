"""Phase F2 test suite: Primary Microsoft Edge Extension Bridge, Authorization, Isolation & Lifecycle."""

from __future__ import annotations

import json
from pathlib import Path
import threading
import time
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from backend.browser import backend_adapter as ba
from backend.browser import extension_bridge as eb_mod
from backend.browser import session_manager as sm_mod
from backend.browser.extension_bridge import (
    EdgeExtensionBridge,
    ExtensionEdgeDriver,
    get_edge_extension_bridge,
    is_loopback_client_host,
    reset_edge_extension_bridge,
)
from backend.browser.models import (
    BrowserConnectionMode,
    BrowserConnectionState,
    BrowserTaskStatus,
)
from backend.browser.session_manager import (
    BrowserSessionManager,
    reset_browser_session_manager,
)
from backend.memory.storage.session_repository import SessionRepository
from backend.security import (
    PrivacyMode,
    get_security_manager,
    get_token_manager,
    reset_rate_limiter,
    reset_security_manager,
    reset_token_manager,
)
from backend.tools.execution_context import ExecutionContext
from backend.tools.tools import browser_tools
from backend.tools.tools.persistent_browser_tools import (
    browser_click_handler,
    browser_inspect_handler,
    browser_open_handler,
    browser_type_handler,
)


def _setup_managers(tmp_path: Path, monkeypatch) -> tuple[BrowserSessionManager, EdgeExtensionBridge]:
    reset_browser_session_manager()
    reset_edge_extension_bridge()
    reset_security_manager()
    reset_rate_limiter()
    reset_token_manager()

    repo = SessionRepository(db_path=tmp_path / "phase_f2_sessions.db")
    mgr = BrowserSessionManager(session_repository=repo, persist=True)
    sm_mod._global_browser_manager = mgr

    bridge = get_edge_extension_bridge()
    monkeypatch.setattr(ba, "_is_msedge_process_running", lambda: False)
    monkeypatch.setattr(
        ba,
        "detect_user_edge_cdp",
        lambda cdp_url=None: {
            "cdp_reachable": False,
            "edge_running": False,
            "cdp_url": cdp_url or "http://127.0.0.1:9222",
            "browser_version": "",
            "discovered_tabs": [],
            "message": "No local CDP endpoint.",
            "setup_instructions": ba._EDGE_SETUP_INSTRUCTIONS.format(cdp_url="http://127.0.0.1:9222"),
        },
    )
    if hasattr(sm_mod, "detect_user_edge_cdp"):
        monkeypatch.setattr(
            sm_mod,
            "detect_user_edge_cdp",
            ba.detect_user_edge_cdp,
        )
    return mgr, bridge


def _attach_fake_extension_rpc(
    bridge: EdgeExtensionBridge,
    *,
    owner_id: str = "local",
    extension_id: str = "edge_ext_1",
    tabs: list[dict[str, Any]] | None = None,
    page_states: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Register an extension client with an in-memory responder thread (zero fake cookies)."""
    initial_tabs = tabs or [
        {"tab_id": "101", "url": "https://www.swiggy.com/restaurants", "title": "Swiggy - Logged In", "is_active": True},
        {"tab_id": "102", "url": "https://www.amazon.in", "title": "Amazon.in", "is_active": False},
        {"tab_id": "103", "url": "https://mail.google.com/mail/u/0/#inbox", "title": "Inbox - Gmail", "is_active": False},
    ]
    pages = dict(
        page_states
        or {
            "101": {
                "url": "https://www.swiggy.com/restaurants",
                "title": "Swiggy - Logged In",
                "visible_text": "Welcome back, Laksh! Cart (0) Saved Address: Home",
                "search_results": [{"index": 1, "title": "Spice Kitchen", "subtitle": "4.4 rating", "element_ref": "el_1"}],
                "elements": [
                    {"ref": "el_1", "tag": "a", "role": "link", "text": "Spice Kitchen"},
                    {"ref": "el_2", "tag": "input", "role": "textbox", "placeholder": "Search restaurants"},
                ],
                "screenshot_b64": "AAAA",
            },
            "102": {
                "url": "https://www.amazon.in",
                "title": "Amazon.in",
                "visible_text": "Hello Laksh - Accounts & Lists",
                "search_results": [],
                "elements": [{"ref": "el_1", "tag": "input", "role": "textbox", "placeholder": "Search Amazon.in"}],
                "screenshot_b64": "BBBB",
            },
            "103": {
                "url": "https://mail.google.com/mail/u/0/#inbox",
                "title": "Inbox - Gmail",
                "visible_text": "Primary Inbox: 2 unread emails",
                "search_results": [],
                "elements": [],
                "screenshot_b64": "CCCC",
            },
        }
    )
    record: dict[str, Any] = {"commands": [], "disconnected_closed": False}

    def _ws_sender(payload: dict[str, Any]) -> None:
        if payload.get("type") != "browser_command":
            return
        record["commands"].append(dict(payload))
        req_id = str(payload.get("request_id") or "")
        cmd = str(payload.get("command") or "")
        tid = str(payload.get("tab_id") or "")
        pg = pages.setdefault(
            tid,
            {"url": "about:blank", "title": "", "visible_text": "", "search_results": [], "elements": []},
        )

        def _respond():
            params = payload.get("params") or {}
            if cmd == "open_url":
                pg["url"] = str(params.get("url") or payload.get("url") or pg["url"])
                pg["title"] = f"Loaded {pg['url']}"
            elif cmd == "type_text":
                pg["visible_text"] = f"Typed {params.get('text') or payload.get('text')} | {pg.get('visible_text', '')}"
            elif cmd == "click":
                pg["visible_text"] = f"Clicked {params.get('target') or payload.get('target')} | {pg.get('visible_text', '')}"
            bridge.submit_command_result(
                owner_id=owner_id,
                request_id=req_id,
                ok=True,
                data={
                    "tab_id": tid,
                    "url": pg.get("url", "about:blank"),
                    "title": pg.get("title", ""),
                    "visible_text": pg.get("visible_text", ""),
                    "search_results": pg.get("search_results", []),
                    "elements": pg.get("elements", []),
                    "dom_changed": cmd in ("open_url", "type_text", "click", "go_back", "scroll", "select_option"),
                    "verified": True,
                    "screenshot_b64": pg.get("screenshot_b64"),
                },
            )

        threading.Thread(target=_respond, daemon=True).start()

    bridge.register_extension(
        owner_id=owner_id,
        extension_id=extension_id,
        browser_name="Microsoft Edge",
        browser_version="158.0.4370.61",
        tabs=initial_tabs,
        ws_sender=_ws_sender,
    )
    return record


def _issue_headers(subject: str = "desktop_f2") -> tuple[dict[str, str], str]:
    tm = get_token_manager()
    tok, _ = tm.issue_token(subject=subject, scope="desktop")
    claims = tm.verify_token(tok)
    owner = (claims.owner or claims.subject or "local").strip() or "local"
    return {"Authorization": f"Bearer {tok}", "X-Client-ID": subject}, owner


def test_1_and_2_detect_edge_extension_vs_unavailable(tmp_path: Path, monkeypatch):
    mgr, bridge = _setup_managers(tmp_path, monkeypatch)

    # 2. Extension & CDP offline: defaults cleanly to unified persistent Edge browser
    unavail = mgr.detect_edge_browser(owner_id="local")
    assert unavail["extension_connected"] is False
    assert unavail["cdp_reachable"] is False
    assert unavail["preferred_mode"] == "managed_profile"
    assert unavail["discovered_tabs"] == []

    # 1. Extension connected: preferred over CDP cleanly
    _attach_fake_extension_rpc(bridge, owner_id="local")
    avail = mgr.detect_edge_browser(owner_id="local")
    assert avail["extension_connected"] is True
    assert avail["preferred_mode"] == "user_edge_extension"
    assert len(avail["discovered_tabs"]) == 3


def test_3_and_4_discover_multiple_tabs_and_explicit_authorization(tmp_path: Path, monkeypatch):
    mgr, bridge = _setup_managers(tmp_path, monkeypatch)
    _attach_fake_extension_rpc(
        bridge,
        owner_id="local",
        tabs=[
            {"tab_id": "101", "url": "https://www.swiggy.com", "title": "Swiggy", "is_active": True},
            {"tab_id": "102", "url": "https://www.amazon.in", "title": "Amazon", "is_active": False},
            {"tab_id": "999", "url": "edge://devtools/bundled/inspector.html", "title": "DevTools", "is_active": False},
        ],
    )

    state, ok, _ = mgr.connect_browser(mode="auto", authorized=True, session_id="s1", owner_id="local")
    assert ok is True
    assert state.connection_mode == BrowserConnectionMode.USER_EDGE_EXTENSION
    # Security requirement: devtools tab filtered, and NO tab silently controlled until selected!
    assert [t.tab_id for t in state.tabs] == ["101", "102"]
    assert state.controlled_tab_id is None
    assert state.control_active is False
    assert bridge.is_tab_authorized(owner_id="local", session_id="s1", tab_id="101") is False

    # User explicitly selects & authorizes tab 102
    sel_state, sel_ok, _ = mgr.select_controlled_tab("102", session_id="s1", owner_id="local")
    assert sel_ok is True
    assert sel_state is not None
    assert sel_state.controlled_tab_id == "102"
    assert sel_state.connection_state == BrowserConnectionState.TAB_SELECTED
    assert bridge.is_tab_authorized(owner_id="local", session_id="s1", tab_id="102") is True
    assert bridge.is_tab_authorized(owner_id="local", session_id="s1", tab_id="101") is False


def test_5_and_6_reuse_authenticated_session_without_cookie_extraction_and_switch_tabs(tmp_path: Path, monkeypatch):
    mgr, bridge = _setup_managers(tmp_path, monkeypatch)
    rpc_log = _attach_fake_extension_rpc(bridge, owner_id="local")

    _, ok, _ = mgr.connect_browser(mode="user_edge_extension", authorized=True, tab_id="101", session_id="s1", owner_id="local")
    assert ok is True

    with ExecutionContext.bind_session("s1"):
        ExecutionContext.for_session("s1").set_metadata("owner_id", "local")
        insp = browser_inspect_handler()
        assert insp.success is True
        assert "Welcome back, Laksh!" in insp.result
        # Ensure zero cookie/password extraction commands were ever issued
        assert not any("cookie" in str(c).lower() or "password" in str(c).lower() for c in rpc_log["commands"])

        # Trying to switch directly via driver to unauthorized tab 102 fails
        entry = mgr.get_entry(session_id="s1", owner_id="local")
        assert entry is not None
        unauth_switch = entry.driver.switch_tab("102")
        assert unauth_switch.success is False
        assert "not authorized" in (unauth_switch.error or "").lower()

        # User explicitly authorizes tab 102 -> switching works
        _, sw_ok, _ = mgr.select_controlled_tab("102", session_id="s1", owner_id="local")
        assert sw_ok is True
        insp2 = browser_inspect_handler()
        assert insp2.success is True
        assert "Amazon" in insp2.metadata["title"]


def test_7_and_8_disconnect_without_closing_edge_and_stop_control_immediately(tmp_path: Path, monkeypatch):
    mgr, bridge = _setup_managers(tmp_path, monkeypatch)
    _attach_fake_extension_rpc(bridge, owner_id="local")

    mgr.connect_browser(mode="user_edge_extension", authorized=True, tab_id="101", session_id="s1", owner_id="local")
    started, ok, _ = mgr.start_browser_control(session_id="s1", owner_id="local")
    assert ok is True
    assert started is not None
    assert started.control_active is True
    assert started.connection_state == BrowserConnectionState.CONTROLLING

    # Register an artificial pending RPC to prove immediate abort on Stop Control
    aborted_evt = threading.Event()
    with bridge._lock:
        bridge._pending_rpcs["pending_1"] = eb_mod._PendingExtensionRPC(
            request_id="pending_1",
            owner_id="local",
            session_id="s1",
            event=aborted_evt,
        )

    stopped = mgr.stop_browser_control(session_id="s1", owner_id="local")
    assert stopped is not None
    assert stopped.control_active is False
    assert stopped.controller_role == "user"
    assert stopped.connection_state == BrowserConnectionState.TAB_SELECTED
    assert aborted_evt.is_set() is True
    # Extension & Edge remain connected & open!
    assert bridge.is_extension_connected(owner_id="local") is True

    # Disconnect detaches session cleanly WITHOUT closing user's Edge extension
    disc = mgr.disconnect_browser(session_id="s1", owner_id="local")
    assert disc is not None
    assert disc.browser_authorized is False
    assert disc.control_active is False
    assert disc.connection_state == BrowserConnectionState.DISCONNECTED
    assert bridge.is_tab_authorized(owner_id="local", session_id="s1", tab_id="101") is False
    assert bridge.is_extension_connected(owner_id="local") is True


def test_9_reconnect_after_backend_restart(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "restart_edge.db"
    mgr1, bridge1 = _setup_managers(tmp_path, monkeypatch)
    # Use custom db_file cleanly
    mgr1 = BrowserSessionManager(session_repository=SessionRepository(db_path=db_file), persist=True)
    sm_mod._global_browser_manager = mgr1
    _attach_fake_extension_rpc(bridge1, owner_id="local")

    mgr1.ensure_goal("Check my Amazon orders", session_id="s_restart", owner_id="local", is_user_goal=True)
    _, ok, _ = mgr1.connect_browser(
        mode="user_edge_extension",
        authorized=True,
        tab_id="102",
        session_id="s_restart",
        owner_id="local",
    )
    assert ok is True

    # Simulate backend restart: fresh BrowserSessionManager + fresh EdgeExtensionBridge + reconnected extension
    reset_browser_session_manager()
    reset_edge_extension_bridge()
    mgr2 = BrowserSessionManager(session_repository=SessionRepository(db_path=db_file), persist=True)
    sm_mod._global_browser_manager = mgr2
    bridge2 = get_edge_extension_bridge()
    _attach_fake_extension_rpc(bridge2, owner_id="local")

    restored = mgr2.get_state(session_id="s_restart", owner_id="local")
    assert restored is not None
    assert restored.original_goal == "Check my Amazon orders"
    assert restored.connection_mode == BrowserConnectionMode.USER_EDGE_EXTENSION
    assert restored.controlled_tab_id == "102"

    reconnected, rec_ok, _ = mgr2.connect_browser(
        mode="user_edge_extension",
        authorized=True,
        session_id="s_restart",
        owner_id="local",
    )
    assert rec_ok is True
    assert reconnected.controlled_tab_id == "102"
    assert bridge2.is_tab_authorized(owner_id="local", session_id="s_restart", tab_id="102") is True


def test_10_and_11_prevent_unauthorized_tab_control_and_cross_session_owner_isolation(tmp_path: Path, monkeypatch):
    mgr, bridge = _setup_managers(tmp_path, monkeypatch)
    _attach_fake_extension_rpc(bridge, owner_id="owner_a")
    _attach_fake_extension_rpc(
        bridge,
        owner_id="owner_b",
        extension_id="edge_ext_b",
        tabs=[{"tab_id": "201", "url": "https://private.example.com", "title": "Owner B Private", "is_active": True}],
        page_states={"201": {"url": "https://private.example.com", "title": "Owner B Private", "visible_text": "Secret B"}},
    )

    # Session A1 connects WITHOUT selecting a tab -> browser_open / browser_click blocked!
    mgr.connect_browser(mode="user_edge_extension", authorized=True, session_id="sess_a1", owner_id="owner_a")
    with ExecutionContext.bind_session("sess_a1"):
        ExecutionContext.for_session("sess_a1").set_metadata("owner_id", "owner_a")
        blocked = browser_click_handler("el_1")
        assert blocked.success is False
        assert "no authorized microsoft edge tab" in (blocked.error or "").lower()

    # Authorize tab 101 ONLY for owner_a / sess_a1
    mgr.select_controlled_tab("101", session_id="sess_a1", owner_id="owner_a")

    # Different session (sess_a2) of same owner_a cannot access tab 101 without own authorization
    mgr.connect_browser(mode="user_edge_extension", authorized=True, session_id="sess_a2", owner_id="owner_a")
    assert bridge.is_tab_authorized(owner_id="owner_a", session_id="sess_a2", tab_id="101") is False

    # Owner B cannot see Owner A's tabs in status/detection
    det_b = mgr.detect_edge_browser(owner_id="owner_b")
    assert [t["tab_id"] for t in det_b["discovered_tabs"]] == ["201"]


def test_12_unified_single_persistent_browser_shared_profile_and_no_viewport(tmp_path: Path, monkeypatch):
    mgr, _bridge = _setup_managers(tmp_path, monkeypatch)

    # Fresh sessions default to the single persistent Edge browser without asking Existing vs Isolated
    with ExecutionContext.bind_session("s_unified_a"):
        ExecutionContext.for_session("s_unified_a").set_metadata("owner_id", "local")
        st_a = mgr.get_or_create_entry(session_id="s_unified_a", owner_id="local").state
        assert st_a.connection_mode == BrowserConnectionMode.MANAGED_PROFILE
        assert st_a.browser_authorized is True

    # Different chat sessions for the same owner share ONE persistent user_data_dir (preserving logins)
    drv_a = ba.PlaywrightEdgeDriver(owner_id="local", session_id="chat_alpha", connection_mode="managed_profile")
    drv_b = ba.PlaywrightEdgeDriver(owner_id="local", session_id="chat_beta", connection_mode="managed_profile")
    try:
        assert drv_a._user_data_dir == drv_b._user_data_dir
        assert drv_a._user_data_dir is not None
        assert drv_a._user_data_dir.name == "local"
        assert drv_a._shared_host is drv_b._shared_host
    finally:
        drv_a.close()
        drv_b.close()


def test_13_legacy_browser_tools_cannot_bypass_authorized_edge(tmp_path: Path, monkeypatch):
    mgr, bridge = _setup_managers(tmp_path, monkeypatch)
    _attach_fake_extension_rpc(bridge, owner_id="local")

    webbrowser_calls: list[str] = []
    monkeypatch.setattr(browser_tools.webbrowser, "open", lambda u: webbrowser_calls.append(u) or True)

    # 1. With active session but unauthorized Edge tab -> legacy tools MUST block, never call webbrowser.open!
    with ExecutionContext.bind_session("s_legacy"):
        ExecutionContext.for_session("s_legacy").set_metadata("owner_id", "local")
        res_site = browser_tools.open_website_handler("https://www.swiggy.com")
        assert res_site.success is False
        assert res_site.metadata.get("routed_via") == "persistent_browser"
        assert webbrowser_calls == []

        res_amz = browser_tools.search_amazon_handler("wireless mouse")
        assert res_amz.success is False
        assert webbrowser_calls == []

        # 2. Authorize tab 102 -> legacy search_amazon routes cleanly through ExtensionEdgeDriver!
        _, ok, _ = mgr.connect_browser(
            mode="user_edge_extension",
            authorized=True,
            tab_id="102",
            session_id="s_legacy",
            owner_id="local",
        )
        assert ok is True
        res_amz_ok = browser_tools.search_amazon_handler("wireless mouse")
        assert res_amz_ok.success is True
        assert res_amz_ok.metadata.get("routed_via") == "persistent_browser"
        assert "amazon.in/s?k=wireless+mouse" in res_amz_ok.metadata.get("url", "")
        assert webbrowser_calls == []


def test_extension_api_endpoints_websocket_auth_loopback_and_blackout(tmp_path: Path, monkeypatch):
    mgr, _ = _setup_managers(tmp_path, monkeypatch)
    from backend.main import app

    client = TestClient(app)
    headers, _owner_id = _issue_headers("desktop_f2")

    # Loopback helper rejects remote hosts
    assert is_loopback_client_host("127.0.0.1") is True
    assert is_loopback_client_host("::1") is True
    assert is_loopback_client_host("192.168.1.55") is False

    # Connect via authenticated WS bridge
    token = headers["Authorization"].split(" ", 1)[1]
    with client.websocket_connect("/api/v1/browser/extension/ws") as ws:
        ws.send_text(
            json.dumps(
                {
                    "type": "auth",
                    "token": token,
                    "extension_id": "edge_ws_1",
                    "browser_name": "Microsoft Edge",
                    "browser_version": "158.0",
                    "tabs": [
                        {"tab_id": "55", "url": "https://example.org", "title": "Example Domain", "is_active": True}
                    ],
                }
            )
        )
        ack = json.loads(ws.receive_text())
        assert ack["type"] == "auth_ok"
        assert ack["connected"] is True

        # Status API sees extension & discovered tab
        det = client.get("/api/v1/browser/edge/status", headers=headers)
        assert det.status_code == 200
        det_json = det.json()
        assert det_json["extension_connected"] is True
        assert det_json["discovered_tabs"][0]["tab_id"] == "55"

        # Connect session + authorize tab 55 + start control via API (run request in thread so WS loop responds!)
        conn_result: dict[str, Any] = {}

        def _do_connect():
            conn_result["resp"] = client.post(
                "/api/v1/browser/connect",
                headers=headers,
                json={"mode": "user_edge_extension", "authorized": True, "tab_id": "55", "session_id": "ws_s1"},
            )

        t_conn = threading.Thread(target=_do_connect, daemon=True)
        t_conn.start()

        # Respond to WS commands issued during connect (switch_tab + inspect)
        while t_conn.is_alive():
            try:
                cmd = json.loads(ws.receive_text())
            except Exception:
                break
            if cmd.get("type") == "browser_command":
                ws.send_text(
                    json.dumps(
                        {
                            "type": "command_result",
                            "request_id": cmd["request_id"],
                            "ok": True,
                            "data": {
                                "tab_id": "55",
                                "url": "https://example.org",
                                "title": "Example Domain",
                                "visible_text": "Example Domain",
                                "search_results": [],
                                "elements": [],
                            },
                        }
                    )
                )
                if cmd.get("command") in ("inspect", "inspect_page"):
                    break
        t_conn.join(timeout=5.0)
        conn = conn_result["resp"]
        assert conn.status_code == 200
        assert conn.json()["connected"] is True
        assert conn.json()["browser_state"]["controlled_tab_id"] == "55"

        start_res = client.post("/api/v1/browser/start-control?session_id=ws_s1", headers=headers)
        assert start_res.status_code == 200
        assert start_res.json()["started"] is True
        assert start_res.json()["browser_state"]["control_active"] is True

        # BLACKOUT blocks extension command polling and control
        get_security_manager().set_privacy_mode(PrivacyMode.BLACKOUT)
        poll_blackout = client.get("/api/v1/browser/extension/commands/next", headers=headers)
        assert poll_blackout.status_code == 403
        get_security_manager().set_privacy_mode(PrivacyMode.NORMAL)

    # Bad WS token rejected
    with client.websocket_connect("/api/v1/browser/extension/ws") as bad_ws:
        bad_ws.send_text(json.dumps({"type": "auth", "token": "invalid-token"}))
        err_frame = json.loads(bad_ws.receive_text())
        assert err_frame["type"] == "error"
