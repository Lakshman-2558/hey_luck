"""Phase F3 test suite: Universal Browser Interaction Reliability, Verification, Recovery & Extension Security."""

from __future__ import annotations

from pathlib import Path
import threading
import time
from typing import Any
from unittest.mock import MagicMock

import pytest

from backend.agent.agent_executor import AgentExecutor
from backend.agent.goal_model import Goal
from backend.agent.plan_model import Plan, PlanStep
from backend.agent.planner import Planner
from backend.agent.replanner import Replanner
from backend.browser import backend_adapter as ba
from backend.browser import session_manager as sm_mod
from backend.browser.backend_adapter import (
    BrowserActionResult,
    BrowserDriver,
    PlaywrightEdgeDriver,
)
from backend.browser.extension_bridge import (
    EdgeExtensionBridge,
    ExtensionEdgeDriver,
    get_edge_extension_bridge,
    reset_edge_extension_bridge,
)
from backend.browser.models import (
    BrowserConnectionMode,
    BrowserTabInfo,
    PageElementInfo,
    PageObservation,
)
from backend.browser.session_manager import (
    BrowserSessionManager,
    reset_browser_session_manager,
)
from backend.browser.targeting import (
    build_action_lifecycle,
    classify_browser_failure,
    compute_element_fingerprint,
    resolve_target_candidates,
    validate_element_reference,
)
from backend.memory.storage.session_repository import SessionRepository
from backend.security import AuthContext, AuthSource
from backend.tools.execution_context import ExecutionContext
from backend.tools.task_verifier import TaskVerifier
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tools import register_default_tools
from backend.tools.tools.persistent_browser_tools import (
    browser_click_handler,
    browser_open_handler,
    browser_scroll_handler,
    browser_select_option_handler,
    browser_type_handler,
)


def _el(
    ref: str,
    *,
    role: str = "button",
    name: str = "",
    text: str = "",
    placeholder: str = "",
    container_text: str = "",
    disabled: bool = False,
    tag: str = "button",
    element_id: str = "",
    test_id: str = "",
) -> PageElementInfo:
    fp = compute_element_fingerprint(
        role=role,
        tag=tag,
        name=name,
        text=text,
        placeholder=placeholder,
        element_id=element_id,
        test_id=test_id,
        container_text=container_text,
    )
    return PageElementInfo(
        ref=ref,
        role=role,
        name=name,
        text=text or name,
        placeholder=placeholder,
        container_text=container_text,
        disabled=disabled,
        tag=tag,
        element_id=element_id,
        test_id=test_id,
        fingerprint=fp,
    )


def _reset_f3(tmp_path: Path) -> tuple[BrowserSessionManager, EdgeExtensionBridge]:
    reset_browser_session_manager()
    reset_edge_extension_bridge()
    repo = SessionRepository(db_path=tmp_path / "phase_f3.db")
    mgr = BrowserSessionManager(session_repository=repo, persist=True)
    sm_mod._global_browser_manager = mgr
    return mgr, get_edge_extension_bridge()


# ---------------------------------------------------------------------------
# A. Element Targeting, Disambiguation, Disabled & Stale Reference Tests
# ---------------------------------------------------------------------------


def test_element_targeting_rejects_ambiguous_buttons_and_prefers_scoped_container():
    elements = [
        _el("e1", role="button", name="ADD", container_text="Margherita Pizza Rs 299"),
        _el("e2", role="button", name="ADD", container_text="Paneer Tikka Pizza Rs 349"),
        _el("e3", role="button", name="Disabled Promo", container_text="Special Offer", disabled=True),
    ]
    # Multiple identical "ADD" buttons across cards -> MUST fail as ambiguous_target (never silently pick e1!)
    best, cat, msg = resolve_target_candidates(elements, "ADD")
    assert best is None
    assert cat == "ambiguous_target"
    assert "container" in msg.lower()

    # With container scope -> selects the exact card button
    scoped, s_cat, _ = resolve_target_candidates(elements, "ADD", container="Paneer Tikka")
    assert s_cat == ""
    assert scoped is not None and scoped.ref == "e2"

    # Disabled control -> classified cleanly as element_disabled
    dis_el, d_cat, _ = resolve_target_candidates(elements, "Disabled Promo")
    assert dis_el is not None
    assert d_cat == "element_disabled"


def test_input_targeting_never_falls_back_to_unrelated_first_input():
    elements = [
        _el("e1", role="textbox", name="Coupon Code", placeholder="Enter coupon", tag="input"),
        _el("e2", role="button", name="Delivery Info", text="Delivery address section", tag="button"),
    ]
    el, cat, msg = resolve_target_candidates(elements, "Delivery Instructions", input_only=True)
    assert el is None
    assert cat == "input_resolution_failure"
    assert "Delivery Instructions" in msg


def test_stale_element_reference_detected_before_acting():
    prior_obs = PageObservation(
        url="https://shop.example/menu",
        elements=[
            _el("e1", role="button", name="ADD", container_text="Masala Dosa Rs 120"),
            _el("e2", role="button", name="ADD", container_text="Idli Sambar Rs 80"),
        ],
    )
    # DOM re-renders dynamically: e1 now belongs to "Remove Garlic Bread" or disappears
    live_obs_shifted = PageObservation(
        url="https://shop.example/menu",
        elements=[
            _el("e1", role="button", name="Remove", container_text="Garlic Bread Rs 150"),
            _el("e2", role="button", name="ADD", container_text="Masala Dosa Rs 120"),
        ],
    )
    ok, matched, cat, err = validate_element_reference("e1", prior_obs, live_obs_shifted)
    assert ok is False
    assert matched is None
    assert cat == "stale_element_ref"
    assert "stale" in err.lower()

    # Ref that still points to the same semantic identity & container succeeds even if position didn't shift
    ok2, matched2, cat2, _ = validate_element_reference("e2", prior_obs, prior_obs)
    assert ok2 is True
    assert matched2 is not None and matched2.ref == "e2"
    assert cat2 == ""


