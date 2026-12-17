"""End-to-end ordering workflow tests covering food ordering, e-commerce, and restaurant booking."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from backend.agent.goal_model import Goal
from backend.agent.planner import Planner
from backend.agent.task_state import TaskState, TaskStateManager
from backend.ai.base import AIProvider
from backend.ai.routing import IntentRouter, build_transactional_context
from backend.ai.types import PreferenceSource, ProviderType
from backend.browser.backend_adapter import BrowserActionResult, BrowserDriver
from backend.browser.models import (
    BrowserTabInfo,
    BrowserTaskStatus,
    PageElementInfo,
    PageObservation,
    SearchResultItem,
)
from backend.browser.session_manager import (
    BrowserSessionManager,
    reset_browser_session_manager,
)
from backend.memory.context.context_manager import ContextManager
from backend.memory.managers.chat_orchestrator import ChatOrchestrator, TurnEvaluation
from backend.memory.short_term.session_manager import SessionManager
from backend.memory.storage.session_repository import SessionRepository
from backend.memory.storage.storage import MemoryRepository
from backend.security import reset_security_manager
from backend.tools.execution_context import ExecutionContext
from backend.tools.permission_manager import PermissionManager
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import ToolRequest
from backend.tools.tools import register_default_tools


class _UniversalOrderingDriver(BrowserDriver):
    """Stateful in-process driver simulating Swiggy food ordering and Flipkart/Amazon shopping."""

    def __init__(self, *, pre_existing_cart: list[str] | None = None) -> None:
        self.connected = True
        self.url = "https://www.swiggy.com/"
        self.title = "Swiggy"
        self.cart: list[str] = list(pre_existing_cart or [])
        self.elements: list[PageElementInfo] = [
            PageElementInfo(ref="e1", role="textbox", name="Search", placeholder="Search for restaurants and food"),
        ]
        self.search_results: list[SearchResultItem] = []
        self.submitted_orders: list[list[str]] = []

    def _obs(self) -> PageObservation:
        return PageObservation(
            url=self.url,
            title=self.title,
            visible_text=f"{self.title} | Cart: {', '.join(self.cart) or 'empty'}",
            elements=list(self.elements),
            search_results=list(self.search_results),
            cart_summary={"items": list(self.cart)} if self.cart else {},
        )

    def _tabs(self) -> list[BrowserTabInfo]:
        return [BrowserTabInfo(tab_id="tab_1", url=self.url, title=self.title, is_active=True)]

    def _res(self, *, success: bool = True, verified: bool = True, msg: str = "", err: str | None = None) -> BrowserActionResult:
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
        if "flipkart" in url:
            self.title = "Flipkart — Online Shopping"
            self.elements = [
                PageElementInfo(ref="e1", role="textbox", name="Search for Products, Brands and More", placeholder="Search for Products"),
            ]
        elif "swiggy" in url and "checkout" in url:
            self.title = "Swiggy Checkout"
            self.elements = [
                PageElementInfo(ref="e1", role="button", name="Place Order", text="Place Order"),
            ]
        elif "swiggy" in url and "dosa" in url:
            self.title = "A2B — Masala Dosa"
            self.search_results = []
            self.elements = [
                PageElementInfo(ref="e1", role="button", name="Add Masala Dosa", text="Add", container_text="Masala Dosa ₹120"),
                PageElementInfo(ref="e2", role="link", name="Proceed to Checkout", text="Proceed to Checkout"),
                PageElementInfo(ref="e3", role="button", name="Place Order", text="Place Order"),
            ]
        else:
            self.title = "Swiggy — Order Food Online"
        return self._res(msg=f"Opened {self.url}")

    def inspect_page(self, *, include_screenshot: bool = False) -> BrowserActionResult:
        return self._res(msg="Inspected page")

    def click(self, target: str) -> BrowserActionResult:
        tlow = target.lower().strip()
        if tlow in ("e1", "add masala dosa", "add", "add to cart") and "checkout" not in self.url:
            if "flipkart" in self.url:
                self.cart.append("Sony WH-1000XM5 Headphones x1")
                return self._res(msg="Added Sony WH-1000XM5 Headphones")
            self.cart.append("Masala Dosa x1")
            return self._res(msg="Added Masala Dosa x1")
        if tlow in ("e10", "a2b masala dosa special"):
            return self.open_url("https://www.swiggy.com/restaurants/a2b-dosa")
        if tlow in ("e2", "proceed to checkout", "checkout"):
            return self.open_url("https://www.swiggy.com/checkout")
        if tlow in ("e3", "place order") or (tlow == "e1" and "checkout" in self.url):
            self.submitted_orders.append(list(self.cart))
            self.url = "https://www.swiggy.com/order-confirmed"
            self.title = "Order Confirmed"
            return self._res(msg="Order placed successfully!")
        return BrowserActionResult(success=False, verified=False, error=f"Target '{target}' not found")

    def type_text(self, target: str, text: str, *, submit: bool = False, clear: bool = True) -> BrowserActionResult:
        q = text.strip().lower()
        if "masala dosa" in q:
            self.url = "https://www.swiggy.com/search?q=masala+dosa"
            self.title = "Search: Masala Dosa"
            self.search_results = [
                SearchResultItem(
                    index=1,
                    title="A2B Masala Dosa Special",
                    url="https://www.swiggy.com/restaurants/a2b-dosa",
                    element_ref="e10",
                    price="₹120",
                )
            ]
            self.elements = [
                PageElementInfo(ref="e10", role="link", name="A2B Masala Dosa Special", text="A2B Masala Dosa Special"),
            ]
            return self._res(msg=f"Searched for {text}")
        if "sony" in q or "headphones" in q:
            self.url = "https://www.flipkart.com/search?q=sony+headphones"
            self.title = "Flipkart — Sony Headphones"
            self.search_results = [
                SearchResultItem(
                    index=1,
                    title="Sony WH-1000XM5 Wireless Headphones",
                    url="https://www.flipkart.com/sony-wh1000xm5",
                    element_ref="e1",
                    price="₹24990",
                )
            ]
            self.elements = [
                PageElementInfo(
                    ref="e1",
                    role="button",
                    name="Add to Cart",
                    text="Add to Cart",
                    container_text="Sony WH-1000XM5 Wireless Headphones ₹24990",
                )
            ]
            return self._res(msg=f"Searched Flipkart for {text}")
        return BrowserActionResult(success=False, verified=False, error="Unmatched search term")

    def select_option(self, target: str, value: str) -> BrowserActionResult:
        return self._res()

    def scroll(self, direction: str = "down", amount: int = 500) -> BrowserActionResult:
        return self._res()

    def go_back(self) -> BrowserActionResult:
        return self._res()

    def switch_tab(self, tab_id_or_index: str | int) -> BrowserActionResult:
        return self._res()

    def close_tab(self, tab_id: str | None = None) -> BrowserActionResult:
        return self._res()

    def wait_for_update(self, *, text: str | None = None, timeout_ms: int = 5000) -> BrowserActionResult:
        return self._res()

    def capture_screenshot(self) -> BrowserActionResult:
        return self._res()

    def list_tabs(self) -> tuple[list[BrowserTabInfo], str | None]:
        return self._tabs(), "tab_1"

    def close(self) -> None:
        self.connected = False


class _ScriptedProvider(AIProvider):
    def __init__(self, script: list[Any] | None = None) -> None:
        self.script = list(script or [])
        self.calls: list[dict[str, Any]] = []

    @property
    def provider_type(self) -> ProviderType:
        return ProviderType.CLOUD

    @property
    def provider_name(self) -> str:
        return "scripted_cloud"

    @property
    def model_name(self) -> str:
        return "scripted-model"

    def is_available(self) -> bool:
        return True

    def generate_reply(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
        memory_brief: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> tuple[str | None, list[dict[str, Any]]]:
        self.calls.append(
            {
                "message": message,
                "history": list(history or []),
                "tool_names": {t["name"] for t in (tools or [])},
            }
        )
        if self.script:
            nxt = self.script.pop(0)
            return nxt if isinstance(nxt, tuple) else (nxt, [])
        return "Done.", []

    def generate_reply_stream(self, message: str, history=None, memory_brief=None, **kwargs):
        yield "Done."

    def generate_structured(self, prompt: str, response_schema: Any, **kwargs) -> str:
        if getattr(response_schema, "__name__", "") == "TurnEvaluation":
            return TurnEvaluation(turn_status="FINAL_ANSWER").model_dump_json()
        return '{"should_save": false, "source": "ai"}'


@pytest.fixture(autouse=True)
def _clean_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import backend.browser.session_manager as sm_mod

    reset_security_manager()
    reset_browser_session_manager()
    ExecutionContext.reset_instance()
    yield
    reset_browser_session_manager()
    reset_security_manager()
    ExecutionContext.reset_instance()


def _setup_orchestrator(tmp_path: Path, provider: AIProvider, *, pre_existing_cart: list[str] | None = None):
    import backend.browser.session_manager as sm_mod

    db_path = tmp_path / "ordering_e2e.db"
    driver = _UniversalOrderingDriver(pre_existing_cart=pre_existing_cart)
    mgr = BrowserSessionManager(driver_factory=lambda o, s: driver, db_path=db_path)
    sm_mod._global_browser_manager = mgr

    mem_repo = MemoryRepository(db_path=db_path)
    sess_repo = SessionRepository(db_path=db_path)
    sess_mgr = SessionManager(session_repository=sess_repo)
    task_mgr = TaskStateManager(session_repository=sess_repo)
    ctx_mgr = ContextManager(repository=mem_repo)
    reg = register_default_tools(ToolRegistry())
    exe = ToolExecutor(registry=reg, permission_manager=PermissionManager())
    orch = ChatOrchestrator(
        ai_provider=provider,
        memory_repository=mem_repo,
        context_manager=ctx_mgr,
        session_manager=sess_mgr,
        tool_registry=reg,
        tool_executor=exe,
        task_state_manager=task_mgr,
    )
    return orch, mgr, driver, exe


class TestTransactionalRoutingCoverage:
    def test_multi_platform_ecommerce_detection_and_clarification(self):
        # Vague e-commerce shopping triggers product clarification
        r_vague = IntentRouter.route("Buy me something on Flipkart")
        assert r_vague.needs_clarification is True
        assert r_vague.transactional_context is not None
        assert r_vague.transactional_context.workflow_type == "ecommerce_shopping"
        assert "product" in r_vague.transactional_context.missing_slots

        # Explicit product on Flipkart or Myntra extracts product & platform
        r_fk = IntentRouter.route("Order Sony headphones on Flipkart under 25000")
        assert r_fk.needs_clarification is False
        assert "browser" in r_fk.relevant_tool_domains
        assert r_fk.transactional_context is not None
        assert r_fk.transactional_context.workflow_type == "ecommerce_shopping"
        assert r_fk.transactional_context.slots["product"].value.lower() == "sony headphones"
        assert r_fk.transactional_context.slots["platform"].value.lower() == "flipkart"
        assert r_fk.transactional_context.slots["budget"].confirmed is True

        # "Shop on Amazon for <product>" must NOT lose product due to generic pattern
        r_amz = IntentRouter.route("Shop on Amazon for wireless mouse")
        assert r_amz.needs_clarification is False
        assert r_amz.transactional_context is not None
        assert r_amz.transactional_context.slots["product"].value.lower() == "wireless mouse"

        # "Buy <product> and checkout" strips checkout suffix cleanly
        r_buy_co = IntentRouter.route("Buy wireless mouse and checkout")
        assert r_buy_co.needs_clarification is False
        assert r_buy_co.transactional_context is not None
        assert r_buy_co.transactional_context.slots["product"].value.lower() == "wireless mouse"

    def test_food_platform_only_not_treated_as_dish(self):
        tx1, prompt1 = build_transactional_context("Order from Swiggy")
        assert tx1.workflow_type == "food_ordering"
        assert tx1.has_sufficient_details is False
        assert prompt1 is not None

    def test_restaurant_booking_captures_all_slots_and_bare_restaurant_followup(self):
        tx_full, clar_full = build_transactional_context(
            "Book a table for 4 at Spice Garden tonight for Italian food in Indiranagar"
        )
        assert tx_full.workflow_type == "restaurant_booking"
        assert clar_full is None
        assert tx_full.has_sufficient_details is True
        assert tx_full.slots["restaurant"].value == "Spice Garden"
        assert tx_full.slots["cuisine"].value.lower() == "italian"
        assert tx_full.slots["date_time"].confirmed is True
        assert tx_full.slots["party_size"].confirmed is True


class TestEndToEndOrderingFlows:
    def test_food_clarification_ignores_platform_and_restaurant_then_orders_with_cart_safety(self, tmp_path: Path):
        provider = _ScriptedProvider(
            script=[
                (
                    None,
                    [
                        {"name": "browser_open", "args": {"url": "https://www.swiggy.com/"}},
                        {"name": "browser_type", "args": {"target": "e1", "text": "Masala Dosa", "submit": True}},
                        {"name": "browser_select_result", "args": {"reference": "1"}},
                        {"name": "browser_click", "args": {"target": "e1"}},
                    ],
                ),
                "Added Masala Dosa to your Swiggy cart (pre-existing Paneer Fried Rice preserved).",
                (None, [{"name": "browser_confirm_submit", "args": {"target": "e3", "summary": "Place order for Masala Dosa"}}]),
            ]
        )
        orch, mgr, driver, _ = _setup_orchestrator(
            tmp_path, provider, pre_existing_cart=["Paneer Fried Rice x1"]
        )

        # Turn 1: generic food ordering -> clarify
        reply1 = orch.handle("Order from Swiggy", session_id="sess1")
        assert "what food" in reply1.lower() or "cuisine" in reply1.lower()
        assert len(provider.calls) == 0

        # Turn 2: replying another delivery brand must NOT be treated as a dish
        reply2 = orch.handle("On Zomato", session_id="sess1")
        assert "what food" in reply2.lower() or "cuisine" in reply2.lower()
        assert len(provider.calls) == 0

        # Turn 3: replying a restaurant without a dish captures restaurant and asks for dish
        reply3 = orch.handle("Paradise restaurant", session_id="sess1")
        assert "dish" in reply3.lower() or "paradise restaurant" in reply3.lower()
        assert len(provider.calls) == 0

        # Turn 4: replying "Actually Masala Dosa" does NOT cancel the clarification task; executes full cart flow
        reply4 = orch.handle("Actually Masala Dosa", session_id="sess1")
        assert "masala dosa" in reply4.lower()
        assert len(provider.calls) == 2  # initial tool request + post-tool summary

        st = mgr.get_state(session_id="sess1", owner_id="local")
        assert st is not None
        assert "Masala Dosa" in st.requested_items
        assert st.baseline_cart_items == ["Paneer Fried Rice x1"]
        assert "Masala Dosa x1" in st.newly_added_items

        # Turn 5: place order -> must stop and ask explicit confirmation first
        reply5 = orch.handle("Checkout and place order", session_id="sess1")
        assert "confirm" in reply5.lower()
        assert driver.submitted_orders == []

        # Turn 6: explicit confirmation completes order
        reply6 = orch.handle("Yes", session_id="sess1")
        assert driver.submitted_orders == [["Paneer Fried Rice x1", "Masala Dosa x1"]], f"reply5={reply5!r}, reply6={reply6!r}"
        assert "confirmed" in reply6.lower() or "placed" in reply6.lower()

    def test_ecommerce_product_mismatch_blocked_while_confirmed_product_succeeds(self, tmp_path: Path):
        provider = _ScriptedProvider(
            script=[
                (
                    None,
                    [
                        {"name": "browser_open", "args": {"url": "https://www.flipkart.com/"}},
                        {"name": "browser_type", "args": {"target": "e1", "text": "Sony headphones", "submit": True}},
                        # Attempt to select an unrelated laptop instead of Sony headphones -> blocked by validator!
                        {"name": "browser_click", "args": {"target": "Add to Cart", "container": "Apple MacBook Air M2 ₹99900"}},
                        # Then click the confirmed Sony headphones card -> succeeds!
                        {"name": "browser_click", "args": {"target": "e1"}},
                    ],
                ),
                "Added Sony WH-1000XM5 Headphones to your Flipkart cart.",
            ]
        )
        orch, mgr, driver, exe = _setup_orchestrator(tmp_path, provider)
        reply = orch.handle("Order Sony headphones on Flipkart", session_id="sess1")
        assert "sony" in reply.lower()
        assert "Sony WH-1000XM5 Headphones x1" in driver.cart
        st = mgr.get_state(session_id="sess1", owner_id="local")
        assert st is not None
        assert "Sony headphones" in st.requested_items

        # Direct validation check confirms unrelated product click was rejected
        with ExecutionContext.bind_session("sess1"):
            res_bad = exe.execute(
                ToolRequest(
                    tool_name="browser_click",
                    arguments={"target": "Add to Cart", "container": "Logitech K380 Bluetooth Keyboard ₹2499"},
                )
            )
            assert res_bad.success is False
            assert "blocked" in (res_bad.error or "").lower()

    def test_retry_never_bypasses_ecommerce_clarification_and_mismatched_cart_checkout_blocks(self, tmp_path: Path):
        provider = _ScriptedProvider(
            script=[
                (
                    None,
                    [
                        {"name": "browser_open", "args": {"url": "https://www.amazon.in/"}},
                        {"name": "browser_type", "args": {"target": "e1", "text": "Sony headphones", "submit": True}},
                    ],
                ),
                "Found Sony headphones on Amazon.",
            ]
        )
        orch, mgr, driver, exe = _setup_orchestrator(
            tmp_path, provider, pre_existing_cart=["Paneer Fried Rice x1"]
        )

        # Turn 1: vague request asks for product
        q1 = orch.handle("Order something on Amazon", session_id="sess1")
        assert "product" in q1.lower()
        assert len(provider.calls) == 0

        # Turn 2: generic "try again" MUST NOT guess a product
        q2 = orch.handle("try again", session_id="sess1")
        assert "product" in q2.lower()
        assert len(provider.calls) == 0

        # Turn 3: supplying product executes search
        r3 = orch.handle("Sony headphones", session_id="sess1")
        assert "sony" in r3.lower()
        assert len(provider.calls) == 2

        # Submitting checkout while cart only has pre-existing Paneer Fried Rice and NOT Sony headphones is blocked
        with ExecutionContext.bind_session("sess1"):
            res_sub = exe.execute(
                ToolRequest(
                    tool_name="browser_confirm_submit",
                    arguments={"target": "e3", "summary": "Place order"},
                ),
                confirmed=True,
            )
            assert res_sub.success is False
            assert "pre-existing" in (res_sub.error or "").lower()
            assert driver.submitted_orders == []

    def test_restaurant_booking_multi_turn_clarification_completes(self, tmp_path: Path):
        provider = _ScriptedProvider(
            script=["Booked your table at Barbeque Nation for 2 tonight."]
        )
        orch, _, _, _ = _setup_orchestrator(tmp_path, provider)

        r1 = orch.handle("Book a table", session_id="sess1")
        assert "date and time" in r1.lower()
        assert len(provider.calls) == 0

        r2 = orch.handle("Tonight for 2", session_id="sess1")
        assert "cuisine or restaurant" in r2.lower()
        assert len(provider.calls) == 0

        r3 = orch.handle("Barbeque Nation", session_id="sess1")
        assert "barbeque nation" in r3.lower()
        assert len(provider.calls) == 1
        assert "barbeque nation" in provider.calls[0]["message"].lower()


class TestFallbackPlannerOrderingSafety:
    def test_fallback_rule_planner_handles_ordering_and_preserves_amazon_search(self):
        reg = register_default_tools(ToolRegistry())
        planner = Planner(tool_registry=reg)

        # 1. Pure Amazon search preserved for legacy compatibility
        p_search = planner._fallback_rule_planner(Goal(description="Search Amazon for a wireless mouse"))
        assert p_search.steps[0].tool_name == "search_amazon"

        # 2. Missing food preference returns 0 steps (never invents biryani)
        p_missing = planner._fallback_rule_planner(Goal(description="Order food on Swiggy"))
        assert p_missing.steps == []

        # 3. Confirmed food order generates persistent browser plan
        p_food = planner._fallback_rule_planner(Goal(description="Order Paneer Biryani on Swiggy"))
        assert len(p_food.steps) == 2
        assert p_food.steps[0].tool_name == "browser_open"
        assert "swiggy.com" in p_food.steps[0].arguments_json
        assert p_food.steps[1].tool_name == "browser_inspect"

        # 4. Interactive Flipkart purchase generates Flipkart browser plan
        p_fk = planner._fallback_rule_planner(Goal(description="Buy wireless mouse on Flipkart"))
        assert len(p_fk.steps) == 2
        assert p_fk.steps[0].tool_name == "browser_open"
        assert "flipkart.com" in p_fk.steps[0].arguments_json


class TestRawJsonToolRecoveryAndPhraseCleanup:
    def test_complaint_phrase_extracts_clean_dish_not_have_clause(self):
        from backend.browser.session_manager import extract_requested_items_from_text

        msg = "I have asked you to order Paneer Butter what are you doing"
        tx, _ = build_transactional_context(msg)
        assert tx.workflow_type == "food_ordering"
        assert tx.slots["dish"].value == "Paneer Butter"
        assert extract_requested_items_from_text(msg) == ["Paneer Butter"]

    def test_valid_and_truncated_json_tool_text_never_leak_to_chat_or_history(self, tmp_path: Path):
        provider = _ScriptedProvider(
            script=[
                # Turn 1: initial open/search/select via native tool calls
                (
                    None,
                    [
                        {"name": "browser_open", "args": {"url": "https://www.swiggy.com/"}},
                        {"name": "browser_type", "args": {"target": "e1", "text": "Masala Dosa", "submit": True}},
                        {"name": "browser_select_result", "args": {"reference": "1"}},
                    ],
                ),
                # Followup inside loop emits VALID JSON tool call as text instead of native function_calls -> must execute!
                '```json\n[{"tool": "browser_click", "arguments": {"target": "e1"}}]\n```',
                # Next followup emits TRUNCATED JSON tool call as text -> must recover/suppress, never leak JSON!
                '```json\n[\n  {"tool": "browser_click", "arguments": {"target": "ADD", "container":\n]',
                # Recovery call succeeds cleanly
                "Added Masala Dosa to your Swiggy cart.",
            ]
        )
        orch, mgr, driver, _ = _setup_orchestrator(tmp_path, provider)

        # Seed poisoned JSON assistant message in session history to verify history filtering
        orch._session_mgr.add_message(
            "assistant",
            '```json\n[\n  {"tool": "browser_click", "arguments": {"target": "ADD", "container":\n]',
            session_id="sess1",
        )

        reply = orch.handle("Order Masala Dosa on Swiggy", session_id="sess1")
        assert '"tool"' not in reply
        assert "browser_click" not in reply
        assert "masala dosa" in reply.lower()
        assert "Masala Dosa x1" in driver.cart

        # Verify poisoned raw JSON assistant message was filtered before sending history to provider
        assert all(
            '"tool"' not in str(turn.get("content") or "")
            for call in provider.calls
            for turn in call["history"]
        )

        # Verify active managed_profile tab was auto-bound as controlled_tab_id
        st = mgr.get_state(session_id="sess1", owner_id="local")
        assert st is not None
        assert st.controlled_tab_id == st.active_tab_id == "tab_1"
