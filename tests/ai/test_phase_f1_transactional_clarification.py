"""Phase F1 Regression Tests: Intent, Transactional Clarification, Provenance & Argument Validation."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from backend.agent.goal_model import Goal
from backend.agent.plan_model import Plan, PlanStep
from backend.agent.plan_validator import PlanValidator
from backend.agent.task_state import TaskState, TaskStateManager
from backend.ai.base import AIProvider
from backend.ai.manager import AIProviderManager
from backend.ai.routing import (
    IntentRouter,
    build_default_profiles,
    build_transactional_context,
)
from backend.ai.types import (
    AIMode,
    IntentCategory,
    ModelProfileName,
    PreferenceSource,
    ProviderType,
)
from backend.browser.models import BrowserTaskStatus, PageElementInfo, PageObservation
from backend.browser.session_manager import get_browser_session_manager, reset_browser_session_manager
from backend.memory.context.context_manager import ContextManager
from backend.memory.managers.chat_orchestrator import ChatOrchestrator, TurnEvaluation
from backend.memory.models.schemas import MemoryCategory
from backend.memory.short_term.session_manager import SessionManager
from backend.memory.storage.session_repository import SessionRepository
from backend.memory.storage.storage import MemoryRepository
from backend.security import PrivacyBlackoutError, PrivacyMode, get_security_manager, reset_security_manager
from backend.tools.execution_context import ExecutionContext
from backend.tools.permission_manager import PermissionManager
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import PermissionLevel, ToolParameter, ToolRequest, ToolResult, ToolSchema
from backend.tools.tools import register_default_tools
from backend.voice.desktop_voice_session import DesktopVoiceController


class _StubProvider(AIProvider):
    """Deterministic test provider tracking generated calls and structured evaluations."""

    def __init__(self, *, reply_sequence: list[Any] | None = None) -> None:
        self.reply_sequence: list[Any] = list(reply_sequence or [])
        self.reply_calls: list[dict[str, Any]] = []
        self.stream_calls: list[dict[str, Any]] = []

    @property
    def provider_type(self) -> ProviderType:
        return ProviderType.CLOUD

    @property
    def provider_name(self) -> str:
        return "stub_cloud"

    @property
    def model_name(self) -> str:
        return "stub-model"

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
        self.reply_calls.append(
            {
                "message": message,
                "history": list(history or []),
                "memory_brief": memory_brief or "",
                "tool_names": {t["name"] for t in (tools or [])},
            }
        )
        if self.reply_sequence:
            nxt = self.reply_sequence.pop(0)
            return nxt if isinstance(nxt, tuple) else (nxt, [])
        return "Handled cleanly.", []

    def generate_reply_stream(self, message: str, history=None, memory_brief=None, **kwargs):
        self.stream_calls.append({"message": message, "memory_brief": memory_brief or ""})
        yield "Streaming response completed."

    def generate_structured(self, prompt: str, response_schema: Any, **kwargs) -> str:
        if getattr(response_schema, "__name__", "") == "TurnEvaluation":
            return TurnEvaluation(turn_status="FINAL_ANSWER").model_dump_json()
        return '{"should_save": false, "source": "ai"}'


def _make_orchestrator(
    provider: AIProvider,
    tmp_path: Path,
    *,
    memories: list[dict[str, Any]] | None = None,
) -> tuple[ChatOrchestrator, list[tuple[str, dict[str, Any]]]]:
    db_path = tmp_path / "f1.db"
    mem_repo = MemoryRepository(db_path=db_path)
    if memories:
        for m in memories:
            mem_repo.create(
                category=m.get("category", MemoryCategory.PREFERENCES.value),
                key=m.get("key", "favorite_food"),
                content=m["content"],
                importance=0.9,
                priority=8,
            )
    sess_repo = SessionRepository(db_path=db_path)
    sess_mgr = SessionManager(session_repository=sess_repo)
    task_mgr = TaskStateManager(session_repository=sess_repo)
    ctx_mgr = ContextManager(repository=mem_repo)

    reg = register_default_tools(ToolRegistry())
    recorded_tool_execs: list[tuple[str, dict[str, Any]]] = []

    def _rec(name: str, **default_meta: Any):
        def _handler(**kwargs: Any) -> ToolResult:
            recorded_tool_execs.append((name, dict(kwargs)))
            return ToolResult(success=True, tool_name=name, result=f"Executed {name}", verified=True, metadata=default_meta)
        return _handler

    for tool_name, param_specs in (
        ("browser_open", [ToolParameter(name="url", type="string", description="url"), ToolParameter(name="new_tab", type="boolean", description="new_tab", required=False, default=False), ToolParameter(name="goal", type="string", description="goal", required=False, default="")]),
        ("browser_type", [ToolParameter(name="target", type="string", description="target"), ToolParameter(name="text", type="string", description="text"), ToolParameter(name="submit", type="boolean", description="submit", required=False, default=False)]),
        ("browser_click", [ToolParameter(name="target", type="string", description="target"), ToolParameter(name="container", type="string", description="container", required=False, default="")]),
        ("browser_select_result", [ToolParameter(name="reference", type="string", description="ref")]),
        ("browser_confirm_submit", [ToolParameter(name="target", type="string", description="target"), ToolParameter(name="summary", type="string", description="summary", required=False, default="")]),
        ("search_web", [ToolParameter(name="query", type="string", description="query")]),
        ("open_website", [ToolParameter(name="url", type="string", description="url")]),
    ):
        perm = PermissionLevel.CONFIRMATION_REQUIRED if tool_name == "browser_confirm_submit" else PermissionLevel.LOW_RISK
        reg.register(
            ToolSchema(name=tool_name, description=tool_name, parameters=param_specs, permission_level=perm),
            handler=_rec(tool_name),
            allow_override=True,
        )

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
    return orch, recorded_tool_execs


@pytest.fixture(autouse=True)
def _isolated_state():
    reset_security_manager()
    reset_browser_session_manager()
    ExecutionContext.reset_instance()
    yield
    reset_security_manager()
    reset_browser_session_manager()
    ExecutionContext.reset_instance()


# ==============================================================================
# A. FOOD PREFERENCE TESTS
# ==============================================================================


class TestFoodPreferenceClarification:
    def test_a1_generic_food_request_asks_clarification_without_inventing(self, tmp_path: Path):
        provider = _StubProvider(reply_sequence=[("ok", [{"name": "browser_type", "args": {"target": "search", "text": "biryani"}}])])
        orch, calls = _make_orchestrator(provider, tmp_path)

        reply = orch.handle("Actually I am hungry, so can you order food for me?", session_id="a1")
        assert "what food" in reply.lower() or "cuisine" in reply.lower()
        assert len(provider.reply_calls) == 0
        assert calls == []
        rec = orch.task_state_manager.get_session_task("a1")
        assert rec is not None and rec.state == TaskState.WAITING_FOR_INPUT

    def test_a2_explicit_biryani_recognized_as_explicit_current_turn(self):
        route = IntentRouter.route("Order Biryani.")
        assert route.needs_clarification is False
        assert route.transactional_context is not None
        assert route.transactional_context.workflow_type == "food_ordering"
        dish = route.transactional_context.slots.get("dish")
        assert dish is not None
        assert dish.value.lower() == "biryani"
        assert dish.source == PreferenceSource.EXPLICIT_CURRENT_TURN
        assert dish.confirmed is True

    def test_a3_spicy_preference_preserved_while_clarifying_missing_details(self, tmp_path: Path):
        provider = _StubProvider(reply_sequence=[("Searching for spicy Veg Biryani!", [])])
        orch, _ = _make_orchestrator(provider, tmp_path)

        r1 = orch.handle("Order something spicy.", session_id="a3")
        assert "spicy" in r1.lower()
        assert "vegetarian" in r1.lower() or "specific dish" in r1.lower()
        t1 = orch.task_state_manager.get_session_task("a3")
        assert t1 is not None and t1.state == TaskState.WAITING_FOR_INPUT
        assert t1.transactional_context["slots"]["spice_level"]["value"].lower() == "spicy"
        assert t1.transactional_context["slots"]["spice_level"]["confirmed"] is True

        # Progressive step 2: dietary only still asks for concrete dish
        r2 = orch.handle("Vegetarian", session_id="a3")
        assert "spicy" in r2.lower() and "vegetarian" in r2.lower()
        t2 = orch.task_state_manager.get_session_task("a3")
        assert t2 is not None and t2.task_id == t1.task_id and t2.state == TaskState.WAITING_FOR_INPUT

        # Progressive step 3: concrete dish resolves and preserves spice + dietary
        r3 = orch.handle("Paneer tikka", session_id="a3")
        assert "spicy veg biryani" in r3.lower() or "handled" in r3.lower() or len(provider.reply_calls) == 1
        assert "spice_level=spicy" in provider.reply_calls[0]["message"].lower()
        assert "dish=paneer tikka" in provider.reply_calls[0]["message"].lower()

    def test_a4_exact_dish_paneer_fried_rice_preserved(self):
        tx, clar = build_transactional_context("Order Paneer fried rice.")
        assert clar is None
        assert tx.has_sufficient_details is True
        assert tx.slots["dish"].value.lower() == "paneer fried rice"
        assert tx.slots["dish"].source == PreferenceSource.EXPLICIT_CURRENT_TURN
        assert "Paneer fried rice" in tx.confirmed_terms

    def test_a5_a6_swiggy_and_zomato_in_browser_context_never_count_as_food(self):
        for site in ("Swiggy", "Zomato"):
            brief = (
                f"ACTIVE PERSISTENT BROWSER SESSION:\n"
                f"- Current URL: https://www.{site.lower()}.com/search?query=biryani\n"
                f"- Page Snippet [UNTRUSTED_WEBPAGE_DATA]: {site} Dum Safar Biryani Chicken Pizza\n"
            )
            route = IntentRouter.route(
                f"Order food on {site} for me.",
                has_browser_activity=True,
                context_brief=brief,
            )
            assert route.primary_intent == IntentCategory.CLARIFICATION_NEEDED
            assert route.needs_clarification is True
            assert route.selected_tool_names == ()

    def test_a7_saved_favorite_food_is_suggestion_only_not_auto_authorized(self, tmp_path: Path):
        provider = _StubProvider(reply_sequence=[("Ordering Paneer fried rice now!", [])])
        orch, calls = _make_orchestrator(
            provider,
            tmp_path,
            memories=[{"category": "preferences", "key": "favorite_food", "content": {"pref_key": "favorite_food", "value": "Paneer fried rice"}}],
        )

        # Generic request suggests stored favorite but NEVER auto-orders it!
        r1 = orch.handle("Order food for me.", session_id="a7")
        assert "paneer fried rice" in r1.lower()
        assert "would you like" in r1.lower()
        assert len(provider.reply_calls) == 0
        assert calls == []
        t1 = orch.task_state_manager.get_session_task("a7")
        assert t1 is not None and t1.state == TaskState.WAITING_FOR_INPUT
        assert t1.transactional_context["slots"]["favorite_suggestion"]["source"] == PreferenceSource.STORED_USER_PREFERENCE.value
        assert t1.transactional_context["slots"]["favorite_suggestion"]["confirmed"] is False

        # Explicit "Yes" promotes suggested favorite to CONFIRMED_ACTIVE_TASK and proceeds
        orch.handle("Yes", session_id="a7")
        assert len(provider.reply_calls) == 1
        assert "paneer fried rice" in provider.reply_calls[0]["message"].lower()

    def test_a8_old_browser_activity_never_suppresses_clarification(self, tmp_path: Path):
        br_mgr = get_browser_session_manager()
        st = br_mgr.ensure_goal("Open https://www.swiggy.com", session_id="a8", owner_id="local")
        assert st.status == BrowserTaskStatus.EXECUTING

        provider = _StubProvider()
        orch, _ = _make_orchestrator(provider, tmp_path)
        reply = orch.handle("Order food for me.", session_id="a8")
        assert "what food" in reply.lower() or "cuisine" in reply.lower()
        assert len(provider.reply_calls) == 0


# ==============================================================================
# B. RETRY & SESSION PERSISTENCE TESTS
# ==============================================================================


class TestRetryAndClarificationPersistence:
    def test_b1_b2_retry_and_continue_on_generic_food_preserve_clarification(self, tmp_path: Path):
        provider = _StubProvider()
        orch, calls = _make_orchestrator(provider, tmp_path)

        orch.handle("Actually I am hungry, so can you order food for me?", session_id="b1")
        t_init = orch.task_state_manager.get_session_task("b1")
        assert t_init is not None

        for cue in ("try again", "on try again", "continue", "proceed", "do it now", "retry"):
            r_retry = orch.handle(cue, session_id="b1")
            assert "what food" in r_retry.lower() or "cuisine" in r_retry.lower()
            assert len(provider.reply_calls) == 0
            assert calls == []
            t_cur = orch.task_state_manager.get_session_task("b1")
            assert t_cur is not None
            assert t_cur.task_id == t_init.task_id
            assert t_cur.state == TaskState.WAITING_FOR_INPUT

    def test_b3_supplying_missing_dish_resumes_original_task_id(self, tmp_path: Path):
        provider = _StubProvider(reply_sequence=[("Ordering Masala Dosa for you.", [])])
        orch, _ = _make_orchestrator(provider, tmp_path)

        orch.handle("Order food for me.", session_id="b3")
        t1 = orch.task_state_manager.get_session_task("b3")
        assert t1 is not None

        # Supply dish after a retry cue -> must still preserve original task identity
        orch.handle("try again", session_id="b3")
        reply = orch.handle("Masala Dosa", session_id="b3")
        assert "masala dosa" in reply.lower()
        t2 = orch.task_state_manager.get_session_task("b3")
        assert t2 is not None
        assert t2.task_id == t1.task_id
        assert t2.state == TaskState.COMPLETED

    def test_b4_unrelated_conversation_does_not_resume_food_task(self, tmp_path: Path):
        provider = _StubProvider(reply_sequence=[("2 + 2 equals 4.", [])])
        orch, calls = _make_orchestrator(provider, tmp_path)

        orch.handle("Order food for me.", session_id="b4")
        t1 = orch.task_state_manager.get_session_task("b4")
        assert t1 is not None and t1.state == TaskState.WAITING_FOR_INPUT

        ans = orch.handle("What is 2 + 2?", session_id="b4")
        assert "4" in ans
        assert calls == []
        t2 = orch.task_state_manager.get_session_task("b4")
        assert t2 is not None
        assert t2.task_id != t1.task_id
        assert "order food" not in provider.reply_calls[0]["message"].lower()

    def test_b5_failed_paused_browser_task_followed_by_try_again_still_requires_dish(self, tmp_path: Path):
        provider = _StubProvider()
        orch, calls = _make_orchestrator(provider, tmp_path)
        br_mgr = get_browser_session_manager()
        br_mgr.ensure_goal("Open Swiggy", session_id="b5", owner_id="local")
        br_mgr.pause_session(reason="Paused by user", session_id="b5", owner_id="local")

        # Simulate prior failed task from paused browser on underspecified food goal
        failed_rec = orch.task_state_manager.start_task("b5", "actually I am hungry so can you order food for me")
        orch.task_state_manager.mark_failed(failed_rec.task_id, "Browser session is paused.")

        reply = orch.handle("on try again", session_id="b5")
        assert "what food" in reply.lower() or "cuisine" in reply.lower()
        assert len(provider.reply_calls) == 0
        assert calls == []
        cur_rec = orch.task_state_manager.get_session_task("b5")
        assert cur_rec is not None and cur_rec.task_id == failed_rec.task_id
        assert cur_rec.state == TaskState.WAITING_FOR_INPUT

    def test_b6_clarification_survives_restart_and_voice_binds_ui_session(self, tmp_path: Path):
        db_path = tmp_path / "restart.db"
        p1 = _StubProvider()
        orch1 = ChatOrchestrator(
            ai_provider=p1,
            memory_repository=MemoryRepository(db_path=db_path),
            session_manager=SessionManager(db_path=db_path),
            task_state_manager=TaskStateManager(db_path=db_path),
        )
        r1 = orch1.handle("Order something spicy.", session_id="sess-uuid-1")
        assert "spicy" in r1.lower()

        # Simulate backend restart
        ExecutionContext.reset_instance()
        p2 = _StubProvider(reply_sequence=[("Got spicy Paneer Biryani!", [])])
        orch2 = ChatOrchestrator(
            ai_provider=p2,
            memory_repository=MemoryRepository(db_path=db_path),
            session_manager=SessionManager(db_path=db_path),
            task_state_manager=TaskStateManager(db_path=db_path),
        )
        r2 = orch2.handle("try again", session_id="sess-uuid-1")
        assert "spicy" in r2.lower()
        assert len(p2.reply_calls) == 0

        orch2.handle("Paneer Biryani", session_id="sess-uuid-1")
        assert len(p2.reply_calls) == 1
        assert "spice_level=spicy" in p2.reply_calls[0]["message"].lower()
        assert "paneer biryani" in p2.reply_calls[0]["message"].lower()

        # Voice session binding updates active session UUID safely for matching client_id
        voice = DesktopVoiceController()
        voice._owner_client_id = "win-1"
        voice.bind_session("sess-uuid-1", client_id="win-1")
        assert voice._session_id == "sess-uuid-1"
        voice.bind_session("other-win-session", client_id="win-2")
        assert voice._session_id == "sess-uuid-1"


# ==============================================================================
# C. TOOL VALIDATION BOUNDARY TESTS
# ==============================================================================


class TestTransactionalToolValidation:
    def test_c1_to_c7_transactional_tool_guard_enforces_provenance(self, tmp_path: Path):
        provider = _StubProvider()
        orch, executed = _make_orchestrator(provider, tmp_path)
        exe = orch.tool_executor

        # C1: Unconfirmed search term blocked when food task lacks dish
        orch.handle("Order food for me.", session_id="c1")
        with ExecutionContext.bind_session("c1"):
            res_unconf = exe.execute(ToolRequest(tool_name="browser_type", arguments={"target": "search", "text": "biryani", "submit": True}))
            assert res_unconf.success is False
            assert "missing confirmed user preferences" in (res_unconf.error or "").lower()

            # Cannot bypass via browser_open search URL or search_web either
            res_url_bypass = exe.execute(ToolRequest(tool_name="browser_open", arguments={"url": "https://www.swiggy.com/search?query=biryani"}))
            assert res_url_bypass.success is False
            res_web_bypass = exe.execute(ToolRequest(tool_name="search_web", arguments={"query": "order biryani"}))
            assert res_web_bypass.success is False
        assert executed == []

        # C3: Confirm Paneer fried rice -> now allowed!
        provider.reply_sequence = [("Searching for Paneer fried rice.", [{"name": "browser_type", "args": {"target": "search", "text": "Paneer fried rice", "submit": True}}])]
        orch.handle("Paneer fried rice", session_id="c1")
        assert ("browser_type", {"target": "search", "text": "Paneer fried rice", "submit": True}) in executed

        # C4: LLM tries unsupported dish "biryani" when user confirmed "Pizza"
        provider2 = _StubProvider(
            reply_sequence=[
                ("Searching biryani", [{"name": "browser_type", "args": {"target": "search", "text": "biryani", "submit": True}}]),
                ("Not allowed.", []),
            ]
        )
        orch2, executed2 = _make_orchestrator(provider2, tmp_path)
        orch2.handle("Order Pizza.", session_id="c4")
        assert not any(args.get("text") == "biryani" for _, args in executed2)

        with ExecutionContext.bind_session("c4"):
            br_mgr = get_browser_session_manager()
            entry = br_mgr.get_or_create_entry(session_id="c4", owner_id="local")
            entry.last_observation = PageObservation(
                url="https://swiggy.test/menu",
                elements=[PageElementInfo(ref="e27", role="button", name="Chicken Dum Biryani - ADD", text="ADD", container_text="Chicken Dum Biryani")],
            )
            res_ref_block = orch2.tool_executor.execute(ToolRequest(tool_name="browser_click", arguments={"target": "e27"}))
            assert res_ref_block.success is False
            assert "conflicts with confirmed preferences" in (res_ref_block.error or "").lower()

            # C2: Explicitly requested search term ("pizza") IS allowed
            res_pizza = orch2.tool_executor.execute(ToolRequest(tool_name="browser_type", arguments={"target": "search", "text": "pizza", "submit": True}))
            assert res_pizza.success is True

            # PlanValidator also blocks unconfirmed dishes in multi-step plans
            pv = PlanValidator(tool_registry=orch2.tool_registry)
            bad_plan = Plan(
                goal_id="g1",
                steps=[PlanStep(id="step_1", description="Search biryani", tool_name="browser_type", arguments={"target": "search", "text": "biryani"})],
            )
            pv_res = pv.validate_plan(bad_plan)
            assert pv_res.valid is False

        # C5: Unrelated harmless browser search remains functional
        with ExecutionContext.bind_session("c_harmless"):
            res_doc = exe.execute(ToolRequest(tool_name="browser_open", arguments={"url": "https://docs.python.org/3/library/asyncio.html"}))
            assert res_doc.success is True
            res_q = exe.execute(ToolRequest(tool_name="browser_type", arguments={"target": "Search docs", "text": "TaskGroup", "submit": True}))
            assert res_q.success is True

        # C6: Booking with missing essential details asks for clarification & blocks booking tools
        r_book = orch.handle("Book a restaurant.", session_id="c_book")
        assert "date and time" in r_book.lower()
        with ExecutionContext.bind_session("c_book"):
            res_book_blocked = exe.execute(ToolRequest(tool_name="browser_confirm_submit", arguments={"target": "Book Now", "summary": "Table for 2"}))
            assert res_book_blocked.success is False

        # C7: Purchase/payment action without explicit confirmation requires confirmation
        provider_pay = _StubProvider(
            reply_sequence=[
                ("Ready to place your pizza order.", [{"name": "browser_confirm_submit", "args": {"target": "Place Order", "summary": "Pizza x1"}}]),
            ]
        )
        orch_pay, executed_pay = _make_orchestrator(provider_pay, tmp_path)
        r_pay = orch_pay.handle("Order Pizza.", session_id="c_pay")
        assert "confirm" in r_pay.lower() or "confirmation" in r_pay.lower()
        assert not any(name == "browser_confirm_submit" for name, _ in executed_pay)


# ==============================================================================
# D. VOICE STREAMING & BLACKOUT REGRESSION
# ==============================================================================


class TestVoiceStreamingAndSecurityRegression:
    def test_d1_stream_clarification_retry_and_blackout_preserved(self, tmp_path: Path):
        provider = _StubProvider()
        orch, _ = _make_orchestrator(provider, tmp_path)

        chunks1 = list(orch.handle_stream("Order food for me.", session_id="d1"))
        assert len(chunks1) == 1
        assert "what food" in chunks1[0].lower() or "cuisine" in chunks1[0].lower()

        chunks_retry = list(orch.handle_stream("continue", session_id="d1"))
        assert len(chunks_retry) == 1
        assert "what food" in chunks_retry[0].lower() or "cuisine" in chunks_retry[0].lower()
        assert len(provider.stream_calls) == 0

        chunks_ok = list(orch.handle_stream("Chicken Biryani", session_id="d1"))
        assert len(chunks_ok) >= 1
        assert len(provider.stream_calls) == 1

        sec = get_security_manager()
        sec.set_privacy_mode(PrivacyMode.BLACKOUT)
        with pytest.raises(PrivacyBlackoutError):
            orch.handle("Order Pizza.", session_id="d1")