def test_extension_driver_blocks_stale_ref_and_ambiguous_target_and_classifies_failures(tmp_path: Path):
    mgr, bridge = _reset_f3(tmp_path)
    sent_commands: list[dict[str, Any]] = []
    live_page: dict[str, Any] = {
        "url": "https://portal.example/items",
        "title": "Catalog",
        "visible_text": "Laptop A Add to cart | Laptop B Add to cart",
        "elements": [
            {"ref": "e1", "role": "button", "name": "Add to cart", "text": "Add to cart", "containerText": "Laptop A $999", "tag": "button"},
            {"ref": "e2", "role": "button", "name": "Add to cart", "text": "Add to cart", "containerText": "Laptop B $1299", "tag": "button"},
        ],
    }

    def _ws_sender(payload: dict[str, Any]) -> None:
        if payload.get("type") != "browser_command":
            return
        sent_commands.append(payload)
        req_id = payload["request_id"]
        cmd = payload["command"]

        def _reply():
            if cmd == "click" and "intercept" in str(payload.get("params", {}).get("target", "")):
                bridge.submit_command_result(
                    owner_id="local",
                    request_id=req_id,
                    ok=False,
                    data={"failure_category": "click_intercepted"},
                    error="Click intercepted by floating promo banner",
                )
                return
            bridge.submit_command_result(
                owner_id="local",
                request_id=req_id,
                ok=True,
                data={"tab_id": "55", **live_page},
            )

        threading.Thread(target=_reply, daemon=True).start()

    bridge.register_extension(
        owner_id="local",
        extension_id="ext_f3",
        tabs=[{"tab_id": "55", "url": live_page["url"], "title": "Catalog", "is_active": True}],
        ws_sender=_ws_sender,
    )
    _, ok, _ = mgr.connect_browser(mode="user_edge_extension", authorized=True, tab_id="55", session_id="s_f3", owner_id="local")
    assert ok is True
    entry = mgr.get_entry(session_id="s_f3", owner_id="local")
    assert entry is not None

    with ExecutionContext.bind_session("s_f3"):
        ExecutionContext.for_session("s_f3").set_metadata("owner_id", "local")
        # 1. Ambiguous target "Add to cart" without container -> rejected BEFORE dispatching click!
        r_amb = browser_click_handler("Add to cart")
        assert r_amb.success is False
        assert r_amb.metadata["failure_category"] == "ambiguous_target"
        assert not any(c["command"] == "click" for c in sent_commands)

        # 2. Mutate DOM silently so e1 is now "Delete Account" -> stale ref check blocks click!
        live_page["elements"] = [
            {"ref": "e1", "role": "button", "name": "Delete Account", "text": "Delete Account", "containerText": "Danger Zone", "tag": "button"},
        ]
        r_stale = browser_click_handler("e1")
        assert r_stale.success is False
        assert r_stale.metadata["failure_category"] == "stale_element_ref"
        assert not any(c["command"] == "click" for c in sent_commands)


# ---------------------------------------------------------------------------
# B. Action-Specific Verification & Lifecycle Separation Tests
# ---------------------------------------------------------------------------


def test_action_specific_verifiers_separate_execution_from_goal_success():
    # 1. Search verification requires query + results/search URL, not random text changes
    s_bad = TaskVerifier.verify_browser_search(
        query="wireless mouse",
        current_url="https://shop.example/home",
        visible_text="Featured deals banner updated",
        results=[],
    )
    assert s_bad.verified is False
    s_ok = TaskVerifier.verify_browser_search(
        query="wireless mouse",
        current_url="https://shop.example/search?q=wireless+mouse",
        visible_text="Showing results for wireless mouse",
        results=[{"index": 1, "title": "Logitech Mouse"}],
    )
    assert s_ok.verified is True

    # 2. Cart removal verification catches failure when item remains
    rem_bad = TaskVerifier.verify_browser_cart_removal(
        removed_item="Garlic Bread",
        prior_cart={"items": ["Paneer Rice x1", "Garlic Bread x1"]},
        current_cart={"items": ["Paneer Rice x1", "Garlic Bread x1"]},
    )
    assert rem_bad.verified is False
    rem_ok = TaskVerifier.verify_browser_cart_removal(
        removed_item="Garlic Bread",
        prior_cart={"items": ["Paneer Rice x1", "Garlic Bread x1"]},
        current_cart={"items": ["Paneer Rice x1"]},
    )
    assert rem_ok.verified is True

    # 3. Dropdown option verification requires actual form/trigger state match
    sel_bad = TaskVerifier.verify_browser_option_selected(
        expected_value="Express Shipping",
        selected_value="Standard Shipping",
        visible_text="Choose delivery option: Standard Shipping / Express Shipping",
        dom_changed=False,
    )
    assert sel_bad.verified is False
    sel_ok = TaskVerifier.verify_browser_option_selected(
        expected_value="Express Shipping",
        selected_value="Express Shipping",
        form_fields={"Shipping Method": "Express Shipping"},
        dom_changed=True,
    )
    assert sel_ok.verified is True

    # 4. Form submission without confirmation or URL/modal shift stays unverified
    sub_bad = TaskVerifier.verify_browser_form_submission(
        before_url="https://portal.example/apply",
        after_url="https://portal.example/apply",
        before_text="Name: Email: Submit",
        after_text="Name: Email: Submit",
    )
    assert sub_bad.verified is False
    sub_ok = TaskVerifier.verify_browser_form_submission(
        before_url="https://portal.example/apply",
        after_url="https://portal.example/apply/receipt",
        before_text="Submit",
        after_text="Application confirmed. Thank you.",
    )
    assert sub_ok.verified is True

    # 5. Scroll verification checks actual movement or content shift
    scr_bad = TaskVerifier.verify_browser_scroll(
        direction="down",
        moved=False,
        before_pos=0,
        after_pos=0,
        scroll_target="wrong_scroll_container",
    )
    assert scr_bad.verified is False
    scr_ok = TaskVerifier.verify_browser_scroll(
        direction="down",
        moved=True,
        before_pos=0,
        after_pos=420,
        scroll_target="modal-inner",
    )
    assert scr_ok.verified is True


