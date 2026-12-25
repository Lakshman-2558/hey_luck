"""Focused tests for universal web ordering & agent sync backend fixes."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from backend.browser.models import (
    PageElementInfo,
    PageObservation,
    SearchResultItem,
)
from backend.browser.security import detect_gate_or_captcha, is_sensitive_browser_action
from backend.tools.task_verifier import TaskVerifier
from backend.tools.tools.persistent_browser_tools import _format_obs_summary


def test_format_obs_summary_expands_limits_and_prioritizes_action_controls() -> None:
    elements = [
        PageElementInfo(
            ref=f"e{i}",
            role="link",
            name=f"Nav link {i}",
            rect={"x": i * 10, "y": 10, "width": 50, "height": 20},
        )
        for i in range(1, 25)
    ]
    elements.append(
        PageElementInfo(
            ref="e90",
            role="searchbox",
            name="Search for products",
            placeholder="Search",
            rect={"x": 100, "y": 40, "width": 300, "height": 36},
        )
    )
    elements.append(
        PageElementInfo(
            ref="e91",
            role="button",
            name="Add to Cart",
            container_text="Masala Dosa",
            rect={"x": 200, "y": 420, "width": 120, "height": 36},
        )
    )
    for i in range(25, 105):
        elements.append(
            PageElementInfo(
                ref=f"e{i}",
                role="button",
                name=f"Option {i}",
                rect={"x": 50, "y": 500, "width": 80, "height": 30},
            )
        )

    results = [
        SearchResultItem(index=i, title=f"Result {i}", price=f"₹{100 + i}")
        for i in range(1, 18)
    ]
    obs = PageObservation(
        url="https://shop.example/search",
        title="Search",
        visible_text="A" * 3200,
        elements=elements,
        search_results=results,
    )

    summary = _format_obs_summary(obs)
    assert "Interactive Elements (80/" in summary
    assert "15. Result 15" in summary
    assert "16. Result 16" not in summary
    assert "A" * 2500 in summary
    assert "A" * 2600 not in summary

    # Action controls must be ranked ahead of generic buttons and header nav links
    idx_search = summary.index("[e90]")
    idx_add = summary.index("[e91]")
    idx_opt = summary.index("[e25]")
    assert idx_search < idx_opt
    assert idx_add < idx_opt
    assert "[e1]" not in summary or summary.index("[e1]") > idx_add
    assert "in: Masala Dosa" in summary


def test_detect_gate_or_captcha_avoids_false_password_lockouts() -> None:
    # Password input on regular shopping page (not in active modal or auth URL) must NOT block
    blocked, _ = detect_gate_or_captcha(
        visible_text="Search laptops and phones",
        has_password_field=True,
        url="https://shop.example/search?q=laptop",
        password_in_active_modal=False,
    )
    assert blocked is False

    # Password input on dedicated login URL MUST block
    blocked_login, reason_login = detect_gate_or_captcha(
        visible_text="Sign in",
        has_password_field=True,
        url="https://shop.example/login",
        password_in_active_modal=False,
    )
    assert blocked_login is True
    assert "login/password" in reason_login.lower()

    # Password input inside an active modal overlay MUST block
    blocked_modal, _ = detect_gate_or_captcha(
        visible_text="Please sign in",
        has_password_field=True,
        url="https://shop.example/menu",
        password_in_active_modal=True,
    )
    assert blocked_modal is True

    # CAPTCHA iframe MUST always block
    blocked_cap, _ = detect_gate_or_captcha(
        has_captcha_iframe=True,
        url="https://shop.example/search",
    )
    assert blocked_cap is True


def test_verify_browser_cart_addition_preserves_spa_signals() -> None:
    res = TaskVerifier.verify_browser_cart_addition(
        expected_item="Paneer Tikka",
        baseline_items=[],
        current_cart={"signals": ["View Cart • 1 item", "₹240"]},
        prior_cart={},
    )
    assert res.verified is False
    assert "View Cart • 1 item" in res.evidence["spa_cart_signals"]


def test_broadcast_agent_state_sync_maps_executing_and_preserves_mic_state() -> None:
    from backend.api.routes import stream

    fake_ctrl = MagicMock()
    fake_ctrl.get_status.return_value = {
        "active": True,
        "paused": False,
        "mic_capturing": True,
        "wake_word_enabled": True,
        "awake": True,
    }
    captured: list[tuple[str, dict]] = []

    with patch("backend.voice.desktop_voice_session.get_desktop_voice_controller", return_value=fake_ctrl), patch.object(
        stream, "broadcast_event_sync", side_effect=lambda et, payload, **kw: captured.append((et, payload))
    ):
        stream.broadcast_agent_state_sync("EXECUTING", {"tool": "browser_click"})

    assert len(captured) == 1
    evt_type, payload = captured[0]
    assert evt_type == "voice_state"
    assert payload["state"] == "PERFORMING_TASK"
    assert payload["details"]["mic_capturing"] is True
    assert payload["details"]["tool"] == "browser_click"
    assert payload["details"]["wake_word_enabled"] is True


def test_checkout_payment_guardrail_remains_sensitive() -> None:
    for phrase in ("Place Order", "Pay Now", "Proceed to Pay", "Complete Payment", "UPI"):
        sensitive, _ = is_sensitive_browser_action(action_text=phrase)
        assert sensitive is True, f"'{phrase}' must require explicit confirmation"


def test_search_amazon_allows_paraphrased_product_keywords() -> None:
    from backend.tools.tool_validator import ToolValidator
    from backend.tools.tools.browser_tools import SEARCH_AMAZON_SCHEMA
    from backend.tools.execution_context import ExecutionContext

    ExecutionContext.reset_instance()
    ctx = ExecutionContext.get_instance("sess-amazon-test")
    ctx.set_metadata(
        "transactional_context",
        {
            "workflow_type": "ecommerce_shopping",
            "slots": {"product": {"value": "by new one", "confirmed": True}},
        },
    )
    validator = ToolValidator()
    res = validator.validate_transactional_context(SEARCH_AMAZON_SCHEMA, {"query": "men sandals"})
    assert res.valid is True
    ExecutionContext.reset_instance()


def test_summarize_tool_progress_never_leaks_raw_dom_or_urls() -> None:
    from backend.memory.managers.chat_orchestrator import ChatOrchestrator

    orch = MagicMock(spec=ChatOrchestrator)
    orch._provider = MagicMock()
    orch._provider.generate_reply.side_effect = RuntimeError("timeout")
    orch._build_routing_kwargs.return_value = {}
    raw_results = [
        "Step 1 - Tool 'browser_open' [SUCCESS]: URL: https://amazon.in/s?k=sandals\n"
        "Interactive Elements (80/120): [e1] link: Cart\n"
        "Page Text [UNTRUSTED_WEBPAGE_DATA]: lots of raw dom"
    ]
    summary = ChatOrchestrator._summarize_tool_progress_for_user(
        orch,
        user_request="buy men sandals on amazon",
        cumulative_tool_results=raw_results,
        tools_executed=["browser_open"],
        recent_history=[],
        memory_brief="",
        language="en",
        stopped_reason="reached the 20-step limit",
        unrecovered_issue="Click ambiguous",
        any_tool_failed=True,
    )
    assert "UNTRUSTED_WEBPAGE_DATA" not in summary
    assert "Interactive Elements" not in summary
    assert "https://amazon.in" not in summary
    assert "step limit" in summary.lower()


def test_browser_click_schema_mentions_exact_ref_guidance() -> None:
    from backend.tools.tools.persistent_browser_tools import BROWSER_CLICK_SCHEMA

    assert "[eN]" in BROWSER_CLICK_SCHEMA.description
    assert "container" in BROWSER_CLICK_SCHEMA.description.lower()
