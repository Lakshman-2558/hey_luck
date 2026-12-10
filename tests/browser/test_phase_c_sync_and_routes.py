"""Focused Phase C tests: scoped WebSocket sync, browser routes, close broadcast, and screenshots."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

import backend.browser.session_manager as bsm_mod
from backend.main import app
from backend.api.routes.stream import ACTIVE_QUEUE_META, ACTIVE_QUEUES, broadcast_event_sync
from backend.browser.backend_adapter import BrowserActionResult, BrowserDriver, PlaywrightEdgeDriver
from backend.browser.models import (
    BrowserTabInfo,
    PageElementInfo,
    PageObservation,
    SearchResultItem,
)
from backend.browser.session_manager import BrowserSessionManager, reset_browser_session_manager
from backend.security import (
    PrivacyMode,
    get_security_manager,
    get_token_manager,
    reset_rate_limiter,
    reset_security_manager,
    reset_token_manager,
)


class _StubBrowserDriver(BrowserDriver):
    """Deterministic in-memory BrowserDriver supporting tabs, history, results, and screenshots."""

    def __init__(self) -> None:
        self.tabs: dict[str, BrowserTabInfo] = {
            "tab_1": BrowserTabInfo(
                tab_id="tab_1",
                url="https://swiggy.example/search?q=pav+bhaji",
                title="Swiggy Search",
                is_active=True,
            ),
            "tab_2": BrowserTabInfo(
                tab_id="tab_2",
                url="https://swiggy.example/cart",
                title="Your Cart",
                is_active=False,
            ),
        }
        self.active_tab_id: str | None = "tab_1"
        self.closed_session = False

    def is_connected(self) -> bool:
        return not self.closed_session

    def _tab_list(self) -> list[BrowserTabInfo]:
        out: list[BrowserTabInfo] = []
        for tid, info in self.tabs.items():
            out.append(info.model_copy(update={"is_active": tid == self.active_tab_id}))
        return out

    def open_url(self, url: str, *, new_tab: bool = False) -> BrowserActionResult:
        if new_tab or not self.active_tab_id:
            tid = f"tab_{len(self.tabs) + 1}"
            self.tabs[tid] = BrowserTabInfo(tab_id=tid, url=url, title="Opened Page", is_active=True)
            self.active_tab_id = tid
        else:
            cur = self.tabs[self.active_tab_id]
            self.tabs[self.active_tab_id] = cur.model_copy(update={"url": url, "title": "Opened Page"})
        obs = PageObservation(url=url, title="Opened Page", screenshot_b64="/9j/4AAQOPEN")
        return BrowserActionResult(
            success=True,
            verified=True,
            url=url,
            title="Opened Page",
            message=f"Opened {url}",
            observation=obs,
            tabs=self._tab_list(),
            active_tab_id=self.active_tab_id,
        )

    def inspect_page(self, *, include_screenshot: bool = True) -> BrowserActionResult:
        cur = self.tabs[self.active_tab_id] if self.active_tab_id else BrowserTabInfo(tab_id="tab_1")
        obs = PageObservation(
            url=cur.url,
            title=cur.title,
            visible_text="Menu items ready",
            screenshot_b64="/9j/4AAQREFRESH" if include_screenshot else None,
        )
        return BrowserActionResult(
            success=True,
            verified=True,
            url=cur.url,
            title=cur.title,
            message=f"Refreshed {cur.title}",
            observation=obs,
            tabs=self._tab_list(),
            active_tab_id=self.active_tab_id,
        )

    def click(self, target: str, *, container: str = "") -> BrowserActionResult:
        cur = self.tabs[self.active_tab_id] if self.active_tab_id else BrowserTabInfo(tab_id="tab_1")
        next_url = "https://swiggy.example/restaurant/bombay-corner"
        next_title = "Bombay Corner — Menu"
        if self.active_tab_id:
            self.tabs[self.active_tab_id] = cur.model_copy(update={"url": next_url, "title": next_title})
        obs = PageObservation(
            url=next_url,
            title=next_title,
            visible_text=f"Selected {target}",
            screenshot_b64="/9j/4AAQSELECTED",
        )
        return BrowserActionResult(
            success=True,
            verified=True,
            url=next_url,
            title=next_title,
            message=f"Clicked {target}",
            observation=obs,
            tabs=self._tab_list(),
            active_tab_id=self.active_tab_id,
        )

    def type_text(self, target: str, text: str, *, submit: bool = False, clear_first: bool = True, container: str = "") -> BrowserActionResult:
        return self.inspect_page(include_screenshot=True)

    def select_option(self, target: str, value: str, *, container: str = "") -> BrowserActionResult:
        return self.inspect_page(include_screenshot=True)

    def scroll(self, direction: str = "down", amount: int = 500, *, target: str = "") -> BrowserActionResult:
        return self.inspect_page(include_screenshot=True)

    def go_back(self) -> BrowserActionResult:
        cur = self.tabs[self.active_tab_id] if self.active_tab_id else BrowserTabInfo(tab_id="tab_1")
        back_url = "https://swiggy.example/search?q=pav+bhaji"
        back_title = "Swiggy Search"
        if self.active_tab_id:
            self.tabs[self.active_tab_id] = cur.model_copy(update={"url": back_url, "title": back_title})
        obs = PageObservation(
            url=back_url,
            title=back_title,
            visible_text="Back to results",
            screenshot_b64="/9j/4AAQBACK",
        )
        return BrowserActionResult(
            success=True,
            verified=True,
            url=back_url,
            title=back_title,
            message=f"Navigated back to {back_url}",
            observation=obs,
            tabs=self._tab_list(),
            active_tab_id=self.active_tab_id,
        )

    def switch_tab(self, tab_id_or_index: str | int) -> BrowserActionResult:
        tid = str(tab_id_or_index)
        if tid not in self.tabs:
            return BrowserActionResult(success=False, verified=False, error=f"Tab '{tid}' not found.")
        self.active_tab_id = tid
        cur = self.tabs[tid]
        obs = PageObservation(
            url=cur.url,
            title=cur.title,
            visible_text=f"Active tab {cur.title}",
            screenshot_b64="/9j/4AAQTABSWITCH",
        )
        return BrowserActionResult(
            success=True,
            verified=True,
            url=cur.url,
            title=cur.title,
            message=f"Switched to tab {tid}",
            observation=obs,
            tabs=self._tab_list(),
            active_tab_id=tid,
        )

    def close_tab(self, tab_id: str | None = None) -> BrowserActionResult:
        tid = tab_id or self.active_tab_id or ""
        if tid not in self.tabs:
            return BrowserActionResult(success=False, verified=False, error=f"Tab '{tid}' not found.")
        self.tabs.pop(tid, None)
        remaining = list(self.tabs.keys())
        self.active_tab_id = remaining[0] if remaining else None
        if self.active_tab_id:
            cur = self.tabs[self.active_tab_id]
            obs = PageObservation(
                url=cur.url,
                title=cur.title,
                screenshot_b64="/9j/4AAQTABCLOSE",
            )
            return BrowserActionResult(
                success=True,
                verified=True,
                url=cur.url,
                title=cur.title,
                message=f"Closed tab {tid}",
                observation=obs,
                tabs=self._tab_list(),
                active_tab_id=self.active_tab_id,
            )
        return BrowserActionResult(
            success=True,
            verified=True,
            message=f"Closed tab {tid}",
            tabs=[],
            active_tab_id=None,
        )

    def wait_for_update(self, *, text: str | None = None, timeout_ms: int = 5000) -> BrowserActionResult:
        return self.inspect_page(include_screenshot=True)

    def capture_screenshot(self) -> BrowserActionResult:
        return self.inspect_page(include_screenshot=True)

    def list_tabs(self) -> tuple[list[BrowserTabInfo], str | None]:
        return self._tab_list(), self.active_tab_id

    def close(self) -> None:
        self.closed_session = True


@pytest.fixture(autouse=True)
def _reset_phase_c(monkeypatch: pytest.MonkeyPatch):
    reset_browser_session_manager()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()
    ACTIVE_QUEUES.clear()
    ACTIVE_QUEUE_META.clear()
    mgr = BrowserSessionManager(driver_factory=lambda _owner, _sid: _StubBrowserDriver())
    monkeypatch.setattr(bsm_mod, "_global_browser_manager", mgr)
    yield mgr
    reset_browser_session_manager()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()
    ACTIVE_QUEUES.clear()
    ACTIVE_QUEUE_META.clear()


def test_broadcast_event_sync_enforces_owner_and_session_scoping() -> None:
    loop = asyncio.new_event_loop()
    try:
        q_alice_s1: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        q_alice_s2: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        q_alice_unbound: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        q_bob_s1: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

        for q, owner, sid in [
            (q_alice_s1, "alice", "sess-1"),
            (q_alice_s2, "alice", "sess-2"),
            (q_alice_unbound, "alice", None),
            (q_bob_s1, "bob", "sess-1"),
        ]:
            ACTIVE_QUEUES.add((loop, q))
            ACTIVE_QUEUE_META[q] = {"owner_id": owner, "session_id": sid}

        broadcast_event_sync(
            "browser_state",
            {"session_id": "sess-1", "owner_id": "alice", "browser_state": {"session_id": "sess-1"}},
            target_owner_id="alice",
            target_session_id="sess-1",
        )
        loop.run_until_complete(asyncio.sleep(0))

        assert not q_alice_s1.empty()
        assert q_alice_s1.get_nowait()["session_id"] == "sess-1"
        assert not q_alice_unbound.empty()
        assert q_alice_s2.empty()  # Different session under same owner is excluded
        assert q_bob_s1.empty()  # Different owner is excluded even with same session_id
    finally:
        loop.close()


def test_websocket_receives_scoped_browser_state_and_close_event(_reset_phase_c: BrowserSessionManager) -> None:
    mgr = _reset_phase_c
    tm = get_token_manager()
    tok_alice, _ = tm.issue_token(subject="alice", scope="desktop", owner="alice")
    tok_bob, _ = tm.issue_token(subject="bob", scope="desktop", owner="bob")

    client = TestClient(app)
    with client.websocket_connect(
        "/api/v1/stream?client_id=alice_win&session_id=sess-a",
        headers={"Authorization": f"Bearer {tok_alice}"},
    ) as ws_alice, client.websocket_connect(
        "/api/v1/stream?client_id=bob_win&session_id=sess-a",
        headers={"Authorization": f"Bearer {tok_bob}"},
    ) as ws_bob:
        assert ws_alice.receive_json()["type"] == "privacy_mode"
        assert ws_bob.receive_json()["type"] == "privacy_mode"

        # Update alice's sess-b (alice's socket is bound to sess-a -> filtered)
        mgr.ensure_goal("Search dessert", session_id="sess-b", owner_id="alice")
        # Update alice's sess-a (alice's socket receives it; bob's does NOT)
        mgr.ensure_goal("Order Pav Bhaji", session_id="sess-a", owner_id="alice")

        evt = ws_alice.receive_json()
        assert evt["type"] == "browser_state"
        assert evt["session_id"] == "sess-a"
        assert evt["browser_state"]["original_goal"] == "Order Pav Bhaji"

        # Dynamically switch alice's WS binding to sess-b via session_bind frame
        ws_alice.send_json({"type": "session_bind", "session_id": "sess-b"})
        mgr.close_session(session_id="sess-a", owner_id="alice")
        mgr.close_session(session_id="sess-b", owner_id="alice")

        closed_evt = ws_alice.receive_json()
        assert closed_evt["type"] == "browser_state"
        assert closed_evt["closed"] is True
        assert closed_evt["session_id"] == "sess-b"
        assert closed_evt["browser_state"] is None


def test_interactive_browser_routes_auth_isolation_and_blackout(_reset_phase_c: BrowserSessionManager) -> None:
    mgr = _reset_phase_c
    tm = get_token_manager()
    tok_alice, _ = tm.issue_token(subject="alice", scope="desktop", owner="alice")
    tok_bob, _ = tm.issue_token(subject="bob", scope="mobile", owner="bob")

    mgr.ensure_goal("Order Pav Bhaji", session_id="sess-a", owner_id="alice")
    entry = mgr.get_entry(session_id="sess-a", owner_id="alice")
    assert entry is not None
    # Seed initial page with preserved search results + tabs
    init_res = BrowserActionResult(
        success=True,
        verified=True,
        url="https://swiggy.example/search?q=pav+bhaji",
        title="Swiggy Search",
        observation=PageObservation(
            url="https://swiggy.example/search?q=pav+bhaji",
            title="Swiggy Search",
            screenshot_b64="/9j/4AAQINIT",
            search_results=[
                SearchResultItem(index=1, title="Bombay Corner", element_ref="e1", price="₹180"),
                SearchResultItem(index=2, title="Shiv Sagar", element_ref="e2", price="₹210"),
            ],
        ),
        tabs=entry.driver.list_tabs()[0],
        active_tab_id="tab_1",
    )
    mgr.sync_from_action(init_res, session_id="sess-a", owner_id="alice")

    alice_client = TestClient(app, headers={"Authorization": f"Bearer {tok_alice}"})
    bob_client = TestClient(app, headers={"Authorization": f"Bearer {tok_bob}"})

    # Bob cannot interact with Alice's browser session
    assert bob_client.post("/api/v1/browser/tabs/switch", json={"tab_id": "tab_2", "session_id": "sess-a"}).status_code == 404
    assert bob_client.post("/api/v1/browser/navigate", json={"action": "refresh", "session_id": "sess-a"}).status_code == 404
    assert bob_client.post("/api/v1/browser/select-result", json={"reference": "1", "session_id": "sess-a"}).status_code == 404

    # Alice selects preserved search result #1 directly while search results are active
    sel_resp = alice_client.post("/api/v1/browser/select-result", json={"reference": "1", "session_id": "sess-a"})
    assert sel_resp.status_code == 200
    assert sel_resp.json()["success"] is True
    assert sel_resp.json()["browser_state"]["current_title"] == "Bombay Corner — Menu"
    assert sel_resp.json()["browser_state"]["last_screenshot_b64"] == "/9j/4AAQSELECTED"

    # Alice goes back
    back_resp = alice_client.post("/api/v1/browser/navigate", json={"action": "back", "session_id": "sess-a"})
    assert back_resp.status_code == 200
    assert back_resp.json()["browser_state"]["last_screenshot_b64"] == "/9j/4AAQBACK"

    # Alice switches tab -> updated active tab & JPEG screenshot
    sw_resp = alice_client.post("/api/v1/browser/tabs/switch", json={"tab_id": "tab_2", "session_id": "sess-a"})
    assert sw_resp.status_code == 200
    assert sw_resp.json()["browser_state"]["active_tab_id"] == "tab_2"
    assert sw_resp.json()["browser_state"]["last_screenshot_b64"] == "/9j/4AAQTABSWITCH"

    # Alice closes tab_2 -> reverts active tab to tab_1
    cl_resp = alice_client.post("/api/v1/browser/tabs/close", json={"tab_id": "tab_2", "session_id": "sess-a"})
    assert cl_resp.status_code == 200
    assert cl_resp.json()["browser_state"]["active_tab_id"] == "tab_1"
    assert len(cl_resp.json()["browser_state"]["tabs"]) == 1

    # Alice refreshes preview
    ref_resp = alice_client.post("/api/v1/browser/navigate", json={"action": "refresh", "session_id": "sess-a"})
    assert ref_resp.status_code == 200
    assert ref_resp.json()["browser_state"]["last_screenshot_b64"] == "/9j/4AAQREFRESH"

    # BLACKOUT blocks all interactive inspection/navigation endpoints (but /close remains permitted)
    get_security_manager().set_privacy_mode(PrivacyMode.BLACKOUT)
    assert alice_client.get("/api/v1/browser/state", params={"session_id": "sess-a"}).status_code == 403
    assert alice_client.post("/api/v1/browser/navigate", json={"action": "refresh", "session_id": "sess-a"}).status_code == 403
    assert alice_client.post("/api/v1/browser/tabs/switch", json={"tab_id": "tab_1", "session_id": "sess-a"}).status_code == 403
    assert alice_client.post("/api/v1/browser/select-result", json={"reference": "1", "session_id": "sess-a"}).status_code == 403
    assert alice_client.post("/api/v1/browser/close", params={"session_id": "sess-a"}).status_code == 200


def test_playwright_driver_captures_screenshots_on_scroll_and_close_tab(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_pw = MagicMock()
    mock_ctx = MagicMock()
    page1 = MagicMock()
    page2 = MagicMock()
    for p, url, title in [
        (page1, "https://example.com/1", "Page 1"),
        (page2, "https://example.com/2", "Page 2"),
    ]:
        p.is_closed.return_value = False
        p.url = url
        p.title.return_value = title
        p.screenshot.return_value = b"\xff\xd8\xffFAKEJPEG"
        p.evaluate.side_effect = [
            {"url": url, "title": title, "visibleText": "Initial", "elements": [], "searchResults": [], "cartSummary": {}, "modals": []},
            {"moved": True, "before": 0, "after": 400, "target": "window"},
            {"url": url, "title": title, "visibleText": "After scroll", "elements": [], "searchResults": [], "cartSummary": {}, "modals": []},
        ]
    mock_ctx.pages = [page1, page2]
    mock_pw.chromium.launch_persistent_context.return_value = mock_ctx

    import playwright.sync_api as pw_sync
    monkeypatch.setattr(pw_sync, "sync_playwright", lambda: MagicMock(start=lambda: mock_pw))

    driver = PlaywrightEdgeDriver(owner_id="local")
    try:
        res_scroll = driver.scroll("down", 400)
        assert res_scroll.success is True
        assert res_scroll.observation is not None
        assert res_scroll.observation.screenshot_b64 is not None

        tabs, active_id = driver.list_tabs()
        assert len(tabs) == 2
        other_tid = [t.tab_id for t in tabs if t.tab_id != active_id][0]
        # Reset remaining page evaluate for close_tab inspection
        page_remaining = page2 if active_id == tabs[0].tab_id else page1
        # Active page after closing current active_id becomes other_tid
        other_page = page2 if other_tid == tabs[1].tab_id else page1
        other_page.evaluate.side_effect = None
        other_page.evaluate.return_value = {
            "url": other_page.url,
            "title": other_page.title.return_value,
            "visibleText": "Remaining tab",
            "elements": [],
            "searchResults": [],
            "cartSummary": {},
            "modals": [],
        }
        res_close = driver.close_tab(active_id)
        assert res_close.success is True
        assert res_close.observation is not None
        assert res_close.observation.screenshot_b64 is not None
    finally:
        driver.close()