def test_command_success_without_expected_dom_change_separates_lifecycle(tmp_path: Path):
    mgr, _ = _reset_f3(tmp_path)

    class _NoOpClickDriver(BrowserDriver):
        def is_connected(self) -> bool:
            return True

        def open_url(self, url: str, *, new_tab: bool = False) -> BrowserActionResult:
            return BrowserActionResult(success=True, verified=True, url=url)

        def inspect_page(self, *, include_screenshot: bool = False) -> BrowserActionResult:
            return BrowserActionResult(success=True, verified=True, url="https://site.example")

        def click(self, target: str, *, container: str = "") -> BrowserActionResult:
            # Simulates clicking a dead button: executed=True, verified=False!
            return BrowserActionResult(
                success=True,
                verified=False,
                url="https://site.example",
                message="Clicked 'Submit' (DOM unchanged; unverified)",
                failure_category="no_expected_result",
                action_lifecycle=build_action_lifecycle(
                    attempted=True,
                    executed=True,
                    expected_change_observed=False,
                    goal_achieved=False,
                ),
            )

        def type_text(self, target: str, text: str, *, submit: bool = False, clear: bool = True, container: str = "") -> BrowserActionResult:
            return BrowserActionResult(success=True, verified=True)

        def select_option(self, target: str, value: str, *, container: str = "") -> BrowserActionResult:
            return BrowserActionResult(success=True, verified=True)

        def scroll(self, direction: str = "down", amount: int = 500, *, target: str = "") -> BrowserActionResult:
            return BrowserActionResult(success=True, verified=False, failure_category="wrong_scroll_container")

        def go_back(self) -> BrowserActionResult:
            return BrowserActionResult(success=True, verified=True)

        def switch_tab(self, tab_id_or_index: str | int) -> BrowserActionResult:
            return BrowserActionResult(success=True, verified=True)

        def close_tab(self, tab_id: str | None = None) -> BrowserActionResult:
            return BrowserActionResult(success=True, verified=True)

        def wait_for_update(self, *, text: str | None = None, timeout_ms: int = 5000) -> BrowserActionResult:
            return BrowserActionResult(success=True, verified=True)

        def capture_screenshot(self) -> BrowserActionResult:
            return BrowserActionResult(success=True, verified=True)

        def list_tabs(self) -> tuple[list[BrowserTabInfo], str | None]:
            return [BrowserTabInfo(tab_id="t1", url="https://site.example", is_active=True)], "t1"

        def close(self) -> None:
            pass

    test_mgr = BrowserSessionManager(driver_factory=lambda o, s: _NoOpClickDriver())
    sm_mod._global_browser_manager = test_mgr
    with ExecutionContext.bind_session("s_life"):
        ExecutionContext.for_session("s_life").set_metadata("owner_id", "local")
        res = browser_click_handler("Submit")
        assert res.success is True
        assert res.verified is False
        assert res.metadata["failure_category"] == "no_expected_result"
        assert res.metadata["action_lifecycle"]["executed"] is True
        assert res.metadata["action_lifecycle"]["expected_change_observed"] is False
        assert res.metadata["action_lifecycle"]["goal_achieved"] is False


# ---------------------------------------------------------------------------
# C. Failure Classification, Recovery & Replanner Strategy Switching Tests
# ---------------------------------------------------------------------------


def test_agent_executor_skips_blind_retry_on_click_interception_and_replans(tmp_path: Path):
    mgr, _ = _reset_f3(tmp_path)

    class _InterceptThenRecoverDriver(BrowserDriver):
        def __init__(self) -> None:
            self.calls: list[tuple[str, str]] = []

        def is_connected(self) -> bool:
            return True

        def open_url(self, url: str, *, new_tab: bool = False) -> BrowserActionResult:
            return BrowserActionResult(success=True, verified=True, url=url)

        def inspect_page(self, *, include_screenshot: bool = False) -> BrowserActionResult:
            return BrowserActionResult(success=True, verified=True, url="https://portal.example")

        def click(self, target: str, *, container: str = "") -> BrowserActionResult:
            self.calls.append((target, container))
            if target == "Continue" and container != "Checkout Dialog":
                return BrowserActionResult(
                    success=False,
                    verified=False,
                    error="Click intercepted by cookie banner",
                    failure_category="click_intercepted",
                )
            return BrowserActionResult(
                success=True,
                verified=True,
                url="https://portal.example/next",
                observation=PageObservation(url="https://portal.example/next", visible_text="Confirmed"),
            )

        def type_text(self, target: str, text: str, *, submit: bool = False, clear: bool = True, container: str = "") -> BrowserActionResult:
            return BrowserActionResult(success=True, verified=True)

        def select_option(self, target: str, value: str, *, container: str = "") -> BrowserActionResult:
            return BrowserActionResult(success=True, verified=True)

        def scroll(self, direction: str = "down", amount: int = 500, *, target: str = "") -> BrowserActionResult:
            return BrowserActionResult(success=True, verified=True)

        def go_back(self) -> BrowserActionResult:
            return BrowserActionResult(success=True, verified=True)

        def switch_tab(self, tab_id_or_index: str | int) -> BrowserActionResult:
            return BrowserActionResult(success=True, verified=True)

        def close_tab(self, tab_id: str | None = None) -> BrowserActionResult:
            return BrowserActionResult(success=True, verified=True)

        def wait_for_update(self, *, text: str | None = None, timeout_ms: int = 5000) -> BrowserActionResult:
            return BrowserActionResult(success=True, verified=True)

        def capture_screenshot(self) -> BrowserActionResult:
            return BrowserActionResult(success=True, verified=True)

        def list_tabs(self) -> tuple[list[BrowserTabInfo], str | None]:
            return [BrowserTabInfo(tab_id="t1", url="https://portal.example", is_active=True)], "t1"

        def close(self) -> None:
            pass

    drv = _InterceptThenRecoverDriver()
    test_mgr = BrowserSessionManager(driver_factory=lambda o, s: drv)
    sm_mod._global_browser_manager = test_mgr

    class _MockProvider:
        is_available = True

        def __init__(self):
            self.prompts: list[str] = []

        def generate_structured(self, prompt, schema, system_instruction=None, **kwargs):
            import json as _json

            self.prompts.append(str(prompt))
            if "click_intercepted" in str(prompt):
                return _json.dumps(
                    {
                        "reasoning": "Dismiss overlay and click inside dialog",
                        "steps": [
                            {
                                "id": "rec_1",
                                "description": "Dismiss overlay",
                                "tool_name": "browser_click",
                                "arguments_json": '{"target": "Close"}',
                                "dependencies": [],
                            },
                            {
                                "id": "rec_2",
                                "description": "Click Continue inside dialog",
                                "tool_name": "browser_click",
                                "arguments_json": '{"target": "Continue", "container": "Checkout Dialog"}',
                                "dependencies": ["rec_1"],
                            },
                        ],
                    }
                )
            return _json.dumps(
                {
                    "reasoning": "Initial click",
                    "steps": [
                        {
                            "id": "s1",
                            "description": "Click Continue",
                            "tool_name": "browser_click",
                            "arguments_json": '{"target": "Continue"}',
                            "dependencies": [],
                        }
                    ],
                }
            )

    provider = _MockProvider()
    planner = Planner(ai_provider=provider)
    replanner = Replanner(planner=planner, max_replan_attempts=2)
    reg = ToolRegistry()
    register_default_tools(reg)
    executor = AgentExecutor(tool_executor=ToolExecutor(reg), replanner=replanner)

    with ExecutionContext.bind_session("f3-replan-1"):
        ExecutionContext.for_session("f3-replan-1").set_metadata("owner_id", "local")
        goal = Goal(description="Continue checkout dialog")
        plan = planner.create_plan(goal)
        summary = executor.execute_plan(
            goal,
            plan,
            auth_context=AuthContext(source=AuthSource.UI, user_id="local"),
        )
        assert summary.success is True
        # Identical failing click was attempted ONLY ONCE (no blind duplicate retry before replanning!)
        assert drv.calls.count(("Continue", "")) == 1
        assert ("Close", "") in drv.calls
        assert ("Continue", "Checkout Dialog") in drv.calls
        assert any("click_intercepted" in p for p in provider.prompts)


