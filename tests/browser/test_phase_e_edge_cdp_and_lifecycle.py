"""Phase E test suite: Personal Edge CDP integration, lifecycle safety, asyncio isolation & multi-app workflows."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import pytest

from backend.browser import backend_adapter as ba
from backend.browser import session_manager as sm_mod
from backend.browser.models import (
    BrowserConnectionMode,
    BrowserConnectionState,
    BrowserTaskStatus,
)
from backend.browser.session_manager import (
    BrowserSessionManager,
    reset_browser_session_manager,
)
from backend.core.config import get_settings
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
from backend.tools.tools.persistent_browser_tools import (
    browser_click_handler,
    browser_inspect_handler,
    browser_open_handler,
    browser_tabs_handler,
    browser_type_handler,
)


def _reset_managers(tmp_path: Path) -> BrowserSessionManager:
    reset_browser_session_manager()
    repo = SessionRepository(db_path=tmp_path / "phase_e_sessions.db")
    mgr = BrowserSessionManager(session_repository=repo, persist=True)
    sm_mod._global_browser_manager = mgr
    return mgr


def _patch_edge_detect(monkeypatch, payload: dict):
    monkeypatch.setattr(ba, "detect_user_edge_cdp", lambda cdp_url=None: dict(payload))
    if hasattr(sm_mod, "detect_user_edge_cdp"):
        monkeypatch.setattr(sm_mod, "detect_user_edge_cdp", lambda cdp_url=None: dict(payload))
    monkeypatch.setenv("HEY_LUCK_BROWSER_CDP_URL", "http://127.0.0.1:9222")
    monkeypatch.setattr(get_settings(), "browser_cdp_url", "http://127.0.0.1:9222", raising=False)


def _make_mock_cdp_playwright(tabs_spec: list[tuple[str, str]]):
    """Build mock Playwright objects representing an already-running logged-in Edge over CDP."""
    pages = []
    for url, title in tabs_spec:
        pg = MagicMock()
        pg.is_closed.return_value = False
        pg.url = url
        pg.title.return_value = title
        pg.bring_to_front.return_value = None
        pg.goto.return_value = None
        pg.wait_for_load_state.return_value = None
        pg.screenshot.return_value = b"\xff\xd8\xff\xe0MOCKJPEG"
        pg.evaluate.return_value = {
            "url": url,
            "title": title,
            "visibleText": f"Logged-in page content for {title}",
            "elements": [],
            "searchResults": [],
            "cartSummary": {},
            "formFields": {},
            "documentInfo": {},
            "modals": [],
            "hasPasswordField": False,
            "hasCaptchaIframe": False,
        }
        pages.append(pg)

    ctx = MagicMock()
    ctx.pages = list(pages)

    def _new_page():
        pg = MagicMock()
        pg.is_closed.return_value = False
        pg.url = "about:blank"
        pg.title.return_value = ""
        pg.evaluate.return_value = {"url": "about:blank", "title": "", "visibleText": "", "elements": []}
        ctx.pages.append(pg)
        return pg

    ctx.new_page.side_effect = _new_page

    browser = MagicMock()
    browser.is_connected.return_value = True
    browser.contexts = [ctx]

    pw = MagicMock()
    pw.chromium.connect_over_cdp.return_value = browser
    return pw, browser, ctx, pages


class TestPhaseECDPDetectionAndAdoption:
    def test_loopback_cdp_policy_rejects_remote_hosts(self):
        assert ba.is_loopback_cdp_url("http://127.0.0.1:9222")[0] is True
        assert ba.is_loopback_cdp_url("http://localhost:9222")[0] is True
        assert ba.is_loopback_cdp_url("http://[::1]:9222")[0] is True
        assert ba.is_loopback_cdp_url("ws://127.0.0.1:9222/devtools/browser/abc")[0] is True
        assert ba.is_loopback_cdp_url("ws://evil.example:9222/devtools/browser/abc")[0] is False
        assert ba.is_loopback_cdp_url("http://192.168.1.25:9222")[0] is False
        assert ba.is_loopback_cdp_url("http://evil.example:9222")[0] is False
        assert ba.is_loopback_cdp_url("")[0] is False

    def test_resolve_cdp_ws_endpoint_prefers_loopback_websocket_and_blocks_remote(self, monkeypatch):
        class _WsResp:
            def __init__(self, ws_url: str):
                self._raw = json.dumps({"webSocketDebuggerUrl": ws_url}).encode("utf-8")

            def read(self):
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class _Opener:
            def __init__(self, ws_url: str):
                self._ws = ws_url

            def open(self, url: str, timeout: float = 1.5):
                return _WsResp(self._ws)

        monkeypatch.setattr(
            ba.urllib.request,
            "build_opener",
            lambda *a, **k: _Opener("ws://127.0.0.1:9222/devtools/browser/xyz"),
        )
        assert ba._resolve_cdp_ws_endpoint("http://127.0.0.1:9222") == "ws://127.0.0.1:9222/devtools/browser/xyz"

        # Never redirect to a non-loopback WebSocket host
        monkeypatch.setattr(
            ba.urllib.request,
            "build_opener",
            lambda *a, **k: _Opener("ws://attacker.example:9222/devtools/browser/xyz"),
        )
        assert ba._resolve_cdp_ws_endpoint("http://127.0.0.1:9222") == "http://127.0.0.1:9222"

    def test_detect_user_edge_cdp_parses_tabs_and_reports_instructions_when_down(self, monkeypatch):
        class _FakeResp:
            def __init__(self, payload):
                self._raw = json.dumps(payload).encode("utf-8")

            def read(self):
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def _fake_urlopen(url: str, timeout: float = 1.5):
            if url.endswith("/json/version"):
                return _FakeResp({"Browser": "Edg/136.0.0.0"})
            if url.endswith("/json/list"):
                return _FakeResp(
                    [
                        {"type": "page", "url": "https://www.swiggy.com", "title": "Swiggy"},
                        {"type": "page", "url": "devtools://devtools/bundled/inspector.html", "title": "DevTools"},
                        {"type": "page", "url": "https://mail.google.com", "title": "Gmail"},
                    ]
                )
            raise OSError("unexpected url")

        class _FakeOpener:
            def open(self, url: str, timeout: float = 1.5):
                return _fake_urlopen(url, timeout=timeout)

        class _FailOpener:
            def open(self, url: str, timeout: float = 1.5):
                raise OSError("refused")

        monkeypatch.setattr(ba.urllib.request, "build_opener", lambda *a, **k: _FakeOpener())
        monkeypatch.setattr(ba, "_is_msedge_process_running", lambda: True)

        detected = ba.detect_user_edge_cdp("http://127.0.0.1:9222")
        assert detected["cdp_reachable"] is True
        assert detected["edge_running"] is True
        assert detected["browser_version"] == "Edg/136.0.0.0"
        urls = [t["url"] for t in detected["discovered_tabs"]]
        assert urls == ["https://www.swiggy.com", "https://mail.google.com"]

        # Unreachable while Edge is running -> returns explicit launch instructions (no silent fallback)
        monkeypatch.setattr(ba.urllib.request, "build_opener", lambda *a, **k: _FailOpener())
        down = ba.detect_user_edge_cdp("http://127.0.0.1:9222")
        assert down["cdp_reachable"] is False
        assert down["edge_running"] is True
        assert "--remote-debugging-port=9222" in down["setup_instructions"]

    def test_cdp_attach_adopts_existing_tabs_without_blank_tab_or_new_context(self, monkeypatch):
        pw, browser, ctx, pages = _make_mock_cdp_playwright(
            [
                ("about:blank", "New Tab"),
                ("https://www.swiggy.com/restaurants", "Swiggy Food"),
                ("https://www.amazon.in/cart", "Amazon Cart"),
            ]
        )
        import playwright.sync_api as pw_sync

        monkeypatch.setattr(pw_sync, "sync_playwright", lambda: MagicMock(start=lambda: pw))

        driver = ba.PlaywrightEdgeDriver(
            cdp_url="http://127.0.0.1:9222",
            connection_mode="user_edge_cdp",
        )
        try:
            conn_res = driver.connect_existing()
            assert conn_res.success is True
            # Must NEVER create an isolated incognito context or a spurious blank tab on connect!
            browser.new_context.assert_not_called()
            ctx.new_page.assert_not_called()

            tabs, active_id = driver.list_tabs()
            assert len(tabs) == 3
            active_tab = next(t for t in tabs if t.tab_id == active_id)
            assert active_tab.url == "https://www.swiggy.com/restaurants"

            # Disconnect detaches Playwright WITHOUT closing the user's Edge browser or pages
            driver.disconnect()
            browser.close.assert_called_once()
            for pg in pages:
                pg.close.assert_not_called()
        finally:
            driver.close()


class TestPhaseELifecycleControlsAndFailureSafety:
    def test_no_silent_fallback_when_user_edge_cdp_fails(self, tmp_path: Path, monkeypatch):
        mgr = _reset_managers(tmp_path)
        _patch_edge_detect(
            monkeypatch,
            {
                "cdp_reachable": False,
                "edge_running": True,
                "cdp_url": "http://127.0.0.1:9222",
                "discovered_tabs": [],
                "message": "Edge is running without remote debugging port 9222.",
                "setup_instructions": "msedge.exe --remote-debugging-port=9222",
            },
        )

        state, ok, msg = mgr.connect_browser(
            mode="user_edge_cdp",
            authorized=True,
            session_id="sess-cdp-fail",
            owner_id="local",
        )
        assert ok is False
        assert state.connection_mode == BrowserConnectionMode.USER_EDGE_CDP
        assert state.connection_state == BrowserConnectionState.DISCONNECTED_AFTER_FAILURE
        assert state.browser_authorized is False
        assert "9222" in msg

        # Calling a tool in DISCONNECTED_AFTER_FAILURE is blocked truthfully (no silent fallback launch)
        with ExecutionContext.bind_session("sess-cdp-fail"):
            res = browser_open_handler("https://www.swiggy.com")
        assert res.success is False
        assert "reconnect" in (res.error or "").lower() or "disconnected" in (res.error or "").lower() or "9222" in (res.error or "")

    def test_authorization_tab_selection_stop_control_pause_and_disconnect(self, tmp_path: Path, monkeypatch):
        mgr = _reset_managers(tmp_path)
        pw, browser, ctx, pages = _make_mock_cdp_playwright(
            [
                ("https://www.swiggy.com", "Swiggy"),
                ("https://mail.google.com", "Gmail"),
            ]
        )
        import playwright.sync_api as pw_sync

        monkeypatch.setattr(pw_sync, "sync_playwright", lambda: MagicMock(start=lambda: pw))
        _patch_edge_detect(
            monkeypatch,
            {
                "cdp_reachable": True,
                "edge_running": True,
                "cdp_url": "http://127.0.0.1:9222",
                "discovered_tabs": [],
                "message": "Reachable",
                "setup_instructions": "",
            },
        )

        # 1. Explicit awaiting_authorization blocks control
        st_wait, ok_wait, _ = mgr.connect_browser(
            mode="user_edge_cdp",
            authorized=False,
            session_id="sess-ctrl",
            owner_id="local",
        )
        assert ok_wait is False
        assert st_wait.connection_state == BrowserConnectionState.AWAITING_AUTHORIZATION
        with ExecutionContext.bind_session("sess-ctrl"):
            blocked_res = browser_inspect_handler()
        assert blocked_res.success is False
        assert "authorization" in (blocked_res.error or "").lower()

        # 2. Authorize connection -> discovers both Edge tabs without spawning a blank tab
        st_conn, ok_conn, _ = mgr.connect_browser(
            mode="user_edge_cdp",
            authorized=True,
            session_id="sess-ctrl",
            owner_id="local",
        )
        assert ok_conn is True
        assert st_conn.browser_authorized is True
        assert st_conn.connection_state == BrowserConnectionState.TAB_SELECTED
        assert len(st_conn.tabs) == 2

        # 3. User selects tab #2 (Gmail) as controlled tab
        gmail_tab = next(t for t in st_conn.tabs if "mail.google.com" in t.url)
        st_sel, ok_sel, _ = mgr.select_controlled_tab(
            gmail_tab.tab_id,
            session_id="sess-ctrl",
            owner_id="local",
        )
        assert ok_sel is True
        assert st_sel.controlled_tab_id == gmail_tab.tab_id

        # Tool respects controlled_tab_id even if driver active tab drifted to tab #1
        entry = mgr.get_entry(session_id="sess-ctrl", owner_id="local")
        assert entry is not None
        swiggy_tab = next(t for t in st_conn.tabs if "swiggy" in t.url)
        entry.driver.switch_tab(swiggy_tab.tab_id)

        with ExecutionContext.bind_session("sess-ctrl"):
            insp = browser_inspect_handler()
        assert insp.success is True
        assert insp.metadata["url"] == "https://mail.google.com"
        # After tool finishes cleanly, controller_role returns to user
        assert mgr.get_state(session_id="sess-ctrl", owner_id="local").control_active is False

        # 4. Pause blocks tools; Resume restores access
        paused = mgr.pause_session(session_id="sess-ctrl", owner_id="local", reason="Paused by user")
        assert paused is not None
        assert paused.status == BrowserTaskStatus.PAUSED
        assert paused.connection_state == BrowserConnectionState.PAUSED
        with ExecutionContext.bind_session("sess-ctrl"):
            p_res = browser_inspect_handler()
        assert p_res.success is False

        resumed, _ = mgr.reconcile_session_on_resume(session_id="sess-ctrl", owner_id="local")
        assert resumed is not None
        assert resumed.connection_state == BrowserConnectionState.TAB_SELECTED

        # 5. Stop Control halts active automation without closing Edge
        mgr.mark_controlling(True, session_id="sess-ctrl", owner_id="local")
        stopped = mgr.stop_browser_control(session_id="sess-ctrl", owner_id="local")
        assert stopped is not None
        assert stopped.control_active is False
        assert stopped.controller_role == "user"
        for pg in pages:
            pg.close.assert_not_called()

        # 6. Disconnect detaches without closing Edge and blocks subsequent tool calls
        disconnected = mgr.disconnect_browser(session_id="sess-ctrl", owner_id="local")
        assert disconnected is not None
        assert disconnected.connection_state == BrowserConnectionState.DISCONNECTED
        assert disconnected.browser_authorized is False
        for pg in pages:
            pg.close.assert_not_called()
        with ExecutionContext.bind_session("sess-ctrl"):
            disc_res = browser_open_handler("https://www.amazon.in")
        assert disc_res.success is False


class TestPhaseEAsyncioAndCrashRecovery:
    def test_driver_works_inside_running_asyncio_loop_and_recovers_after_disconnect(self, monkeypatch):
        """Ensure Playwright worker thread never throws 'Playwright Sync API inside the asyncio loop' even when called from async context or after crash."""
        import playwright.sync_api as pw_sync

        starts = {"count": 0}
        stops = {"count": 0}
        pw1, browser1, _, _ = _make_mock_cdp_playwright([("http://local.test/1", "Tab 1")])
        pw2, browser2, _, _ = _make_mock_cdp_playwright([("http://local.test/1", "Tab 1")])
        pw1.stop.side_effect = lambda: stops.__setitem__("count", stops["count"] + 1)
        pw2.stop.side_effect = lambda: stops.__setitem__("count", stops["count"] + 1)

        def _fake_start():
            starts["count"] += 1
            return pw1 if starts["count"] == 1 else pw2

        monkeypatch.setattr(pw_sync, "sync_playwright", lambda: MagicMock(start=_fake_start))

        driver = ba.PlaywrightEdgeDriver(
            cdp_url="http://127.0.0.1:9222",
            connection_mode="user_edge_cdp",
        )

        async def _drive_from_async():
            res1 = driver.connect_existing()
            assert res1.success is True
            assert starts["count"] == 1

            # Simulate browser disconnect/crash on first connection
            browser1.is_connected.return_value = False

            res2 = driver.inspect_page(include_screenshot=False)
            assert res2.success is True
            # Verify prior Playwright runtime was stopped cleanly BEFORE restarting on worker thread
            assert starts["count"] == 2
            assert stops["count"] >= 1

        try:
            asyncio.run(_drive_from_async())
        finally:
            driver.close()


class TestPhaseERoutesSecurityAndIsolation:
    def _build_test_client(self, tmp_path: Path, monkeypatch):
        _reset_managers(tmp_path)
        reset_security_manager()
        reset_token_manager()
        reset_rate_limiter()
        monkeypatch.setenv("HEY_LUCK_BROWSER_CDP_URL", "http://127.0.0.1:9222")
        monkeypatch.setattr(get_settings(), "browser_cdp_url", "http://127.0.0.1:9222", raising=False)
        from backend.main import app

        return TestClient(app)

    def test_edge_routes_require_auth_enforce_owner_isolation_and_respect_blackout(
        self, tmp_path: Path, monkeypatch
    ):
        pw, _, _, _ = _make_mock_cdp_playwright(
            [
                ("https://www.swiggy.com", "Swiggy"),
                ("https://www.amazon.in", "Amazon"),
            ]
        )
        import playwright.sync_api as pw_sync

        monkeypatch.setattr(pw_sync, "sync_playwright", lambda: MagicMock(start=lambda: pw))
        _patch_edge_detect(
            monkeypatch,
            {
                "cdp_reachable": True,
                "edge_running": True,
                "cdp_url": "http://127.0.0.1:9222",
                "browser_version": "Edg/136",
                "discovered_tabs": [
                    {"tab_id": "t1", "url": "https://www.swiggy.com", "title": "Swiggy", "is_active": True}
                ],
                "message": "Reachable",
                "setup_instructions": "",
            },
        )

        client = self._build_test_client(tmp_path, monkeypatch)

        # Unauthenticated calls fail
        assert client.get("/api/v1/browser/edge/status").status_code in (401, 403)
        assert client.post("/api/v1/browser/connect", json={"mode": "user_edge_cdp"}).status_code in (401, 403)

        # Pair two distinct clients (desktop_a vs mobile_b)
        tm = get_token_manager()
        tok_a, _ = tm.issue_token(subject="desktop_a", scope="desktop")
        tok_b, _ = tm.issue_token(subject="mobile_b", scope="mobile")
        hdr_a = {"Authorization": f"Bearer {tok_a}", "X-Client-ID": "desktop_a"}
        hdr_b = {"Authorization": f"Bearer {tok_b}", "X-Client-ID": "mobile_b"}

        r_stat = client.get("/api/v1/browser/edge/status", headers=hdr_a)
        assert r_stat.status_code == 200
        assert r_stat.json()["cdp_reachable"] is True

        r_conn = client.post(
            "/api/v1/browser/connect",
            headers=hdr_a,
            json={"mode": "user_edge_cdp", "authorized": True, "session_id": "sess-a"},
        )
        assert r_conn.status_code == 200
        body = r_conn.json()
        assert body["connected"] is True
        tabs = body["browser_state"]["tabs"]
        assert len(tabs) == 2

        # Select second tab via /tabs/select
        r_sel = client.post(
            "/api/v1/browser/tabs/select",
            headers=hdr_a,
            json={"tab_id": tabs[1]["tab_id"], "session_id": "sess-a"},
        )
        assert r_sel.status_code == 200
        assert r_sel.json()["browser_state"]["controlled_tab_id"] == tabs[1]["tab_id"]

        # Owner B cannot access or hijack owner A's session
        assert client.get("/api/v1/browser/state?session_id=sess-a", headers=hdr_b).json()["active"] is False
        assert client.post("/api/v1/browser/stop-control?session_id=sess-a", headers=hdr_b).status_code == 404

        # BLACKOUT blocks browser inspection and connection
        sec = get_security_manager()
        sec.set_privacy_mode(PrivacyMode.BLACKOUT)
        assert client.get("/api/v1/browser/edge/status", headers=hdr_a).status_code == 403
        assert client.post(
            "/api/v1/browser/connect",
            headers=hdr_a,
            json={"mode": "user_edge_cdp", "authorized": True, "session_id": "sess-a"},
        ).status_code == 403
        assert client.get("/api/v1/browser/state?session_id=sess-a", headers=hdr_a).status_code == 403

        sec.set_privacy_mode(PrivacyMode.NORMAL)
        r_disc = client.post("/api/v1/browser/disconnect?session_id=sess-a", headers=hdr_a)
        assert r_disc.status_code == 200
        assert r_disc.json()["disconnected"] is True


class TestPhaseEMultiDomainTabContinuity:
    def test_multi_app_existing_edge_tabs_discover_select_and_preserve_context(
        self, tmp_path: Path, monkeypatch
    ):
        """Verify Swiggy, Amazon, Gmail, Research, Booking & Document Edge tabs are discovered and controlled selectively."""
        mgr = _reset_managers(tmp_path)
        multi_tabs = [
            ("https://www.swiggy.com/restaurants", "Swiggy Food Delivery"),
            ("https://www.amazon.in/cart", "Amazon Shopping Cart"),
            ("https://mail.google.com/mail/u/0/#inbox", "Gmail Inbox"),
            ("https://docs.python.org/3/library/asyncio.html", "Python Asyncio Research"),
            ("https://booking.example/hotel-reservation", "Hotel Reservation"),
            ("https://archive.example/report.pdf", "Annual Report PDF"),
        ]
        pw, browser, ctx, pages = _make_mock_cdp_playwright(multi_tabs)
        import playwright.sync_api as pw_sync

        monkeypatch.setattr(pw_sync, "sync_playwright", lambda: MagicMock(start=lambda: pw))
        _patch_edge_detect(
            monkeypatch,
            {
                "cdp_reachable": True,
                "edge_running": True,
                "cdp_url": "http://127.0.0.1:9222",
                "discovered_tabs": [],
                "message": "Reachable",
                "setup_instructions": "",
            },
        )

        st_conn, ok, _ = mgr.connect_browser(
            mode="user_edge_cdp",
            authorized=True,
            session_id="multi-domain-1",
            owner_id="local",
        )
        assert ok is True
        assert len(st_conn.tabs) == 6
        ctx.new_page.assert_not_called()

        # Select Gmail tab, inspect, then switch to Amazon tab and type query without opening extra windows
        gmail_tab = next(t for t in st_conn.tabs if "mail.google.com" in t.url)
        amazon_tab = next(t for t in st_conn.tabs if "amazon.in" in t.url)
        mgr.select_controlled_tab(gmail_tab.tab_id, session_id="multi-domain-1", owner_id="local")
        with ExecutionContext.bind_session("multi-domain-1"):
            r_gmail = browser_inspect_handler()
            assert r_gmail.success is True
            assert "Gmail" in (r_gmail.metadata.get("title") or "")

            r_tab = browser_tabs_handler(action="switch", tab_id_or_index=amazon_tab.tab_id)
            assert r_tab.success is True
            r_amazon = browser_inspect_handler()
            assert "Amazon" in (r_amazon.metadata.get("title") or "")

        brief = mgr.format_context_brief(session_id="multi-domain-1", owner_id="local")
        assert "tab_selected" in brief or "user_edge_cdp" in brief
        assert "delivery" in brief.lower() or "preferences" in brief.lower()

        # Simulate restart reconciliation: preserves tabs cleanly, marks disconnected & user-controlled
        mgr.reconcile_interrupted_tasks()
        reconciled = mgr._repo.get_browser_session("multi-domain-1", owner_id="local")
        assert reconciled is not None
        assert reconciled["control_active"] is False
        assert reconciled["controller_role"] == "user"
        assert reconciled["connection_state"] == "disconnected"
        assert len(reconciled["tabs"]) == 6

