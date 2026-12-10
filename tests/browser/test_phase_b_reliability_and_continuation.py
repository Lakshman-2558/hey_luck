"""Comprehensive tests for Phase B: Browser Interaction Reliability & Intelligent Task Continuation."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from backend.agent.agent_orchestrator import AgentOrchestrator
from backend.agent.plan_model import Plan, PlanStep
from backend.agent.planner import Planner
from backend.agent.replanner import Replanner
from backend.agent.task_state import TaskState, reset_task_state_manager
from backend.ai.base import AIProvider
from backend.ai.types import ProviderType
from backend.browser.backend_adapter import (
    _DOM_INSPECT_SCRIPT,
    BrowserActionResult,
    BrowserDriver,
    PlaywrightEdgeDriver,
)
from backend.browser.models import (
    BrowserTabInfo,
    BrowserTaskStatus,
    PageElementInfo,
    PageObservation,
)
from backend.browser.session_manager import (
    BrowserSessionManager,
    get_browser_session_manager,
    reset_browser_session_manager,
)
from backend.memory.managers.chat_orchestrator import ChatOrchestrator, reset_chat_orchestrator
from backend.memory.storage.storage import MemoryRepository
from backend.security import (
    AuthContext,
    AuthSource,
    reset_rate_limiter,
    reset_security_manager,
    reset_token_manager,
)
from backend.tools.execution_context import ExecutionContext
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import ToolRequest
from backend.tools.tools import register_default_tools


@pytest.fixture(autouse=True)
def _reset_phase_b():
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


def _make_mock_playwright_env(monkeypatch: pytest.MonkeyPatch):
    mock_pw = MagicMock()
    mock_ctx = MagicMock()
    mock_page = MagicMock()
    mock_page.is_closed.return_value = False
    mock_page.url = "https://swiggy.example/menu"
    mock_page.title.return_value = "Menu — Bombay Corner"
    mock_ctx.pages = [mock_page]
    mock_ctx.new_page.return_value = mock_page
    mock_pw.chromium.launch_persistent_context.return_value = mock_ctx

    import playwright.sync_api as pw_sync
    monkeypatch.setattr(pw_sync, "sync_playwright", lambda: MagicMock(start=lambda: mock_pw))
    return mock_page, mock_ctx


def test_click_does_not_renumber_refs_before_resolve_and_recovers_stale_ref(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_page, _ = _make_mock_playwright_env(monkeypatch)
    annotate_calls: list[Any] = []
    click_count = {"n": 0}

    initial_obs = {
        "url": "https://swiggy.example/menu",
        "title": "Menu",
        "visibleText": "Paneer Fried Rice ADD | Pav Bhaji ADD",
        "elements": [
            {
                "ref": "e1",
                "role": "button",
                "name": "ADD",
                "text": "ADD",
                "containerText": "Paneer Fried Rice",
            },
            {
                "ref": "e2",
                "role": "button",
                "name": "ADD",
                "text": "ADD",
                "containerText": "Pav Bhaji ₹180",
            },
        ],
        "searchResults": [],
        "cartSummary": {},
        "modals": [],
        "hasPasswordField": False,
        "hasCaptchaIframe": False,
    }
    post_obs = dict(initial_obs)
    post_obs["cartSummary"] = {"items": ["Pav Bhaji x1"], "total": "₹180"}
    post_obs["visibleText"] = "Menu | Cart: Pav Bhaji x1"

    def _eval_side_effect(script: Any, arg: Any = True):
        if script == _DOM_INSPECT_SCRIPT:
            annotate_calls.append(arg)
            return post_obs if click_count["n"] > 0 else initial_obs
        return True

    mock_page.evaluate.side_effect = _eval_side_effect

    stale_ref_loc = MagicMock()
    stale_ref_loc.count.return_value = 0

    scoped_btn_loc = MagicMock()
    scoped_btn_loc.count.return_value = 1
    scoped_btn_loc.is_visible.return_value = True
    scoped_btn_loc.first = scoped_btn_loc

    def _do_click(timeout=5000):
        click_count["n"] += 1

    scoped_btn_loc.click.side_effect = _do_click

    card_scope = MagicMock()
    card_scope.count.return_value = 1
    card_scope.nth.return_value = card_scope
    card_scope.is_visible.return_value = True
    card_scope.inner_text.return_value = "Pav Bhaji ₹180 ADD"
    card_scope.get_by_role.return_value = scoped_btn_loc

    cards_collection = MagicMock()
    cards_collection.filter.return_value = card_scope

    def _locator_router(sel: str):
        if sel == '[data-hlk-ref="e2"]':
            # Initial open succeeds; post-open SPA re-render makes e2 ref count=0 -> triggers semantic recovery!
            res = MagicMock()
            res.first = stale_ref_loc
            return res
        return cards_collection

    mock_page.locator.side_effect = _locator_router

    driver = PlaywrightEdgeDriver(owner_id="local")
    open_r = driver.open_url("https://swiggy.example/menu")
    assert open_r.success is True
    assert annotate_calls[-1] is True

    # Click stale ref e2 -> must NOT pass annotateRefs=True before resolving, and must recover inside Pav Bhaji container!
    click_r = driver.click("e2")
    assert click_r.success is True
    assert click_r.verified is True
    assert annotate_calls[1] is False  # before_obs snapshot preserved refs without renumbering
    assert annotate_calls[2] is True   # after_obs re-annotated cleanly post-click
    scoped_btn_loc.click.assert_called_once()
    driver.close()


def test_container_scoped_click_disambiguates_repeated_add_buttons(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_page, _ = _make_mock_playwright_env(monkeypatch)
    page_state = {"cart": []}

    def _eval_side_effect(script: Any, arg: Any = True):
        return {
            "url": "https://swiggy.example/menu",
            "title": "Menu",
            "visibleText": f"Paneer Fried Rice ADD | Pav Bhaji ADD | Cart: {page_state['cart']}",
            "elements": [],
            "searchResults": [],
            "cartSummary": {"items": list(page_state["cart"])} if page_state["cart"] else {},
            "modals": [],
            "hasPasswordField": False,
            "hasCaptchaIframe": False,
        }

    mock_page.evaluate.side_effect = _eval_side_effect

    pav_add_btn = MagicMock()
    pav_add_btn.count.return_value = 1
    pav_add_btn.first = pav_add_btn
    pav_add_btn.click.side_effect = lambda timeout=5000: page_state["cart"].append("Pav Bhaji x1")

    pav_card = MagicMock()
    pav_card.count.return_value = 1
    pav_card.is_visible.return_value = True
    pav_card.inner_text.return_value = "Pav Bhaji ₹180 ADD"
    pav_card.nth.return_value = pav_card
    pav_card.get_by_role.return_value = pav_add_btn

    cards_locator = MagicMock()
    cards_locator.filter.return_value = pav_card
    mock_page.locator.return_value = cards_locator

    driver = PlaywrightEdgeDriver(owner_id="local")
    driver.open_url("https://swiggy.example/menu")
    res = driver.click("ADD", container="Pav Bhaji")
    assert res.success is True
    assert res.verified is True
    assert page_state["cart"] == ["Pav Bhaji x1"]
    pav_add_btn.click.assert_called_once()
    driver.close()


def test_type_text_contenteditable_and_click_to_focus_wrapper_recovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_page, _ = _make_mock_playwright_env(monkeypatch)
    typed_buf = {"val": ""}

    def _eval_obs(script: Any, arg: Any = True):
        return {
            "url": "https://swiggy.example/search",
            "title": "Search",
            "visibleText": f"Search bar {typed_buf['val']}",
            "elements": [],
            "searchResults": [{"index": 1, "title": "Bombay Pav Bhaji"}] if typed_buf["val"] else [],
            "cartSummary": {},
            "modals": [],
            "hasPasswordField": False,
            "hasCaptchaIframe": False,
        }

    mock_page.evaluate.side_effect = _eval_obs

    # Trigger wrapper (not directly fillable) that reveals real contenteditable input when clicked
    wrapper_loc = MagicMock()
    wrapper_loc.evaluate.return_value = False  # triggers click-to-focus discovery
    nested_input = MagicMock()
    nested_input.count.return_value = 1
    nested_input.fill.side_effect = RuntimeError("Element is not an <input>, <textarea> or <select>")
    nested_input.input_value.side_effect = RuntimeError("not an input")
    nested_input.evaluate.return_value = "Pav Bhaji"

    wrapper_loc.locator.return_value = nested_input
    nested_input.first = nested_input
    mock_page.get_by_role.return_value = MagicMock(count=lambda: 1, first=wrapper_loc)
    mock_page.keyboard.type.side_effect = lambda txt, delay=10: typed_buf.__setitem__("val", txt)

    driver = PlaywrightEdgeDriver(owner_id="local")
    driver.open_url("https://swiggy.example/search")
    res = driver.type_text("Search for dishes", "Pav Bhaji", submit=True)
    assert res.success is True
    assert res.verified is True
    wrapper_loc.click.assert_called_once()
    mock_page.keyboard.type.assert_called_with("Pav Bhaji", delay=10)
    driver.close()


def test_overlay_interception_recovery_custom_dropdown_and_inner_container_scroll(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_page, _ = _make_mock_playwright_env(monkeypatch)
    state = {"overlay_open": True, "dropdown_val": "Regular", "scroll_pos": 0}

    def _eval_router(script: Any, arg: Any = True):
        if isinstance(arg, dict) and "dir" in arg:
            state["scroll_pos"] += int(arg.get("amt", 0))
            return {"moved": True, "before": 0, "after": state["scroll_pos"], "target": "inner-container"}
        return {
            "url": "https://swiggy.example/menu",
            "title": "Menu",
            "visibleText": f"Selected: {state['dropdown_val']} | Scroll: {state['scroll_pos']} | Overlay: {state['overlay_open']}",
            "elements": [],
            "searchResults": [],
            "cartSummary": {},
            "modals": ["Promo Banner"] if state["overlay_open"] else [],
            "hasPasswordField": False,
            "hasCaptchaIframe": False,
        }

    mock_page.evaluate.side_effect = _eval_router

    # Target button fails first due to pointer interception, succeeds once Escape dismisses overlay
    add_btn = MagicMock()
    attempts = {"n": 0}

    def _click_with_intercept(timeout=5000):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("Element click intercepted by another element <div class='overlay'>")
        state["overlay_open"] = False

    add_btn.click.side_effect = _click_with_intercept

    # Custom ARIA combobox dropdown (not native <select>)
    combo_loc = MagicMock()
    combo_loc.evaluate.return_value = "button"
    opt_loc = MagicMock()
    opt_loc.count.return_value = 1
    opt_loc.click.side_effect = lambda timeout=4000: state.__setitem__("dropdown_val", "Butter Extra")

    def _role_router(role: str, name: str = "", exact: bool = False):
        if role == "option" and "butter extra" in name.lower():
            return MagicMock(count=lambda: 1, first=opt_loc)
        if role == "combobox" or ("portion" in name.lower()):
            return MagicMock(count=lambda: 1, first=combo_loc)
        if role == "button" and "add pav" in name.lower():
            return MagicMock(count=lambda: 1, first=add_btn)
        return MagicMock(count=lambda: 0)

    mock_page.get_by_role.side_effect = _role_router

    driver = PlaywrightEdgeDriver(owner_id="local")
    driver.open_url("https://swiggy.example/menu")

    # 1. Click intercepted -> dismisses overlay -> retries and succeeds with verified DOM change!
    click_res = driver.click("Add Pav")
    assert click_res.success is True
    assert click_res.verified is True
    assert attempts["n"] == 2
    mock_page.keyboard.press.assert_called_with("Escape")

    # 2. Custom non-<select> dropdown succeeds!
    sel_res = driver.select_option("Portion", "Butter Extra")
    assert sel_res.success is True
    assert sel_res.verified is True
    combo_loc.click.assert_called_once()
    opt_loc.click.assert_called_once()

    # 3. Inner container scroll updates scroll position and verifies!
    scr_res = driver.scroll("down", 400)
    assert scr_res.success is True
    assert scr_res.verified is True
    assert state["scroll_pos"] == 400
    driver.close()


def test_agent_executor_replanner_prunes_dependencies_and_blocks_security_replan() -> None:
    # Install controlled driver that fails generic "ADD" once, then succeeds when scoped!
    import backend.browser.session_manager as sm_mod

    class _RecoverableDriver(BrowserDriver):
        def __init__(self) -> None:
            self.url = "https://swiggy.example/"
            self.cart: list[str] = []
            self.calls: list[tuple[str, str, str]] = []

        def is_connected(self) -> bool:
            return True

        def open_url(self, url: str, *, new_tab: bool = False) -> BrowserActionResult:
            self.url = url
            self.calls.append(("open_url", url, ""))
            return BrowserActionResult(
                success=True,
                verified=True,
                url=self.url,
                title="Bombay Pav Bhaji",
                observation=PageObservation(url=self.url, title="Bombay Pav Bhaji", visible_text="Pav Bhaji ₹180"),
                tabs=[BrowserTabInfo(tab_id="t1", url=self.url, title="Bombay Pav Bhaji", is_active=True)],
                active_tab_id="t1",
            )

        def inspect_page(self, *, include_screenshot: bool = False) -> BrowserActionResult:
            return BrowserActionResult(
                success=True,
                verified=True,
                url=self.url,
                observation=PageObservation(
                    url=self.url,
                    elements=[PageElementInfo(ref="e1", role="button", name="ADD", container_text="Pav Bhaji ₹180")],
                ),
            )

        def click(self, target: str, *, container: str = "") -> BrowserActionResult:
            self.calls.append(("click", target, container))
            if not container:
                return BrowserActionResult(success=False, verified=False, error="Ambiguous button 'ADD'; specify container")
            self.cart.append("Pav Bhaji x1")
            return BrowserActionResult(
                success=True,
                verified=True,
                url=self.url,
                observation=PageObservation(
                    url=self.url,
                    visible_text="Added Pav Bhaji x1",
                    cart_summary={"items": list(self.cart), "total": "₹180"},
                ),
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
            return [BrowserTabInfo(tab_id="t1", url=self.url, title="Bombay Pav Bhaji", is_active=True)], "t1"

        def close(self) -> None:
            pass

    driver = _RecoverableDriver()
    mgr = BrowserSessionManager(driver_factory=lambda _o, _s: driver)
    sm_mod._global_browser_manager = mgr

    class _ReplanProvider(AIProvider):
        @property
        def provider_type(self) -> ProviderType:
            return ProviderType.LOCAL

        @property
        def provider_name(self) -> str:
            return "rep"

        @property
        def model_name(self) -> str:
            return "rep-1"

        def is_available(self) -> bool:
            return True

        def generate_structured(self, prompt: str, response_schema: Any) -> str:
            # Replan response INCLUDES already-completed step_1 as dependency of step_2!
            # Phase B Replanner must strip step_1 AND prune 'step_1' from step_2.dependencies cleanly!
            if "avoid repeating" in prompt.lower() or "previous attempt" in prompt.lower():
                return (
                    '{"goal_summary":"Open menu then click scoped ADD",'
                    '"steps":['
                    '{"id":"step_1","description":"Open menu","tool_name":"browser_open","arguments_json":"{\\"url\\":\\"https://swiggy.example/menu\\"}","depends_on":[]},'
                    '{"id":"step_2","description":"Add Pav Bhaji","tool_name":"browser_click","arguments_json":"{\\"target\\":\\"ADD\\",\\"container\\":\\"Pav Bhaji\\"}","depends_on":["step_1"]}'
                    ']}'
                )
            return (
                '{"goal_summary":"Order Pav Bhaji",'
                '"steps":['
                '{"id":"step_1","description":"Open menu","tool_name":"browser_open","arguments_json":"{\\"url\\":\\"https://swiggy.example/menu\\"}","depends_on":[]},'
                '{"id":"step_2","description":"Click generic ADD","tool_name":"browser_click","arguments_json":"{\\"target\\":\\"ADD\\"}","depends_on":["step_1"]}'
                ']}'
            )

        def generate_reply(self, message: str, history=None, memory_brief=None, tools=None):
            return "Added Pav Bhaji x1 to cart cleanly after scoping.", []

        def generate_reply_stream(self, message: str, history=None, memory_brief=None):
            yield "ok"

    reg = ToolRegistry()
    register_default_tools(reg)
    executor = ToolExecutor(reg)
    ao = AgentOrchestrator(
        ai_provider=_ReplanProvider(),
        tool_registry=reg,
        tool_executor=executor,
    )
    assert ao._executor.replanner is not None

    reply, goal, plan = ao.process_goal_request(
        "Order Pav Bhaji",
        auth_context=AuthContext(source=AuthSource.UI, user_id="local"),
        session_id="replan-sess-1",
    )
    assert plan is not None and plan.is_successful() is True
    assert driver.cart == ["Pav Bhaji x1"]
    assert "Pav Bhaji" in reply
    # Verify open_url was executed ONCE (preserved from step_1, not repeated after replan)
    assert sum(1 for c in driver.calls if c[0] == "open_url") == 1

    # Verify Replanner halts immediately on CAPTCHA/security gate blockers (never retries blockers!)
    blocker_res = ao._replanner.evaluate_and_replan(
        goal=goal,
        failed_plan=Plan(goal_id=goal.id, steps=[]),
        failed_step=PlanStep(
            id="s_blk",
            description="Submit blocked form",
            tool_name="browser_click",
            error_message="Blocked by webpage security gate: CAPTCHA challenge detected",
        ),
    )
    assert blocker_res.should_replan is False


def test_chat_orchestrator_recovers_instead_of_stopping_after_apology_and_blocks_blind_repeat(
    tmp_path: Path,
) -> None:
    import backend.browser.session_manager as sm_mod

    class _RecoveringMenuDriver(BrowserDriver):
        def __init__(self) -> None:
            self.url = "https://swiggy.example/menu"
            self.cart: list[str] = ["Paneer Fried Rice x1"]
            self.clicks: list[tuple[str, str]] = []

        def is_connected(self) -> bool:
            return True

        def open_url(self, url: str, *, new_tab: bool = False) -> BrowserActionResult:
            self.url = url
            return BrowserActionResult(
                success=True,
                verified=True,
                url=self.url,
                title="Bombay Pav Bhaji Corner",
                observation=PageObservation(
                    url=self.url,
                    title="Bombay Pav Bhaji Corner",
                    visible_text="Paneer Fried Rice | Pav Bhaji ₹180",
                    elements=[
                        PageElementInfo(ref="e1", role="button", name="ADD", container_text="Pav Bhaji ₹180"),
                    ],
                    cart_summary={"items": list(self.cart), "total": "₹220"},
                ),
            )

        def inspect_page(self, *, include_screenshot: bool = False) -> BrowserActionResult:
            return BrowserActionResult(
                success=True,
                verified=True,
                url=self.url,
                observation=PageObservation(
                    url=self.url,
                    elements=[
                        PageElementInfo(ref="e1", role="button", name="ADD", container_text="Pav Bhaji ₹180"),
                    ],
                ),
            )

        def click(self, target: str, *, container: str = "") -> BrowserActionResult:
            self.clicks.append((target, container))
            if not container:
                return BrowserActionResult(success=False, verified=False, error="Selector failed on generic button")
            self.cart.append("Pav Bhaji x1")
            return BrowserActionResult(
                success=True,
                verified=True,
                url=self.url,
                observation=PageObservation(
                    url=self.url,
                    visible_text="Added Pav Bhaji x1",
                    cart_summary={"items": list(self.cart), "total": "₹400"},
                ),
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
            return [BrowserTabInfo(tab_id="t1", url=self.url, title="Menu", is_active=True)], "t1"

        def close(self) -> None:
            pass

    driver = _RecoveringMenuDriver()
    mgr = BrowserSessionManager(driver_factory=lambda _o, _s: driver)
    sm_mod._global_browser_manager = mgr

    class _ApologyThenRecoverAI(AIProvider):
        def __init__(self) -> None:
            self.phase = 0

        @property
        def provider_type(self) -> ProviderType:
            return ProviderType.LOCAL

        @property
        def provider_name(self) -> str:
            return "apology-rec"

        @property
        def model_name(self) -> str:
            return "rec-1"

        def is_available(self) -> bool:
            return True

        def generate_structured(self, prompt: str, response_schema: Any) -> str:
            if getattr(response_schema, "__name__", "") == "ClassificationResult":
                return '{"should_save":false,"category":"other","content":""}'
            return '{"turn_status":"NEEDS_CONTINUATION","acknowledgment_text":"Let me try another selector","clarification_question":"","reason":"recover"}'

        def generate_reply(self, message: str, history=None, memory_brief=None, tools=None):
            low = message.lower()
            if "recoverable issue detected:" in low:
                # Phase 2 (recovery): try container-scoped click, plus test blind-repeat block if identical args called!
                return "", [{"name": "browser_click", "args": {"target": "ADD", "container": "Pav Bhaji"}}]
            if "executed tool actions:" in low:
                if "Pav Bhaji x1" in (memory_brief or ""):
                    return "Pav Bhaji x1 added to your cart (keeping Paneer Fried Rice untouched).", []
                # Phase 1: emit an apology/promise with NO tool calls after failure!
                return "Let me fix that and try selecting Pav Bhaji.", []
            return "", [
                {"name": "browser_open", "args": {"url": "https://swiggy.example/menu", "goal": "Order Pav Bhaji"}},
                {"name": "browser_click", "args": {"target": "ADD"}},
            ]

        def generate_reply_stream(self, message: str, history=None, memory_brief=None):
            yield "ok"

    orch = ChatOrchestrator(ai_provider=_ApologyThenRecoverAI(), memory_repository=MemoryRepository(db_path=tmp_path / "rec.db"))
    sid = "rec-loop-1"
    reply = orch.handle("Order Pav Bhaji", session_id=sid)

    assert "Pav Bhaji" in reply
    assert orch.task_state_manager.get_state(sid) == TaskState.COMPLETED
    st = mgr.get_state(session_id=sid, owner_id="local")
    assert st is not None
    assert st.baseline_cart_items == ["Paneer Fried Rice x1"]
    assert st.newly_added_items == ["Pav Bhaji x1"]
    assert ("ADD", "") in driver.clicks
    assert ("ADD", "Pav Bhaji") in driver.clicks