def test_extension_security_authorization_revocation_and_disconnect_abort(tmp_path: Path):
    mgr, bridge = _reset_f3(tmp_path)
    ws_messages: list[dict[str, Any]] = []

    bridge.register_extension(
        owner_id="local",
        extension_id="ext_sec",
        tabs=[
            {"tab_id": "10", "url": "https://mail.example", "title": "Mail", "is_active": True},
            {"tab_id": "11", "url": "https://docs.example", "title": "Docs", "is_active": False},
        ],
        ws_sender=lambda p: ws_messages.append(dict(p)),
    )

    # 1. Cannot run command on unauthorized tab
    unauth = bridge.execute_command(owner_id="local", session_id="s1", command="click", tab_id="10", params={"target": "Send"})
    assert unauth["ok"] is False
    assert (unauth.get("data") or {}).get("failure_category") == "unauthorized"

    # 2. Cannot switch_tab to unauthorized tab directly
    unauth_sw = bridge.execute_command(owner_id="local", session_id="s1", command="switch_tab", tab_id="10")
    assert unauth_sw["ok"] is False

    # 3. Unsupported command blocked
    bad_cmd = bridge.execute_command(owner_id="local", session_id="s1", command="eval_js", tab_id="10")
    assert bad_cmd["ok"] is False

    # 4. Authorize two tabs, then revoke ONLY one tab cleanly
    bridge.authorize_tab(owner_id="local", session_id="s1", tab_id="10")
    bridge.authorize_tab(owner_id="local", session_id="s1", tab_id="11")
    bridge.revoke_tab(owner_id="local", session_id="s1", tab_id="10")
    assert bridge.is_tab_authorized(owner_id="local", session_id="s1", tab_id="10") is False
    assert bridge.is_tab_authorized(owner_id="local", session_id="s1", tab_id="11") is True
    assert any(m.get("type") == "revoke_tab" and m.get("tab_id") == "10" for m in ws_messages)

    # 5. Disconnect during pending RPC cancels immediately instead of hanging
    rpc_result: dict[str, Any] = {}

    def _run_rpc():
        rpc_result["out"] = bridge.execute_command(
            owner_id="local",
            session_id="s1",
            command="inspect_page",
            tab_id="11",
            timeout_sec=10.0,
        )

    t = threading.Thread(target=_run_rpc, daemon=True)
    t.start()
    time.sleep(0.15)
    t0 = time.perf_counter()
    bridge.disconnect_extension(owner_id="local", extension_id="ext_sec")
    t.join(timeout=2.0)
    assert (time.perf_counter() - t0) < 1.5
    assert rpc_result["out"]["ok"] is False
    assert "disconnected" in rpc_result["out"]["error"].lower()


# ---------------------------------------------------------------------------
# D. Real DOM Browser Fixture Test (Universal Sites, Playwright + Extension JS!)
# ---------------------------------------------------------------------------


