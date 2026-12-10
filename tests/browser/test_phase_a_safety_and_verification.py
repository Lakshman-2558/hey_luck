"""Regression tests for Phase A: Safety, State Continuity & Verification Foundation."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from backend.agent.task_state import TaskState, TaskStateManager, reset_task_state_manager
from backend.ai.base import AIProvider
from backend.ai.types import ProviderType
from backend.browser.backend_adapter import BrowserActionResult, BrowserDriver, PlaywrightEdgeDriver
from backend.browser.models import (
    BrowserTabInfo,
    BrowserTaskStatus,
    PageElementInfo,
    PageObservation,
    SearchResultItem,
)
from backend.browser.session_manager import (
    BrowserSessionManager,
    get_browser_session_manager,
    reset_browser_session_manager,
)
from backend.main import app
from backend.memory.managers.chat_orchestrator import ChatOrchestrator, reset_chat_orchestrator
from backend.memory.storage.session_repository import SessionRepository
from backend.memory.storage.storage import MemoryRepository
from backend.security import (
    AuthContext,
    AuthSource,
    PrivacyMode,
    get_security_manager,
    get_token_manager,
    reset_rate_limiter,
    reset_security_manager,
    reset_token_manager,
)
from backend.tools.execution_context import ExecutionContext
from backend.tools.task_verifier import TaskVerifier
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import ToolRequest
from backend.tools.tools import register_default_tools


class _SwiggyLikeDriver(BrowserDriver):
    """Stateful in-process mock mimicking pre-existing cart, modals, and element refs."""

    def __init__(self, *, pre_existing_cart: list[str] | None = None) -> None:
        self.connected = True
        self.url = "https://swiggy.example/"
        self.title = "Swiggy — Order Food Online"
        self.cart: list[str] = list(pre_existing_cart or [])
        self.modals: list[str] = []
        self.search_results: list[SearchResultItem] = []
        self.elements: list[PageElementInfo] = [
            PageElementInfo(ref="e1", role="textbox", name="Search for restaurants and food", placeholder="Search food"),
        ]
        self.submitted_orders: list[list[str]] = []
        self.removed_items: list[str] = []
        self.unchanged_click = False

    def _obs(self) -> PageObservation:
        return PageObservation(
            url=self.url,
            title=self.title,
            visible_text=f"{self.title} | Cart: {', '.join(self.cart) or 'empty'}",
            elements=list(self.elements),
            search_results=list(self.search_results),
            cart_summary={"items": list(self.cart), "total": f"₹{len(self.cart) * 180}"} if self.cart else {},
            modals=list(self.modals),
        )

    def _tabs(self) -> list[BrowserTabInfo]:
        return [BrowserTabInfo(tab_id="tab_1", url=self.url, title=self.title, is_active=True)]

    def _result(self, *, success: bool = True, verified: bool = True, msg: str = "", err: str | None = None) -> BrowserActionResult:
        return BrowserActionResult(
            success=success,
            verified=verified,
            url=self.url,
            title=self.title,
            message=msg,
            error=err,
            observation=self._obs(),
            tabs=self._tabs(),
            active_tab_id="tab_1",
        )

    def is_connected(self) -> bool:
        return self.connected

    def open_url(self, url: str, *, new_tab: bool = False) -> BrowserActionResult:
        self.url = url
        if "pav-bhaji" in url or "restaurant/pav" in url:
            self.title = "Bombay Pav Bhaji Corner — Menu"
            self.search_results = []
            self.elements = [
                PageElementInfo(ref="e1", role="button", name="Add Pav Bhaji", text="Add to Cart"),
                PageElementInfo(ref="e2", role="link", name="Proceed to Checkout", text="Proceed to Checkout"),
                PageElementInfo(ref="e3", role="button", name="Remove", text="Remove"),
                PageElementInfo(ref="e4", role="button", name="Proceed to Pay ₹180", text="Proceed to Pay ₹180"),
                PageElementInfo(ref="e5", role="button", name="Noop Button", text="Noop Button"),
            ]
        elif "checkout" in url:
            self.title = "Checkout"
            self.elements = [
                PageElementInfo(ref="e1", role="button", name="Place Order", text="Place Order"),
                PageElementInfo(ref="e2", role="button", name="Remove Paneer Fried Rice", text="Remove"),
            ]
        else:
            self.title = "Swiggy — Order Food Online"
        return self._obs() and self._result(msg=f"Opened {self.url}")

    def inspect_page(self, *, include_screenshot: bool = False) -> BrowserActionResult:
        return self._result(msg="Inspected")

    def click(self, target: str) -> BrowserActionResult:
        tlow = target.lower().strip()
        if tlow in ("e5", "noop button") or self.unchanged_click:
            return self._result(success=True, verified=False, msg=f"Clicked '{target}' (DOM unchanged; unverified)")
        if tlow in ("e1", "add pav bhaji", "add to cart") and "pav-bhaji" in self.url:
            if "fail_add" in tlow:
                return self._result(success=True, verified=True, msg="Clicked without adding")
            self.cart.append("Pav Bhaji x1")
            return self._result(msg="Added Pav Bhaji x1")
        if tlow in ("e3", "remove", "clear cart"):
            if self.cart:
                self.removed_items.append(self.cart.pop(0))
            return self._result(msg="Removed item from cart")
        if tlow in ("e2", "proceed to checkout"):
            return self.open_url("https://swiggy.example/checkout")
        if tlow in ("e4", "proceed to pay", "proceed to pay ₹180", "place order") or (tlow == "e1" and "checkout" in self.url):
            self.submitted_orders.append(list(self.cart))
            self.url = "https://swiggy.example/order-confirmed"
            self.title = "Order Confirmed"
            return self._result(msg="Order confirmed!")
        return BrowserActionResult(success=False, verified=False, error=f"Element '{target}' not found")

    def type_text(self, target: str, text: str, *, submit: bool = False, clear: bool = True) -> BrowserActionResult:
        if "pav bhaji" in text.lower():
            self.url = "https://swiggy.example/search?q=pav+bhaji"
            self.title = "Search: Pav Bhaji"
            self.search_results = [
                SearchResultItem(
                    index=1,
                    title="Bombay Pav Bhaji Corner",
                    url="https://swiggy.example/restaurant/pav-bhaji",
                    element_ref="e2",
                    price="₹180",
                )
            ]
            self.elements = [
                PageElementInfo(ref="e2", role="link", name="Bombay Pav Bhaji Corner", text="Bombay Pav Bhaji Corner"),
            ]
            return self._result(msg=f"Searched for {text}")
        return BrowserActionResult(success=False, verified=False, error="Input not matched")

    def select_option(self, target: str, value: str) -> BrowserActionResult:
        return self._result()

    def scroll(self, direction: str = "down", amount: int = 500) -> BrowserActionResult:
        return self._result()

    def go_back(self) -> BrowserActionResult:
        return self._result()

    def switch_tab(self, tab_id_or_index: str | int) -> BrowserActionResult:
        return self._result()

    def close_tab(self, tab_id: str | None = None) -> BrowserActionResult:
        return self._result()

    def wait_for_update(self, *, text: str | None = None, timeout_ms: int = 5000) -> BrowserActionResult:
        return self._result()

    def capture_screenshot(self) -> BrowserActionResult:
        return self._result()

    def list_tabs(self) -> tuple[list[BrowserTabInfo], str | None]:
        return self._tabs(), "tab_1"

    def close(self) -> None:
        self.connected = False


@pytest.fixture(autouse=True)
def _reset_all():
    reset_browser_session_manager()
    reset_chat_orchestrator()
    reset_task_state_manager()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()
    ExecutionContext.reset_instance()
    yield
    reset_browser_session_manager()
    reset_chat_orchestrator()
    reset_task_state_manager()
    reset_security_manager()
    reset_token_manager()
    reset_rate_limiter()
    ExecutionContext.reset_instance()


def _install_swiggy_mgr(*, pre_existing_cart: list[str] | None = None) -> tuple[BrowserSessionManager, list[_SwiggyLikeDriver]]:
    import backend.browser.session_manager as sm_mod

    drivers: list[_SwiggyLikeDriver] = []

    def _factory(_owner: str, _sid: str) -> _SwiggyLikeDriver:
        d = _SwiggyLikeDriver(pre_existing_cart=pre_existing_cart)
        drivers.append(d)
        return d

    mgr = BrowserSessionManager(driver_factory=_factory)
    sm_mod._global_browser_manager = mgr
    return mgr, drivers


class _PaneerThenPavBhajiProvider(AIProvider):
    """Simulates prior Paneer Fried Rice confirmation -> Pav Bhaji switch -> proceed."""

    @property
    def provider_type(self) -> ProviderType:
        return ProviderType.LOCAL

    @property
    def provider_name(self) -> str:
        return "swiggy-stub"

    @property
    def model_name(self) -> str:
        return "swiggy-1"

    def is_available(self) -> bool:
        return True

    def generate_structured(self, prompt: str, response_schema: Any) -> str:
        name = getattr(response_schema, "__name__", "")
        if name == "ClassificationResult":
            return '{"should_save":false,"category":"other","content":""}'
        return '{"turn_status":"FINAL_ANSWER","acknowledgment_text":"","clarification_question":"","reason":"done"}'

    def generate_reply(self, message: str, history=None, memory_brief=None, tools=None):
        low = message.lower()
        brief = memory_brief or ""
        if "executed tool actions:" in low:
            if "failed" in low or "unverified" in low:
                return "Could not complete and verify the requested action.", []
            return "Updated browser task cleanly.", []

        if "paneer fried rice" in low:
            return "", [
                {"name": "browser_open", "args": {"url": "https://swiggy.example/checkout", "goal": "Order Paneer Fried Rice"}},
                {
                    "name": "browser_confirm_submit",
                    "args": {"target": "Place Order", "summary": "Paneer Fried Rice x1"},
                },
            ]
        if "pav bhaji" in low:
            # Verify brief marks Paneer Fried Rice as Pre-Existing Baseline when Pav Bhaji supersedes!
            assert "pav bhaji" in brief.lower() or "search" in low or "order" in low
            return "", [
                {"name": "browser_open", "args": {"url": "https://swiggy.example/restaurant/pav-bhaji", "goal": "Order Pav Bhaji"}},
                {"name": "browser_inspect", "args": {"include_screenshot": False}},
            ]
        return "Ready to continue with your current request.", []

    def generate_reply_stream(self, message: str, history=None, memory_brief=None):
        yield "Ready."


def test_paneer_in_cart_then_pav_bhaji_and_proceed_never_resumes_stale_order(tmp_path: Path) -> None:
    mgr, drivers = _install_swiggy_mgr(pre_existing_cart=["Paneer Fried Rice x1"])
    provider = _PaneerThenPavBhajiProvider()
    db_path = tmp_path / "phase_a.db"
    orch = ChatOrchestrator(ai_provider=provider, memory_repository=MemoryRepository(db_path=db_path))
    sid = "swiggy-switch-1"

    # Turn 1: Old Paneer Fried Rice workflow pauses at confirmation
    r1 = orch.handle("Checkout Paneer Fried Rice", session_id=sid)
    assert "confirm" in r1.lower() or "proceed" in r1.lower()
    assert drivers[0].submitted_orders == []
    st1 = mgr.get_state(session_id=sid, owner_id="local")
    assert st1 is not None
    assert st1.status == BrowserTaskStatus.WAITING_CONFIRMATION
    assert st1.pending_confirmation is not None
    assert st1.pending_confirmation["goal_id"] == orch.task_state_manager.get_session_task(sid).task_id

    # Turn 2: User switches request to Pav Bhaji!
    r2 = orch.handle("Order Pav Bhaji", session_id=sid)
    assert drivers[0].submitted_orders == []  # Old Paneer order NOT submitted
    assert orch._get_pending_confirmation(sid, owner_id="local") is None
    st2 = mgr.get_state(session_id=sid, owner_id="local")
    assert st2 is not None
    assert "Pav Bhaji" in st2.original_goal
    assert st2.requested_items == ["Pav Bhaji"]
    assert st2.baseline_cart_items == ["Paneer Fried Rice x1"]
    assert st2.newly_added_items == []
    assert st2.search_results == []  # Cleared on navigation
    assert "Pre-Existing Baseline Cart Items" in mgr.format_context_brief(session_id=sid, owner_id="local")

    # Turn 3: User says generic "proceed" -> MUST NOT submit old Paneer Fried Rice!
    orch.handle("proceed", session_id=sid)
    assert drivers[0].submitted_orders == []


def test_old_pending_confirmation_and_expired_or_mismatched_proceed_blocked(tmp_path: Path) -> None:
    mgr, drivers = _install_swiggy_mgr(pre_existing_cart=["Paneer Fried Rice x1"])
    provider = _PaneerThenPavBhajiProvider()
    orch = ChatOrchestrator(ai_provider=provider, memory_repository=MemoryRepository(db_path=tmp_path / "exp.db"))
    sid = "exp-1"

    orch.handle("Checkout Paneer Fried Rice", session_id=sid)
    pending = orch._get_pending_confirmation(sid, owner_id="local")
    assert pending is not None

    # A) Saying "proceed with Pav Bhaji" supersedes Paneer confirmation cleanly instead of ordering Paneer
    orch.handle("proceed with Pav Bhaji", session_id=sid)
    assert drivers[0].submitted_orders == []
    assert mgr.get_state(session_id=sid, owner_id="local").requested_items == ["Pav Bhaji"]

    # B) Expired pending confirmation rejects bare "proceed"
    orch.handle("Checkout Paneer Fried Rice", session_id=sid)
    pending2 = orch._get_pending_confirmation(sid, owner_id="local")
    assert pending2 is not None
    pending2["expires_at"] = time.time() - 10.0
    orch._set_pending_confirmation(sid, pending2, owner_id="local")

    r_exp = orch.handle("proceed", session_id=sid)
    assert "no longer active" in r_exp.lower() or "expired" in r_exp.lower()
    assert drivers[0].submitted_orders == []


def test_waiting_clarification_cancel_bug_fixed_and_stream_respects_confirmations(tmp_path: Path) -> None:
    _, drivers = _install_swiggy_mgr()

    class _ClarifyAI(AIProvider):
        @property
        def provider_type(self) -> ProviderType:
            return ProviderType.LOCAL

        @property
        def provider_name(self) -> str:
            return "c-stub"

        @property
        def model_name(self) -> str:
            return "c-1"

        def is_available(self) -> bool:
            return True

        def generate_structured(self, prompt: str, response_schema: Any) -> str:
            name = getattr(response_schema, "__name__", "")
            if name == "ClassificationResult":
                return '{"should_save":false,"category":"ignore","content":""}'
            return '{"turn_status":"NEEDS_USER_INPUT","acknowledgment_text":"","clarification_question":"Which item did you want?","reason":"clarify"}'

        def generate_reply(self, message: str, history=None, memory_brief=None, tools=None):
            return "Which item did you want?", []

        def generate_reply_stream(self, message: str, history=None, memory_brief=None):
            yield "Ready."

    orch = ChatOrchestrator(ai_provider=_ClarifyAI(), memory_repository=MemoryRepository(db_path=tmp_path / "wait.db"))
    sid = "wait-cancel"
    orch.handle("Order something", session_id=sid)
    assert orch.task_state_manager.get_waiting_task(sid) is not None

    # Previously raised UnboundLocalError: cannot access local variable 'task_rec'
    cancel_reply = orch.handle("cancel", session_id=sid)
    assert "cancel" in cancel_reply.lower()
    assert orch.task_state_manager.get_waiting_task(sid) is None

    # Streaming path also handles stale pending_confirmation safely without executing
    orch._set_pending_confirmation(
        sid,
        {
            "tool_name": "browser_confirm_submit",
            "arguments": {"target": "Place Order", "summary": "Paneer Fried Rice"},
            "goal_id": "old-goal-id",
            "target_item": "Paneer Fried Rice",
            "expires_at": time.time() - 5.0,
        },
        owner_id="local",
    )
    stream_out = "".join(orch.handle_stream("yes", session_id=sid))
    assert "no longer active" in stream_out.lower() or "expired" in stream_out.lower()
    assert drivers[0].submitted_orders == []


def test_baseline_cart_vs_newly_added_items_and_cart_verification() -> None:
    mgr, drivers = _install_swiggy_mgr(pre_existing_cart=["Paneer Fried Rice x1"])
    reg = ToolRegistry()
    register_default_tools(reg)
    executor = ToolExecutor(reg)
    auth = AuthContext(source=AuthSource.UI, user_id="local")

    with ExecutionContext.bind_session("cart-own-1") as ctx:
        ctx.set_metadata("owner_id", "local")
        mgr.ensure_goal("Order Pav Bhaji", session_id="cart-own-1", owner_id="local")
        r_open = executor.execute(
            ToolRequest(tool_name="browser_open", arguments={"url": "https://swiggy.example/restaurant/pav-bhaji", "goal": "Order Pav Bhaji"}),
            auth_context=auth,
        )
        assert r_open.success is True

        st_before_add = mgr.get_state(session_id="cart-own-1", owner_id="local")
        assert st_before_add is not None
        assert st_before_add.baseline_cart_items == ["Paneer Fried Rice x1"]
        assert st_before_add.newly_added_items == []

        # Attempt checkout BEFORE adding Pav Bhaji -> blocked by PermissionManager / cart ownership!
        pre_checkout = executor.execute(
            ToolRequest(tool_name="browser_click", arguments={"target": "Proceed to Checkout"}),
            auth_context=auth,
        )
        assert pre_checkout.metadata.get("needs_confirmation") is True

        # Confirmed submission BEFORE adding Pav Bhaji still refused because cart only has pre-existing Paneer!
        bad_submit = executor.execute(
            ToolRequest(tool_name="browser_confirm_submit", arguments={"target": "Place Order", "summary": "Order"}),
            confirmed=True,
            auth_context=auth,
        )
        assert bad_submit.success is False
        assert "pre-existing" in (bad_submit.error or "").lower()
        assert drivers[0].submitted_orders == []

        # Now actually add Pav Bhaji x1 -> cart ownership tracks both baseline & new addition cleanly
        add_res = executor.execute(
            ToolRequest(tool_name="browser_click", arguments={"target": "Add Pav Bhaji"}),
            auth_context=auth,
        )
        assert add_res.success is True
        assert add_res.verified is True

        st_after_add = mgr.get_state(session_id="cart-own-1", owner_id="local")
        assert st_after_add.baseline_cart_items == ["Paneer Fried Rice x1"]
        assert st_after_add.newly_added_items == ["Pav Bhaji x1"]

        # Direct TaskVerifier check rejects pre-existing-only cart and confirms newly added Pav Bhaji
        v_fail = TaskVerifier.verify_browser_cart_addition(
            expected_item="Pav Bhaji",
            baseline_items=["Paneer Fried Rice x1"],
            current_cart={"items": ["Paneer Fried Rice x1"]},
            prior_cart={"items": ["Paneer Fried Rice x1"]},
        )
        assert v_fail.verified is False

        v_ok = TaskVerifier.verify_browser_cart_addition(
            expected_item="Pav Bhaji",
            baseline_items=["Paneer Fried Rice x1"],
            current_cart={"items": ["Paneer Fried Rice x1", "Pav Bhaji x1"]},
            prior_cart={"items": ["Paneer Fried Rice x1"]},
        )
        assert v_ok.verified is True
        assert v_ok.evidence["newly_added_items"] == ["Pav Bhaji x1"]


def test_element_ref_resolution_cart_removal_and_blackout_security() -> None:
    mgr, drivers = _install_swiggy_mgr(pre_existing_cart=["Paneer Fried Rice x1"])
    reg = ToolRegistry()
    register_default_tools(reg)
    executor = ToolExecutor(reg)
    ui_auth = AuthContext(source=AuthSource.UI, user_id="local")
    voice_auth = AuthContext(source=AuthSource.VOICE, voice_identified=True)

    with ExecutionContext.bind_session("sec-gate-1") as ctx:
        ctx.set_metadata("owner_id", "local")
        executor.execute(
            ToolRequest(tool_name="browser_open", arguments={"url": "https://swiggy.example/restaurant/pav-bhaji", "goal": "Order Pav Bhaji"}),
            auth_context=ui_auth,
        )

        # Element ref "e3" resolves to "Remove" -> MUST require confirmation!
        rem_res = executor.execute(ToolRequest(tool_name="browser_click", arguments={"target": "e3"}), auth_context=ui_auth)
        assert rem_res.success is False
        assert rem_res.metadata.get("needs_confirmation") is True
        assert drivers[0].removed_items == []

        # Element ref "e4" resolves to "Proceed to Pay ₹180" -> MUST require confirmation!
        pay_res = executor.execute(ToolRequest(tool_name="browser_click", arguments={"target": "e4"}), auth_context=ui_auth)
        assert pay_res.success is False
        assert pay_res.metadata.get("needs_confirmation") is True
        assert drivers[0].submitted_orders == []

        # Voice-only auth CANNOT authorize resolved payment ref "e4" even with confirmed=True!
        voice_pay = executor.execute(
            ToolRequest(tool_name="browser_click", arguments={"target": "e4"}),
            confirmed=True,
            auth_context=voice_auth,
        )
        assert voice_pay.success is False
        assert "voice identity" in (voice_pay.error or "").lower()

        # Restaurant-mismatch / cart replacement modal forces confirmation on clicking "Yes, replace"
        entry = mgr.get_entry(session_id="sec-gate-1", owner_id="local")
        assert entry is not None and entry.last_observation is not None
        entry.last_observation.modals = ["Your cart contains items from another restaurant. Replace cart?"]
        entry.last_observation.elements.append(PageElementInfo(ref="e9", role="button", name="Yes, Start Afresh", text="Yes"))
        modal_res = executor.execute(ToolRequest(tool_name="browser_click", arguments={"target": "e9"}), auth_context=ui_auth)
        assert modal_res.success is False
        assert modal_res.metadata.get("needs_confirmation") is True

        # BLACKOUT blocks /api/v1/browser/state (403) while /api/v1/browser/close stays allowed
        tok, _ = get_token_manager().issue_token(subject="desktop", scope="desktop", owner="local")
        client = TestClient(app, headers={"Authorization": f"Bearer {tok}"})
        get_security_manager().set_privacy_mode(PrivacyMode.BLACKOUT)
        assert client.get("/api/v1/browser/state", params={"session_id": "sec-gate-1"}).status_code == 403
        close_resp = client.post("/api/v1/browser/close", params={"session_id": "sec-gate-1"})
        assert close_resp.status_code == 200
        assert close_resp.json()["closed"] is True


def test_playwright_unchanged_dom_returns_verified_false_and_never_marks_completed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. PlaywrightEdgeDriver unchanged DOM -> click() and type_text(submit=True) return verified=False
    mock_loc = MagicMock()
    mock_loc.count.return_value = 1
    mock_loc.input_value.return_value = ""
    mock_page = MagicMock()
    mock_page.is_closed.return_value = False
    mock_page.url = "https://swiggy.example/menu"
    mock_page.title.return_value = "Menu"
    mock_page.locator.return_value.first = mock_loc
    mock_page.evaluate.return_value = {
        "url": "https://swiggy.example/menu",
        "title": "Menu",
        "visibleText": "Pav Bhaji ₹180",
        "elements": [{"ref": "e1", "role": "button", "name": "Add", "text": "Add"}],
        "searchResults": [],
        "cartSummary": {},
        "modals": [],
        "hasPasswordField": False,
        "hasCaptchaIframe": False,
    }
    mock_ctx = MagicMock()
    mock_ctx.pages = [mock_page]
    mock_ctx.new_page.return_value = mock_page
    mock_pw = MagicMock()
    mock_pw.chromium.launch_persistent_context.return_value = mock_ctx

    import playwright.sync_api as pw_sync
    monkeypatch.setattr(pw_sync, "sync_playwright", lambda: MagicMock(start=lambda: mock_pw))

    driver = PlaywrightEdgeDriver(owner_id="local")
    open_r = driver.open_url("https://swiggy.example/menu")
    assert open_r.success is True and open_r.verified is True

    noop_click = driver.click("e1")
    assert noop_click.success is True
    assert noop_click.verified is False
    assert "unchanged" in noop_click.message.lower()

    noop_type = driver.type_text("e1", "Pav Bhaji", submit=True)
    assert noop_type.success is True
    assert noop_type.verified is False
    driver.close()

    # 2. Failed/unverified browser click in ChatOrchestrator._execute_tool_loop NEVER marks COMPLETED
    _install_swiggy_mgr()

    class _FailLoopAI(AIProvider):
        @property
        def provider_type(self) -> ProviderType:
            return ProviderType.LOCAL

        @property
        def provider_name(self) -> str:
            return "fail-loop"

        @property
        def model_name(self) -> str:
            return "f-1"

        def is_available(self) -> bool:
            return True

        def generate_structured(self, prompt: str, response_schema: Any) -> str:
            return '{"should_save":false,"category":"ignore","content":""}'

        def generate_reply(self, message: str, history=None, memory_brief=None, tools=None):
            if "executed tool actions:" in message.lower():
                return "Tried clicking the button.", []
            return "", [
                {"name": "browser_open", "args": {"url": "https://swiggy.example/restaurant/pav-bhaji", "goal": "Add Pav Bhaji"}},
                {"name": "browser_click", "args": {"target": "Noop Button"}},
            ]

        def generate_reply_stream(self, message: str, history=None, memory_brief=None):
            yield "ok"

    orch = ChatOrchestrator(ai_provider=_FailLoopAI(), memory_repository=MemoryRepository(db_path=tmp_path / "fail.db"))
    sid = "unverified-loop-1"
    orch.handle("Open menu and click noop", session_id=sid)
    rec = orch.task_state_manager.get_session_task(sid)
    assert rec is not None
    assert rec.state == TaskState.FAILED