def test_universal_dom_engine_playwright_and_extension_js_parity():
    """Verify both PlaywrightEdgeDriver and extensions/edge-bridge/background.js on real local Chromium DOM."""
    from playwright.sync_api import sync_playwright

    fixture_html = """<!doctype html>
<html>
<head>
<style>
  body { margin: 0; font-family: sans-serif; padding-top: 64px; }
  header.sticky-bar { position: fixed; top: 0; left: 0; right: 0; height: 52px; background: #111; color: #fff; z-index: 50; }
  .card { border: 1px solid #ccc; margin: 12px; padding: 12px; }
  .overlay-block { position: fixed; top: 140px; left: 20px; width: 220px; height: 60px; background: rgba(0,0,0,0.6); z-index: 99; }
  .scroll-panel { height: 90px; overflow-y: auto; border: 1px solid #999; }
  .scroll-inner { height: 400px; }
</style>
</head>
<body>
  <header class="sticky-bar">Global Top Bar</header>
  <p>ADD description text</p>
  <div class="card"><h3>Veggie Burger</h3><button type="button" onclick="document.getElementById('cart').innerText='Veggie Burger x1'">ADD</button></div>
  <div class="card"><h3>Cheese Pizza</h3><button type="button" onclick="document.getElementById('cart').innerText='Cheese Pizza x1'">ADD</button></div>
  <button type="button" disabled>Locked Promo</button>
  <div id="cart">Empty</div>

  <label for="notesInput">Delivery Notes</label>
  <input id="notesInput" type="text" placeholder="Delivery Notes" />
  <input id="pwField" type="password" value="topsecret99" />

  <label for="tierSelect">Tier</label>
  <select id="tierSelect">
    <option value="std">Standard</option>
    <option value="pro">Priority</option>
  </select>

  <button id="customCombo" role="combobox" aria-label="Cuisine Filter" aria-haspopup="listbox" onclick="document.getElementById('comboMenu').style.display='block'">All</button>
  <div id="comboMenu" role="listbox" style="display:none">
    <div role="option" onclick="document.getElementById('customCombo').innerText='South Indian'; this.setAttribute('aria-selected','true'); document.getElementById('comboMenu').style.display='none'">South Indian</div>
    <div role="option" onclick="document.getElementById('customCombo').innerText='North Indian'; this.setAttribute('aria-selected','true'); document.getElementById('comboMenu').style.display='none'">North Indian</div>
  </div>

  <div class="overlay-block" aria-label="Blocking Ad Banner"></div>
  <button id="blockedBtn" style="position:fixed; top:150px; left:40px; z-index:10;" onclick="document.getElementById('cart').innerText='Clicked Blocked'">Under Overlay</button>

  <div id="panelList" class="scroll-panel"><div class="scroll-inner">Panel Top ... Panel Bottom</div></div>

  <form onsubmit="event.preventDefault(); document.getElementById('cart').innerText='Submitted:' + document.getElementById('notesInput').value;">
    <button type="submit">Submit Order</button>
  </form>
</body>
</html>"""

    bg_js_source = Path("extensions/edge-bridge/background.js").read_text(encoding="utf-8")
    # Extract DOM engine functions + handleCommand up to chrome.runtime.onMessage cleanly for evaluation
    script_part = bg_js_source.split("chrome.runtime.onMessage.addListener", 1)[0]

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="msedge", headless=True)
        except Exception:
            pytest.skip("Playwright msedge headless launch unavailable in current sandbox environment.")
            return
        try:
            page = browser.new_page(viewport={"width": 1024, "height": 700})
            page.set_content(fixture_html)

            # Inject Extension DOM engine functions directly into isolated page context and verify parity!
            page.add_script_tag(
                content=f"""
                {script_part}
                window.__f3 = {{ pageInspectScript, pageClickScript, pageTypeScript, pageSelectOptionScript, pageScrollScript }};
                """
            )

            obs = page.evaluate("() => window.__f3.pageInspectScript(true)")
            # 1. Password field value MUST be scrubbed
            pw_els = [e for e in obs["elements"] if e["elementId"] == "pwField"]
            assert pw_els and pw_els[0]["value"] == ""

            # 2. Ambiguous ADD rejected without container
            amb = page.evaluate("() => window.__f3.pageClickScript('ADD', '')")
            assert amb["ok"] is False and amb["failure_category"] == "ambiguous_target"

            # 3. Scoped ADD inside Cheese Pizza selects ONLY Cheese Pizza
            ok_click = page.evaluate("() => window.__f3.pageClickScript('ADD', 'Cheese Pizza')")
            assert ok_click["ok"] is True
            assert page.text_content("#cart") == "Cheese Pizza x1"

            # 4. Descriptive <p>ADD description text</p> cannot be clicked
            p_click = page.evaluate("() => window.__f3.pageClickScript('ADD description text', '')")
            assert p_click["ok"] is False and p_click["failure_category"] == "target_not_found"

            # 5. Disabled button rejected cleanly
            dis_click = page.evaluate("() => window.__f3.pageClickScript('Locked Promo', '')")
            assert dis_click["ok"] is False and dis_click["failure_category"] == "element_disabled"

            # 6. Overlay interception detected via elementFromPoint
            ov_click = page.evaluate("() => window.__f3.pageClickScript('Under Overlay', '')")
            assert ov_click["ok"] is False and ov_click["failure_category"] == "click_intercepted"

            # 7. Missing input MUST NOT fall back to first input (#notesInput)!
            bad_type = page.evaluate("() => window.__f3.pageTypeScript('NonExistent Box', 'oops', false, true, '')")
            assert bad_type["ok"] is False and bad_type["failure_category"] == "input_resolution_failure"
            assert page.input_value("#notesInput") == ""

            # 8. Target input typing without auto-submit preserves unsubmitted form state
            good_type = page.evaluate("() => window.__f3.pageTypeScript('Delivery Notes', 'Ring bell', false, true, '')")
            assert good_type["ok"] is True and good_type["value"] == "Ring bell"
            assert page.text_content("#cart") == "Cheese Pizza x1"

            # 9. Native select & custom ARIA combobox both select & verify option state
            nat_sel = page.evaluate("() => window.__f3.pageSelectOptionScript('Tier', 'Priority', '')")
            assert nat_sel["ok"] is True and nat_sel["selectedValue"] == "Priority"

            cus_sel = page.evaluate("() => window.__f3.pageSelectOptionScript('Cuisine Filter', 'South Indian', '')")
            assert cus_sel["ok"] is True and cus_sel["selectionConfirmed"] is True

            # 10. Nested scrollable panel scrolls & reports delta (unlike non-scrollable container)
            bad_scr = page.evaluate("() => window.__f3.pageScrollScript('down', 120, '#cart')")
            assert bad_scr["moved"] is False and bad_scr["target"] == "wrong_scroll_container"
            pan_scr = page.evaluate("() => window.__f3.pageScrollScript('down', 120, '#panelList')")
            assert pan_scr["moved"] is True and pan_scr["after"] > pan_scr["before"]
        finally:
            browser.close()


def test_playwright_driver_real_dom_parity(tmp_path: Path):
    """Verify PlaywrightEdgeDriver enforces identical ambiguity, non-interactive, overlay, input & dropdown rules on real DOM."""
    drv = PlaywrightEdgeDriver(
        owner_id="local",
        session_id="pw_f3",
        connection_mode="managed_profile",
        headless=True,
        user_data_dir=str(tmp_path / "pw_profile"),
    )
    try:
        try:
            page_res = drv._run(lambda: drv._ensure_browser_on_thread())
        except Exception:
            pytest.skip("Playwright msedge headless launch unavailable in current sandbox environment.")
            return

        html = """<!doctype html>
<html><body>
  <p>ADD summary label</p>
  <div class="product-card"><h3>Masala Dosa</h3><button type="button" onclick="document.getElementById('cart').innerText='Masala Dosa x1'">ADD</button></div>
  <div class="product-card"><h3>Idli Sambar</h3><button type="button" onclick="document.getElementById('cart').innerText='Idli Sambar x1'">ADD</button></div>
  <button type="button" disabled>Disabled Button</button>
  <div id="cart">Empty</div>
  <label for="boxA">Search Dish</label>
  <input id="boxA" type="text" placeholder="Search Dish" />
  <div id="panelBox" style="height:80px;overflow-y:auto;"><div style="height:360px;">Inner scrollable items</div></div>
</body></html>"""
        drv._run(lambda: page_res.set_content(html))
        obs_r = drv.inspect_page()
        assert obs_r.success is True
        assert any(e.fingerprint for e in obs_r.observation.elements)

        # 1. Ambiguous ADD rejected without container
        amb = drv.click("ADD")
        assert amb.success is False
        assert amb.failure_category == "ambiguous_target"

        # 2. Scoped ADD works cleanly
        ok_add = drv.click("ADD", container="Idli Sambar")
        assert ok_add.success is True and ok_add.verified is True
        assert "Idli Sambar x1" in (ok_add.observation.visible_text or "")

        # 3. Paragraph descriptive text cannot be clicked
        para = drv.click("ADD summary label")
        assert para.success is False

        # 4. Disabled control rejected cleanly
        dis = drv.click("Disabled Button")
        assert dis.success is False
        assert dis.failure_category == "element_disabled"

        # 5. Missing input rejected without touching #boxA
        bad_inp = drv.type_text("Missing Field", "abc")
        assert bad_inp.success is False
        assert bad_inp.failure_category == "input_resolution_failure"

        # 6. Target input works without auto-submit
        ok_inp = drv.type_text("Search Dish", "Vada", submit=False)
        assert ok_inp.success is True and ok_inp.verified is True

        # 7. Wrong container scroll vs real nested panel scroll
        bad_scr = drv.scroll("down", 100, target="#cart")
        assert bad_scr.verified is False
        assert bad_scr.failure_category == "wrong_scroll_container"
        good_scr = drv.scroll("down", 100, target="#panelBox")
        assert good_scr.verified is True
    finally:
        drv.close()


def test_extension_websocket_onopen_close_race_no_null_send():
    """Verify ws.onopen resuming after ws.onclose (ws=null) never throws null.send TypeError."""
    import json
    import shutil
    import subprocess

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js unavailable to execute background.js lifecycle test.")
        return

    node_script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const src = fs.readFileSync("extensions/edge-bridge/background.js", "utf8");
const unhandled = [];
process.on("unhandledRejection", (err) => unhandled.push(err));
process.on("uncaughtException", (err) => unhandled.push(err));

let pendingTabResolve = null;
let tabQueryCount = 0;
const sockets = [];
const messageListeners = [];

class MockWebSocket {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;
  constructor(url) {
    this.url = url;
    this.readyState = MockWebSocket.CONNECTING;
    this.sent = [];
    this.closed = false;
    sockets.push(this);
  }
  send(data) {
    if (this.readyState !== MockWebSocket.OPEN) {
      throw new Error("Socket not open");
    }
    this.sent.push(JSON.parse(data));
  }
  close() {
    this.closed = true;
    this.readyState = MockWebSocket.CLOSED;
  }
}

const storageData = {
  backendUrl: "http://127.0.0.1:8000",
  authToken: "test-token-123",
  extensionId: "edge_test1",
  authorizedTabIds: [],
  controlPaused: false
};

const context = {
  WebSocket: MockWebSocket,
  URL,
  Set,
  Map,
  Promise,
  JSON,
  Array,
  String,
  Boolean,
  Math,
  navigator: { userAgent: "EdgeTest" },
  setTimeout: () => 1,
  clearTimeout: () => {},
  fetch: async () => ({ ok: true }),
  chrome: {
    storage: {
      local: {
        get: async (keys) => {
          const out = {};
          for (const k of keys) out[k] = storageData[k];
          return out;
        },
        set: async (obj) => Object.assign(storageData, obj)
      }
    },
    tabs: {
      query: () => {
        tabQueryCount += 1;
        if (tabQueryCount === 1) {
          return new Promise((resolve) => { pendingTabResolve = resolve; });
        }
        return Promise.resolve([{ id: 42, url: "https://example.com", title: "Example", active: true }]);
      },
      onCreated: { addListener: () => {} },
      onRemoved: { addListener: () => {} },
      onUpdated: { addListener: () => {} },
      onActivated: { addListener: () => {} }
    },
    runtime: {
      onMessage: { addListener: (fn) => messageListeners.push(fn) }
    },
    alarms: {
      create: () => {},
      onAlarm: { addListener: () => {} }
    }
  }
};

vm.createContext(context);
vm.runInContext(src, context);

(async () => {
  // Let startup connectWebSocket() create socket[0]
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(sockets.length, 1);

  const s0 = sockets[0];
  s0.readyState = MockWebSocket.OPEN;
  const openPromise = s0.onopen();

  // Close socket while querySafeTabs() is awaiting — previously left ws=null then crashed at ws.send()!
  s0.readyState = MockWebSocket.CLOSED;
  s0.onclose();
  assert.strictEqual(vm.runInContext("ws", context), null);

  pendingTabResolve([{ id: 1, url: "https://example.com", title: "Tab1", active: true }]);
  await openPromise;
  await new Promise((r) => setImmediate(r));

  assert.strictEqual(s0.sent.length, 0, "Closed socket must not attempt send");
  assert.strictEqual(unhandled.length, 0, "No unhandled rejection allowed: " + (unhandled[0] && unhandled[0].message));

  // Verify concurrent connectWebSocket() calls only create one socket
  await Promise.all([context.connectWebSocket(), context.connectWebSocket()]);
  assert.strictEqual(sockets.length, 2);

  // Verify normal reconnect + auth frame works cleanly and forceReconnect replaces cleanly
  await context.connectWebSocket(true);
  assert.strictEqual(sockets.length, 3);
  const s1 = sockets[1];
  assert.strictEqual(s1.closed, true);
  // Late/detached onclose on superseded s1 must not fire or null the newer socket s2
  assert.strictEqual(s1.onclose, null);
  const s2 = sockets[2];
  assert.strictEqual(vm.runInContext("ws", context), s2);
  s2.readyState = MockWebSocket.OPEN;
  await s2.onopen();
  assert.strictEqual(s2.sent.length, 1);
  assert.strictEqual(s2.sent[0].type, "auth");
  assert.strictEqual(s2.sent[0].token, "test-token-123");
  assert.strictEqual(unhandled.length, 0);
  console.log("OK");
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node_bin, "-e", node_script],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, f"Node lifecycle test failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
    assert "OK" in proc.stdout


def test_extension_auto_bootstrap_and_expired_token_refresh():
    """Verify extension auto-bootstraps on localhost without pasting and refreshes expired hlk. tokens."""
    import shutil
    import subprocess

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js unavailable to execute background.js bootstrap test.")
        return

    node_script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const src = fs.readFileSync("extensions/edge-bridge/background.js", "utf8");
const sockets = [];
const fetchCalls = [];
let bootCounter = 0;

class MockWebSocket {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;
  constructor(url) {
    this.url = url;
    this.readyState = MockWebSocket.CONNECTING;
    this.sent = [];
    sockets.push(this);
  }
  send(data) { this.sent.push(JSON.parse(data)); }
  close() { this.readyState = MockWebSocket.CLOSED; }
}

const storageData = {
  backendUrl: "http://127.0.0.1:8000",
  authToken: "",
  extensionId: "edge_auto1",
  authorizedTabIds: [],
  controlPaused: false
};

const context = {
  WebSocket: MockWebSocket,
  URL,
  Set,
  Map,
  Promise,
  JSON,
  Array,
  String,
  Boolean,
  Math,
  Date,
  Number,
  navigator: { userAgent: "EdgeTest" },
  setTimeout: () => 1,
  clearTimeout: () => {},
  fetch: async (url, opts) => {
    fetchCalls.push({ url, method: (opts && opts.method) || "GET" });
    if (url.endsWith("/api/v1/auth/desktop-bootstrap")) {
      bootCounter += 1;
      return {
        ok: true,
        status: 200,
        json: async () => ({ token: `hlk.auto.${bootCounter}`, expires_in: 86400 })
      };
    }
    return { ok: true, status: 200, json: async () => ({}) };
  },
  chrome: {
    storage: {
      local: {
        get: async (keys) => {
          const out = {};
          for (const k of keys) out[k] = storageData[k];
          return out;
        },
        set: async (obj) => Object.assign(storageData, obj)
      }
    },
    tabs: {
      query: async () => [{ id: 10, url: "https://www.swiggy.com", title: "Swiggy", active: true }],
      onCreated: { addListener: () => {} },
      onRemoved: { addListener: () => {} },
      onUpdated: { addListener: () => {} },
      onActivated: { addListener: () => {} }
    },
    runtime: { onMessage: { addListener: () => {} } },
    alarms: { create: () => {}, onAlarm: { addListener: () => {} } }
  }
};

vm.createContext(context);
vm.runInContext(src, context);

(async () => {
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(bootCounter, 1, "Should auto-bootstrap token on localhost when empty");
  assert.strictEqual(storageData.authToken, "hlk.auto.1");
  assert.strictEqual(sockets.length, 1);

  const s0 = sockets[0];
  s0.readyState = MockWebSocket.OPEN;
  await s0.onopen();
  assert.strictEqual(s0.sent[0].type, "auth");
  assert.strictEqual(s0.sent[0].token, "hlk.auto.1");

  // Simulate backend rejecting expired token (error + 1008 close)
  await s0.onmessage({ data: JSON.stringify({ type: "error", error: "Invalid or expired token." }) });
  s0.readyState = MockWebSocket.CLOSED;
  await s0.onclose({ code: 1008 });
  assert.strictEqual(storageData.authToken, "", "Expired hlk. token must be cleared for automatic refresh");

  await context.connectWebSocket(true);
  assert.strictEqual(bootCounter, 2, "Should fetch fresh token after 1008 rejection");
  assert.strictEqual(storageData.authToken, "hlk.auto.2");
  console.log("AUTO_AUTH_OK");
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
"""
    proc = subprocess.run([node_bin, "-e", node_script], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"Auto-bootstrap test failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
    assert "AUTO_AUTH_OK" in proc.stdout


def test_single_env_settings_propagate_gemini_model_and_cdp_url(tmp_path: Path):
    """Verify .env GEMINI_MODEL and HEY_LUCK_BROWSER_CDP_URL are honored without duplicate settings."""
    from backend.ai.factory import create_ai_manager
    from backend.core.config import Settings

    env_file = tmp_path / ".env"
    env_file.write_text(
        "GEMINI_API_KEY=test-fake-key-123456\n"
        "GEMINI_MODEL=gemini-3.8-flash\n"
        "HEY_LUCK_BROWSER_CDP_URL=http://127.0.0.1:9222\n",
        encoding="utf-8",
    )
    cfg = Settings(_env_file=env_file)
    assert cfg.gemini_model == "gemini-3.8-flash"
    assert cfg.cloud_model == "gemini-3.8-flash"
    assert cfg.browser_cdp_url == "http://127.0.0.1:9222"

    mgr = create_ai_manager(cfg)
    assert mgr.cloud_provider is not None
    assert getattr(mgr.cloud_provider, "model_name", "") == "gemini-3.8-flash"


def test_clickable_search_trigger_reveals_input_on_real_dom_and_extension_js(tmp_path: Path):
    """Verify Swiggy-style clickable search links reveal input for type_text without unsafe arbitrary fallback."""
    from playwright.sync_api import sync_playwright

    html = """<!doctype html>
<html><body>
  <a id="searchTrigger" href="#search" onclick="event.preventDefault(); document.getElementById('searchModal').style.display='block'; document.getElementById('searchBox').focus();">
    Search for restaurant, item or more
  </a>
  <div id="searchModal" role="dialog" style="display:none;">
    <input id="searchBox" type="search" placeholder="Search for restaurant, item or more" />
  </div>
  <input id="couponBox" type="text" placeholder="Coupon Code" />
</body></html>"""

    bg_js_source = Path("extensions/edge-bridge/background.js").read_text(encoding="utf-8")
    script_part = bg_js_source.split("chrome.runtime.onMessage.addListener", 1)[0]

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="msedge", headless=True)
        except Exception:
            pytest.skip("Playwright msedge headless launch unavailable in current sandbox environment.")
            return
        try:
            page = browser.new_page()
            page.set_content(html)
            page.add_script_tag(
                content=f"{script_part}\nwindow.__t = {{ pageClickSearchTriggerScript, pageTypeScript }};"
            )
            before = page.evaluate("() => window.__t.pageTypeScript('Search for restaurant, item or more', 'paneer fried rice', false, true, '')")
            assert before["ok"] is False and before["failure_category"] == "input_resolution_failure"
            assert page.input_value("#couponBox") == ""

            trig = page.evaluate("() => window.__t.pageClickSearchTriggerScript('Search for restaurant, item or more', '')")
            assert trig["ok"] is True
            after = page.evaluate("() => window.__t.pageTypeScript('Search for restaurant, item or more', 'paneer fried rice', false, true, '')")
            assert after["ok"] is True and after["value"] == "paneer fried rice"
            assert page.input_value("#searchBox") == "paneer fried rice"
            assert page.input_value("#couponBox") == ""
        finally:
            browser.close()

    # Also verify PlaywrightEdgeDriver end-to-end
    drv = PlaywrightEdgeDriver(
        owner_id="local",
        session_id="pw_trigger",
        connection_mode="managed_profile",
        headless=True,
        user_data_dir=str(tmp_path / "pw_trig_profile"),
    )
    try:
        try:
            p_page = drv._run(lambda: drv._ensure_browser_on_thread())
        except Exception:
            pytest.skip("Playwright msedge persistent launch unavailable in sandbox.")
            return
        drv._run(lambda: p_page.set_content(html))
        res = drv.type_text("Search for restaurant, item or more", "paneer fried rice", submit=False)
        assert res.success is True and res.verified is True
        assert drv._run(lambda: p_page.input_value("#searchBox")) == "paneer fried rice"
        assert drv._run(lambda: p_page.input_value("#couponBox")) == ""
    finally:
        drv.close()


def test_chat_orchestrator_continuation_stays_scoped_and_handles_503_gracefully():
    """Verify NEEDS_CONTINUATION preserves browser scoping and AIProviderError 503 returns clean message."""
    from unittest.mock import MagicMock
    from backend.ai import AIProviderError, CapabilityCategory, IntentCategory, IntentRoute, ModelProfileName
    from backend.memory.managers.chat_orchestrator import ChatOrchestrator
    from backend.tools.tool_registry import ToolRegistry
    from backend.tools.tools import register_default_tools

    reg = ToolRegistry()
    register_default_tools(reg)

    orch = object.__new__(ChatOrchestrator)
    orch._tool_registry = reg
    orch._provider = MagicMock()
    orch._provider.supports_tools = True
    orch._provider.tool_schema_format = "gemini"
    orch._provider.generate_reply.side_effect = AIProviderError("Gemini reply error: 503 UNAVAILABLE")
    orch._task_mgr = MagicMock()
    orch._task_mgr.is_cancelled.return_value = False
    orch._set_tools_executed = MagicMock()
    orch._record_assistant_turn = MagicMock()
    orch._set_pending_confirmation = MagicMock()
    orch._tool_executor = MagicMock()
    orch._tool_executor.execute.return_value = MagicMock(
        success=True, verified=True, result="Opened page", error=None, metadata={}
    )
    orch._sanitize_text_safely = lambda x: str(x)
    orch._build_routing_kwargs = lambda **kw: {}
    orch._emit_acknowledgment = MagicMock()

    browser_route = IntentRoute(
        primary_intent=IntentCategory.BROWSER_AUTOMATION,
        capabilities=[CapabilityCategory.BROWSER],
        selected_profile=ModelProfileName.GENERAL,
        task_category="browser_automation",
        tools_required=True,
        relevant_tool_domains=("browser",),
    )
    decls = orch._get_tool_declarations_for_provider(classification=browser_route, force_all=False)
    names = {d["name"] for d in decls}
    assert "browser_open" in names
    assert "open_application" not in names

    task_rec = MagicMock(task_id="t_503", user_request="Order paneer fried rice")
    reply = orch._execute_tool_loop(
        task_rec=task_rec,
        user_request="Order paneer fried rice",
        initial_text=None,
        initial_function_calls=[{"name": "browser_open", "args": {"url": "https://www.swiggy.com"}}],
        recent_history=[],
        memory_brief="",
        tool_declarations=decls,
        confirmed=False,
        language="en",
        session_id="s_503",
        auth_context=None,
        on_acknowledgment=None,
    )
    assert "temporarily overloaded or unavailable" in reply.lower()
    orch._task_mgr.mark_failed.assert_called_once()


def test_planner_schema_no_additional_properties_and_gemini_503_504_fallback():
    """Verify GeneratedPlanPayload omits additionalProperties and CloudGeminiProvider falls back on 503/504."""
    import json
    from unittest.mock import MagicMock
    from backend.agent.planner import GeneratedPlanPayload
    from backend.ai.providers.cloud_gemini import CloudGeminiProvider

    schema_txt = json.dumps(GeneratedPlanPayload.model_json_schema())
    assert "additionalProperties" not in schema_txt

    prov = CloudGeminiProvider(api_key="test-fake-key-123456", model_name="gemini-3.5-flash")
    assert prov._should_fallback_model(
        RuntimeError("504 DEADLINE_EXCEEDED"), model_name="gemini-3.5-flash", is_last=False, operation="reply"
    ) is True
    assert prov._should_fallback_model(
        RuntimeError("503 UNAVAILABLE"), model_name="gemini-3.5-flash", is_last=False, operation="structured"
    ) is True


def test_replanner_does_not_nest_notes_or_repeat_youtube_rule_loop():
    """Verify Replanner avoids nesting recovery notes and Planner stops repeating search_youtube_and_play."""
    from unittest.mock import MagicMock
    from backend.agent.goal_model import Goal
    from backend.agent.plan_model import Plan, PlanStep
    from backend.agent.planner import Planner
    from backend.agent.replanner import Replanner
    from backend.tools.tool_registry import ToolRegistry
    from backend.tools.tools import register_default_tools

    reg = ToolRegistry()
    register_default_tools(reg)
    fake_ai = MagicMock()
    fake_ai.generate_structured.side_effect = RuntimeError("force fallback")
    planner = Planner(ai_provider=fake_ai, tool_registry=reg)
    replanner = Replanner(planner=planner, max_replan_attempts=2)

    orig_goal = Goal(description="Play YouTube video Avengers Doomsday trailer in Telugu")
    failed_step = PlanStep(
        id="step_1",
        description="Play YouTube video for 'Avengers Doomsday trailer in Telugu'",
        tool_name="search_youtube_and_play",
        arguments={"query": "Avengers Doomsday trailer in Telugu"},
    )
    failed_step.mark_failed("Executed but not verified: Opened YouTube video (opened but playback not verified).")
    plan = Plan(goal_id=orig_goal.id, steps=[failed_step])

    res = replanner.evaluate_and_replan(orig_goal, plan, failed_step, current_replan_count=0, completed_steps=[], failed_actions=[])
    assert res.should_replan is False
    assert "failed to generate" in res.reason.lower() or "unavailable" in res.reason.lower() or "refusing" in res.reason.lower() or res.new_plan is None
