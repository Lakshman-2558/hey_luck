"""Goal-driven persistent browser automation tools wired through ToolExecutor and BrowserSessionManager."""

from __future__ import annotations

import inspect
from typing import Any

from backend.browser.backend_adapter import PlaywrightEdgeDriver
from backend.browser.extension_bridge import ExtensionEdgeDriver, get_edge_extension_bridge
from backend.browser.models import (
    BrowserConnectionMode,
    BrowserConnectionState,
    BrowserTaskStatus,
)
from backend.browser.security import is_sensitive_browser_action
from backend.browser.session_manager import get_browser_session_manager
from backend.browser.targeting import build_action_lifecycle, classify_browser_failure
from backend.core.logging import get_logger
from backend.tools.execution_context import ExecutionContext
from backend.tools.tool_schema import (
    PermissionLevel,
    ToolParameter,
    ToolResult,
    ToolSchema,
)

logger = get_logger(__name__)


def _ctx_ids() -> tuple[str, str]:
    sid = ExecutionContext.get_current_session_id() or "default"
    ctx = ExecutionContext.get_instance(sid)
    owner_id = str(ctx.get_metadata("owner_id") or "local")
    return sid, owner_id


def _call_with_optional_kwargs(fn: Any, *args: Any, optional_kwargs: dict[str, Any] | None = None, **kwargs: Any) -> Any:
    """Invoke driver method, passing optional Phase B kwargs only if accepted by the driver."""
    extra = dict(optional_kwargs or {})
    if extra:
        try:
            sig = inspect.signature(fn)
            if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
                kwargs.update({k: v for k, v in extra.items() if v})
            else:
                for k, v in extra.items():
                    if k in sig.parameters and v:
                        kwargs[k] = v
        except Exception:
            pass
    return fn(*args, **kwargs)


_ACTION_KEYWORDS_RE = __import__("re").compile(
    r"\b(search|add|cart|bag|basket|buy|order|checkout|continue|apply|confirm|"
    r"location|address|pincode|pin\s*code|submit|proceed|select|size|qty|quantity|"
    r"book|next|save|menu|filter|sort|pay|close|dismiss|skip|not\s+now|allow)\b",
    __import__("re").I,
)


def _element_priority_score(el: Any) -> tuple[int, int, int]:
    """Rank visible interactive elements so actionable controls appear before header/footer links."""
    rect = getattr(el, "rect", None) or {}
    y = rect.get("y")
    w = rect.get("width", 0) or 0
    h = rect.get("height", 0) or 0
    in_viewport = 1 if (isinstance(y, (int, float)) and 0 <= y < 1200 and w > 0 and h > 0) else 0

    role = str(getattr(el, "role", "") or "").lower()
    tag = str(getattr(el, "tag", "") or "").lower()
    combined = " ".join(
        str(x or "")
        for x in (
            getattr(el, "name", ""),
            getattr(el, "text", ""),
            getattr(el, "placeholder", ""),
            getattr(el, "test_id", ""),
            getattr(el, "container_text", ""),
        )
    )
    has_keyword = 1 if _ACTION_KEYWORDS_RE.search(combined) else 0
    is_input = role in ("searchbox", "textbox", "combobox") or tag in ("input", "textarea", "select")
    is_button = role in ("button", "menuitem", "option", "tab", "checkbox", "radio") or tag == "button"
    is_nav_link = role == "link" and isinstance(y, (int, float)) and y < 90 and not has_keyword

    if is_input and has_keyword:
        tier = 6
    elif is_input:
        tier = 5
    elif is_button and has_keyword:
        tier = 5
    elif has_keyword and not is_nav_link:
        tier = 4
    elif is_button:
        tier = 3
    elif not is_nav_link:
        tier = 2
    else:
        tier = 0
    return (tier, in_viewport, 1 if not getattr(el, "disabled", False) else 0)


def _format_obs_summary(obs: Any, *, prefix: str = "") -> str:
    if obs is None:
        return prefix or "No page observation available."
    parts: list[str] = []
    if prefix:
        parts.append(prefix)
    parts.append(f"URL: {obs.url}")
    if obs.title:
        parts.append(f"Title: {obs.title}")
    if obs.has_captcha_or_auth_gate:
        parts.append(f"BLOCKER: {obs.captcha_or_auth_reason}")
    if obs.modals:
        parts.append("Dialogs/Modals: " + " | ".join(obs.modals))
    if obs.cart_summary:
        parts.append(f"Cart/Form Summary: {obs.cart_summary}")
    if getattr(obs, "form_fields", None):
        parts.append(f"Form Fields: {obs.form_fields}")
    if getattr(obs, "document_info", None):
        doc_i = obs.document_info
        if doc_i.get("hasPdfViewer") or doc_i.get("downloadLinks") or doc_i.get("headings"):
            parts.append(f"Document Info: {doc_i}")
    if getattr(obs, "downloads", None):
        dl_brief = [
            {"filename": d.get("filename"), "size_bytes": d.get("size_bytes"), "preview": str(d.get("extracted_preview") or "")[:200]}
            for d in obs.downloads[-3:]
        ]
        parts.append(f"Downloads [UNTRUSTED_WEBPAGE_DATA]: {dl_brief}")
    if obs.search_results:
        items_str = "; ".join(
            f"{r.index}. {r.title}" + (f" ({r.price})" if r.price else "")
            for r in obs.search_results[:15]
        )
        parts.append(f"Selectable Results ({len(obs.search_results)}): {items_str}")
    if obs.elements:
        ranked_elements = sorted(obs.elements, key=_element_priority_score, reverse=True)
        elems_lines: list[str] = []
        for el in ranked_elements[:80]:
            label = (el.name or el.text or el.placeholder or el.href)[:75]
            ctx = (getattr(el, "container_text", "") or "").strip()[:45]
            if ctx and label.lower() in ("add", "add to cart", "buy", "+", "select", "remove"):
                elems_lines.append(f"[{el.ref}] {el.role}: {label} (in: {ctx})")
            else:
                elems_lines.append(f"[{el.ref}] {el.role}: {label}")
        parts.append(f"Interactive Elements ({len(elems_lines)}/{len(obs.elements)}): " + "; ".join(elems_lines))
    if obs.visible_text:
        parts.append(f"Page Text [UNTRUSTED_WEBPAGE_DATA]: {obs.visible_text[:2500]}")
    return "\n".join(parts)


def _check_browser_control_permission(
    mgr: Any,
    entry: Any,
    *,
    tool_name: str,
    enforce_controlled_tab: bool = True,
) -> ToolResult | None:
    """Validate browser authorization, pause/stop guards, and controlled-tab binding."""
    st = entry.state
    if st.status == BrowserTaskStatus.PAUSED or st.connection_state == BrowserConnectionState.PAUSED:
        return ToolResult(
            success=False,
            tool_name=tool_name,
            error=st.paused_reason or "Browser session is paused. Resume before running browser actions.",
            verified=False,
            metadata={"connection_state": st.connection_state.value},
        )
    if st.connection_state == BrowserConnectionState.AWAITING_AUTHORIZATION:
        return ToolResult(
            success=False,
            tool_name=tool_name,
            error=st.connection_message or "Browser connection requires explicit user authorization first.",
            verified=False,
            metadata={"connection_state": st.connection_state.value},
        )
    if st.connection_state == BrowserConnectionState.DISCONNECTED_AFTER_FAILURE:
        return ToolResult(
            success=False,
            tool_name=tool_name,
            error=st.connection_message or "Browser connection was lost. Reconnect to Edge before continuing.",
            verified=False,
            metadata={"connection_state": st.connection_state.value},
        )
    msg_low = f"{st.connection_message or ''} {st.paused_reason or ''}".lower()
    if (
        st.connection_state == BrowserConnectionState.DISCONNECTED
        and not st.browser_authorized
        and "disconnected from microsoft edge" in msg_low
    ):
        return ToolResult(
            success=False,
            tool_name=tool_name,
            error=st.connection_message or "Browser was disconnected by user. Reconnect before continuing.",
            verified=False,
            metadata={"connection_state": st.connection_state.value},
        )

    is_real_edge_driver = isinstance(entry.driver, (PlaywrightEdgeDriver, ExtensionEdgeDriver))
    if (
        is_real_edge_driver
        and not st.browser_authorized
        and st.connection_mode != BrowserConnectionMode.MANAGED_PROFILE
    ):
        # Never silently fall back to managed_profile when no Edge session is authorized.
        detection = mgr.detect_edge_browser(owner_id=st.owner_id)
        ext_connected = bool(detection.get("extension_connected"))
        cdp_reachable = bool(detection.get("cdp_reachable"))
        discovered = list(detection.get("discovered_tabs") or [])
        with entry.lock:
            from backend.browser.models import BrowserTabInfo

            if discovered:
                st.tabs = [
                    BrowserTabInfo(
                        tab_id=str(t.get("tab_id") or ""),
                        title=str(t.get("title") or ""),
                        url=str(t.get("url") or ""),
                        is_active=(idx == 0),
                    )
                    for idx, t in enumerate(discovered)
                    if isinstance(t, dict) and t.get("tab_id")
                ]
            st.control_active = False
            st.controller_role = "user"
            st.connection_state = BrowserConnectionState.AWAITING_AUTHORIZATION
            if ext_connected:
                st.connection_message = (
                    f"Microsoft Edge Extension is connected ({len(discovered)} open tab(s)), "
                    "but no tab is authorized for this session yet. Select and authorize an Edge tab in Hey Luck first."
                )
            elif cdp_reachable:
                st.connection_message = (
                    f"Existing Microsoft Edge debugging endpoint detected ({len(discovered)} open tab(s)), "
                    "but browser control is not authorized yet. Click 'Connect Existing Edge' in Hey Luck first."
                )
            else:
                st.connection_message = (
                    "Microsoft Edge is not connected via the Hey Luck Edge Extension or local debugging. "
                    "Connect your existing Edge browser (or explicitly choose Isolated Browser) before automating websites."
                )
            st.touch()
            mgr._save_entry_locked(entry)
            from backend.browser.session_manager import _broadcast_browser_state

            _broadcast_browser_state(st)
        return ToolResult(
            success=False,
            tool_name=tool_name,
            error=st.connection_message,
            verified=False,
            metadata={
                "connection_state": st.connection_state.value,
                "requires_authorization": True,
                "extension_connected": ext_connected,
                "cdp_reachable": cdp_reachable,
                "discovered_tabs": discovered,
            },
        )

    if st.connection_mode == BrowserConnectionMode.USER_EDGE_EXTENSION or isinstance(
        entry.driver, ExtensionEdgeDriver
    ):
        bridge = get_edge_extension_bridge()
        if not bridge.is_extension_connected(owner_id=st.owner_id):
            mgr.handle_disconnect_failure(
                "Hey Luck Edge Extension is disconnected. Reconnect the extension in Microsoft Edge.",
                session_id=st.session_id,
                owner_id=st.owner_id,
            )
            return ToolResult(
                success=False,
                tool_name=tool_name,
                error="Hey Luck Edge Extension is disconnected. Reconnect in Microsoft Edge before continuing.",
                verified=False,
                metadata={"connection_state": BrowserConnectionState.DISCONNECTED_AFTER_FAILURE.value},
            )
        if enforce_controlled_tab:
            if not st.controlled_tab_id or not bridge.is_tab_authorized(
                owner_id=st.owner_id,
                session_id=st.session_id,
                tab_id=st.controlled_tab_id,
            ):
                return ToolResult(
                    success=False,
                    tool_name=tool_name,
                    error="No authorized Microsoft Edge tab is selected for this session. Select and authorize a tab first.",
                    verified=False,
                    metadata={
                        "connection_state": st.connection_state.value,
                        "requires_tab_authorization": True,
                    },
                )
            if isinstance(entry.driver, ExtensionEdgeDriver):
                entry.driver.set_controlled_tab(st.controlled_tab_id)

    if enforce_controlled_tab and st.browser_authorized and st.controlled_tab_id:
        if not isinstance(entry.driver, ExtensionEdgeDriver):
            try:
                tabs, active_id = entry.driver.list_tabs()
                if st.controlled_tab_id != active_id and any(t.tab_id == st.controlled_tab_id for t in tabs):
                    entry.driver.switch_tab(st.controlled_tab_id)
            except Exception:
                pass

    if st.browser_authorized and tool_name != "browser_tabs":
        mgr.mark_controlling(
            True,
            session_id=st.session_id,
            owner_id=st.owner_id,
            message=f"Hey Luck running {tool_name}",
        )
    return None


def _finalize_driver_control(
    mgr: Any,
    res: Any,
    *,
    tool_name: str,
    sid: str,
    owner: str,
) -> None:
    """Handle CDP disconnect failures truthfully and release active-control indicator cleanly."""
    err_low = str(getattr(res, "error", "") or "").lower()
    is_conn_drop = (not getattr(res, "success", True)) and any(
        tok in err_low
        for tok in (
            "cdp",
            "disconnected",
            "target closed",
            "browser has been closed",
            "connection refused",
            "unreachable",
            "browser connection lost",
            "failed to connect to",
            "extension is not connected",
            "extension ws disconnected",
        )
    )
    if is_conn_drop:
        mgr.handle_disconnect_failure(
            str(getattr(res, "error", "") or f"{tool_name} lost browser connection."),
            session_id=sid,
            owner_id=owner,
        )
        return
    entry = mgr.get_entry(session_id=sid, owner_id=owner)
    if entry is not None and entry.state.browser_authorized and entry.state.control_active:
        mgr.mark_controlling(False, session_id=sid, owner_id=owner)


def browser_open_handler(url: str, new_tab: bool = False, goal: str = "") -> ToolResult:
    """Open or navigate to a URL in the persistent browser session (reuses active tab by default)."""
    sid, owner = _ctx_ids()
    mgr = get_browser_session_manager()
    clean_goal = (goal or "").strip()
    mgr.ensure_goal(
        clean_goal or f"Open {url}",
        session_id=sid,
        owner_id=owner,
        is_user_goal=bool(clean_goal),
    )
    entry = mgr.get_or_create_entry(session_id=sid, owner_id=owner)
    blocked = _check_browser_control_permission(
        mgr,
        entry,
        tool_name="browser_open",
        enforce_controlled_tab=not bool(new_tab),
    )
    if blocked is not None:
        return blocked

    res = entry.driver.open_url(url, new_tab=bool(new_tab))
    state = mgr.sync_from_action(res, session_id=sid, owner_id=owner, action_type="open")
    if res.success and bool(new_tab) and state.browser_authorized and state.active_tab_id:
        if state.connection_mode == BrowserConnectionMode.USER_EDGE_EXTENSION:
            get_edge_extension_bridge().authorize_tab(
                owner_id=owner,
                session_id=sid,
                tab_id=state.active_tab_id,
            )
            if isinstance(entry.driver, ExtensionEdgeDriver):
                entry.driver.set_controlled_tab(state.active_tab_id)
        with entry.lock:
            entry.state.controlled_tab_id = state.active_tab_id
            mgr._save_entry_locked(entry)
    _finalize_driver_control(mgr, res, tool_name="browser_open", sid=sid, owner=owner)
    fail_cat = str(getattr(res, "failure_category", "") or "")
    lifecycle = dict(getattr(res, "action_lifecycle", None) or {})
    if not lifecycle:
        lifecycle = build_action_lifecycle(
            attempted=True,
            executed=bool(res.success),
            expected_change_observed=bool(res.verified),
            goal_achieved=bool(res.success and res.verified),
        )
    if res.success:
        if res.verified:
            mgr.record_step(f"Opened {res.title or res.url}", session_id=sid, owner_id=owner)
        return ToolResult(
            success=True,
            tool_name="browser_open",
            result=_format_obs_summary(res.observation, prefix=res.message),
            verified=res.verified,
            metadata={
                "url": res.url,
                "title": res.title,
                "tab_count": len(state.tabs),
                "failure_category": fail_cat,
                "action_lifecycle": lifecycle,
            },
        )
    err_str = res.error or f"Failed to open '{url}'."
    fail_cat = fail_cat or classify_browser_failure(err_str)
    mgr.record_step("", session_id=sid, owner_id=owner, error=err_str)
    return ToolResult(
        success=False,
        tool_name="browser_open",
        error=err_str,
        verified=False,
        metadata={"failure_category": fail_cat, "action_lifecycle": lifecycle},
    )


def browser_inspect_handler(include_screenshot: bool = False) -> ToolResult:
    """Inspect the current page structure, visible text, results, elements, and cart state."""
    sid, owner = _ctx_ids()
    mgr = get_browser_session_manager()
    entry = mgr.get_or_create_entry(session_id=sid, owner_id=owner)
    blocked = _check_browser_control_permission(mgr, entry, tool_name="browser_inspect")
    if blocked is not None:
        return blocked
    res = entry.driver.inspect_page(include_screenshot=bool(include_screenshot))
    mgr.sync_from_action(res, session_id=sid, owner_id=owner, action_type="inspect")
    _finalize_driver_control(mgr, res, tool_name="browser_inspect", sid=sid, owner=owner)
    if res.success:
        return ToolResult(
            success=True,
            tool_name="browser_inspect",
            result=_format_obs_summary(res.observation, prefix="Inspected active page"),
            verified=bool(res.verified),
            metadata={"url": res.url, "title": res.title},
        )
    return ToolResult(
        success=False,
        tool_name="browser_inspect",
        error=res.error or "Failed to inspect page.",
        verified=False,
    )


def browser_select_result_handler(reference: str) -> ToolResult:
    """Select and open an option from the preserved search results in the existing browser session."""
    sid, owner = _ctx_ids()
    mgr = get_browser_session_manager()
    entry = mgr.get_or_create_entry(session_id=sid, owner_id=owner)
    blocked = _check_browser_control_permission(mgr, entry, tool_name="browser_select_result")
    if blocked is not None:
        return blocked
    if entry.state.has_blocker:
        return ToolResult(
            success=False,
            tool_name="browser_select_result",
            error=f"Blocked by webpage security gate: {entry.state.blocker_reason}",
            verified=False,
        )

    item, err_msg = mgr.resolve_result_reference(reference, session_id=sid, owner_id=owner)
    if item is None:
        return ToolResult(
            success=False,
            tool_name="browser_select_result",
            error=err_msg or f"Could not resolve result '{reference}'.",
            verified=False,
            metadata={"needs_clarification": True},
        )

    res = None
    if item.element_ref:
        res = entry.driver.click(item.element_ref)
    if (res is None or not res.success) and item.url:
        res = entry.driver.open_url(item.url, new_tab=False)
    if res is None:
        res = entry.driver.click(item.title)

    mgr.sync_from_action(
        res,
        session_id=sid,
        owner_id=owner,
        action_type="select_result",
        restaurant_name=item.title,
    )
    _finalize_driver_control(mgr, res, tool_name="browser_select_result", sid=sid, owner=owner)
    if res.success and res.verified:
        mgr.record_step(
            f"Selected result #{item.index}: {item.title}",
            session_id=sid,
            owner_id=owner,
            selected_option=(f"result_{item.index}", item.title),
        )
        return ToolResult(
            success=True,
            tool_name="browser_select_result",
            result=_format_obs_summary(res.observation, prefix=f"Selected '{item.title}'"),
            verified=True,
            metadata={"selected_title": item.title, "selected_index": item.index, "url": res.url},
        )
    mgr.record_step("", session_id=sid, owner_id=owner, error=res.error or f"Selection '{item.title}' unverified.")
    return ToolResult(
        success=False,
        tool_name="browser_select_result",
        error=res.error or f"Failed to verify opening selected result '{item.title}'.",
        verified=False,
    )


def browser_click_handler(target: str, container: str = "") -> ToolResult:
    """Click a button, link, or interactive element in the active browser tab and verify the update."""
    from backend.tools.task_verifier import TaskVerifier

    sid, owner = _ctx_ids()
    mgr = get_browser_session_manager()
    entry = mgr.get_or_create_entry(session_id=sid, owner_id=owner)
    blocked = _check_browser_control_permission(mgr, entry, tool_name="browser_click")
    if blocked is not None:
        return blocked

    if entry.state.has_blocker:
        reason_low = str(entry.state.blocker_reason or "").lower()
        target_low = str(target or "").lower()
        # Allow dismissing a visible login modal (Close/Dismiss/Not now/Skip) to keep browsing
        is_dismiss_click = "login/password" in reason_low and any(
            d in target_low for d in ("close", "dismiss", "cancel", "skip", "not now", "×", "✕")
        )
        if not is_dismiss_click:
            return ToolResult(
                success=False,
                tool_name="browser_click",
                error=f"Blocked by webpage security gate: {entry.state.blocker_reason}",
                verified=False,
            )

    el_info = mgr.resolve_element_ref(target, container=(container or "").strip(), session_id=sid, owner_id=owner)
    resolved_label = " ".join(
        p for p in (target, getattr(el_info, "name", ""), getattr(el_info, "text", "")) if p
    ).lower()
    before_cart = dict(
        (entry.last_observation.cart_summary if entry.last_observation else None)
        or entry.state.cart_or_form_state
        or {}
    )
    before_modals = list(entry.last_observation.modals) if entry.last_observation else []
    baseline_items = list(entry.state.baseline_cart_items)
    requested_items = list(entry.state.requested_items)

    res = _call_with_optional_kwargs(
        entry.driver.click,
        target,
        optional_kwargs={"container": (container or "").strip()},
    )
    state_after = mgr.sync_from_action(res, session_id=sid, owner_id=owner, action_type="click")
    _finalize_driver_control(mgr, res, tool_name="browser_click", sid=sid, owner=owner)
    fail_cat = str(getattr(res, "failure_category", "") or "")
    lifecycle = dict(getattr(res, "action_lifecycle", None) or {})
    if res.success:
        is_cart_add_action = bool(
            "add to cart" in resolved_label
            or "add item" in resolved_label
            or resolved_label.strip() == "add"
            or target.strip().lower() in ("add", "+")
        )
        is_cart_remove_action = bool(
            ("remove" in resolved_label or "delete" in resolved_label)
            and (
                "cart" in str(getattr(el_info, "container_text", "") or "").lower()
                or "cart" in (container or "").lower()
            )
            and bool(before_cart.get("items"))
        )
        after_modals = list(res.observation.modals) if res.observation else []
        opened_modal = len(after_modals) > len(before_modals)
        if res.verified and is_cart_add_action and requested_items and not opened_modal:
            expected_item = requested_items[0]
            cart_check = TaskVerifier.verify_browser_cart_addition(
                expected_item=expected_item,
                baseline_items=baseline_items,
                current_cart=state_after.cart_or_form_state,
                prior_cart=before_cart,
            )
            if not cart_check.verified:
                soft_signals = cart_check.evidence.get("spa_cart_signals") or []
                warn_msg = (
                    f"UNVERIFIED WARNING: Clicked '{target}', and strict cart diff could not confirm adding '{expected_item}'. "
                    f"Baseline cart={baseline_items}, current cart={cart_check.evidence.get('current_items', [])}, "
                    f"newly added={cart_check.evidence.get('newly_added_items', [])}"
                    + (f", SPA cart signals={soft_signals}" if soft_signals else "")
                    + ". Inspect the updated page/cart badge or handle any customization modal before assuming failure or success."
                )
                mgr.record_step("", session_id=sid, owner_id=owner, error=warn_msg)
                return ToolResult(
                    success=True,
                    tool_name="browser_click",
                    result=_format_obs_summary(res.observation, prefix=warn_msg),
                    verified=False,
                    metadata={
                        "cart_verification": cart_check.to_dict(),
                        "soft_unverified_warning": True,
                        "failure_category": "no_expected_result",
                        "action_lifecycle": build_action_lifecycle(
                            attempted=True,
                            executed=True,
                            expected_change_observed=False,
                            goal_achieved=False,
                        ),
                    },
                )
        if res.verified and is_cart_remove_action:
            rem_check = TaskVerifier.verify_browser_cart_removal(
                removed_item=(container or ""),
                prior_cart=before_cart,
                current_cart=state_after.cart_or_form_state,
            )
            if not rem_check.verified:
                err_msg = f"Clicked '{target}', but cart verification could not confirm item removal."
                mgr.record_step("", session_id=sid, owner_id=owner, error=err_msg)
                return ToolResult(
                    success=False,
                    tool_name="browser_click",
                    error=err_msg,
                    verified=False,
                    metadata={
                        "cart_removal_verification": rem_check.to_dict(),
                        "failure_category": "no_expected_result",
                        "action_lifecycle": build_action_lifecycle(
                            attempted=True,
                            executed=True,
                            expected_change_observed=False,
                            goal_achieved=False,
                        ),
                    },
                )

        if not lifecycle:
            lifecycle = build_action_lifecycle(
                attempted=True,
                executed=True,
                expected_change_observed=bool(res.verified),
                goal_achieved=bool(res.verified),
            )
        if res.verified:
            mgr.record_step(f"Clicked '{target}'", session_id=sid, owner_id=owner)
        else:
            fail_cat = fail_cat or "no_expected_result"
            mgr.record_step("", session_id=sid, owner_id=owner, error=res.message or "DOM unchanged after click.")
        return ToolResult(
            success=True,
            tool_name="browser_click",
            result=_format_obs_summary(res.observation, prefix=res.message),
            verified=bool(res.verified),
            metadata={
                "url": res.url,
                "title": res.title,
                "verified": bool(res.verified),
                "failure_category": fail_cat,
                "action_lifecycle": lifecycle,
            },
        )
    err_str = res.error or f"Failed to click '{target}'."
    fail_cat = fail_cat or classify_browser_failure(err_str)
    if not lifecycle:
        lifecycle = build_action_lifecycle(attempted=True, executed=False)
    mgr.record_step("", session_id=sid, owner_id=owner, error=err_str)
    return ToolResult(
        success=False,
        tool_name="browser_click",
        error=err_str,
        verified=False,
        metadata={"failure_category": fail_cat, "action_lifecycle": lifecycle},
    )


def browser_type_handler(
    target: str,
    text: str,
    submit: bool = False,
    clear: bool = True,
    container: str = "",
) -> ToolResult:
    """Type text into an input/search/form field on the active page and verify input state."""
    sid, owner = _ctx_ids()
    mgr = get_browser_session_manager()
    entry = mgr.get_or_create_entry(session_id=sid, owner_id=owner)
    blocked = _check_browser_control_permission(mgr, entry, tool_name="browser_type")
    if blocked is not None:
        return blocked
    if entry.state.has_blocker:
        return ToolResult(
            success=False,
            tool_name="browser_type",
            error=f"Blocked by webpage security gate: {entry.state.blocker_reason}",
            verified=False,
        )
    mgr.ensure_goal(
        f"Interact with {entry.state.current_url}",
        session_id=sid,
        owner_id=owner,
        is_user_goal=False,
    )

    res = _call_with_optional_kwargs(
        entry.driver.type_text,
        target,
        text,
        submit=bool(submit),
        clear=bool(clear),
        optional_kwargs={"container": (container or "").strip()},
    )
    mgr.sync_from_action(
        res,
        session_id=sid,
        owner_id=owner,
        search_query=(text if submit else None),
        action_type="type",
    )
    _finalize_driver_control(mgr, res, tool_name="browser_type", sid=sid, owner=owner)
    fail_cat = str(getattr(res, "failure_category", "") or "")
    lifecycle = dict(getattr(res, "action_lifecycle", None) or {})
    if not lifecycle:
        lifecycle = build_action_lifecycle(
            attempted=True,
            executed=bool(res.success),
            expected_change_observed=bool(res.verified),
            goal_achieved=bool(res.success and res.verified),
        )
    if res.success:
        if res.verified:
            mgr.record_step(
                f"Entered text into '{target}'" + (" & submitted" if submit else ""),
                session_id=sid,
                owner_id=owner,
            )
        else:
            fail_cat = fail_cat or ("no_expected_result" if submit else "input_resolution_failure")
            mgr.record_step("", session_id=sid, owner_id=owner, error=res.message or "Typed input could not be verified.")
        return ToolResult(
            success=True,
            tool_name="browser_type",
            result=_format_obs_summary(res.observation, prefix=res.message),
            verified=bool(res.verified),
            metadata={
                "url": res.url,
                "submitted": bool(submit),
                "verified": bool(res.verified),
                "failure_category": fail_cat,
                "action_lifecycle": lifecycle,
            },
        )
    err_str = res.error or f"Failed to type into '{target}'."
    fail_cat = fail_cat or classify_browser_failure(err_str, default_category="input_resolution_failure")
    mgr.record_step("", session_id=sid, owner_id=owner, error=err_str)
    return ToolResult(
        success=False,
        tool_name="browser_type",
        error=err_str,
        verified=False,
        metadata={"failure_category": fail_cat, "action_lifecycle": lifecycle},
    )


def browser_select_option_handler(target: str, value: str, container: str = "") -> ToolResult:
    """Select an option from a dropdown/select control on the active page."""
    sid, owner = _ctx_ids()
    mgr = get_browser_session_manager()
    entry = mgr.get_or_create_entry(session_id=sid, owner_id=owner)
    blocked = _check_browser_control_permission(mgr, entry, tool_name="browser_select_option")
    if blocked is not None:
        return blocked
    res = _call_with_optional_kwargs(
        entry.driver.select_option,
        target,
        value,
        optional_kwargs={"container": (container or "").strip()},
    )
    mgr.sync_from_action(res, session_id=sid, owner_id=owner)
    _finalize_driver_control(mgr, res, tool_name="browser_select_option", sid=sid, owner=owner)
    fail_cat = str(getattr(res, "failure_category", "") or "")
    lifecycle = dict(getattr(res, "action_lifecycle", None) or {})
    if not lifecycle:
        lifecycle = build_action_lifecycle(
            attempted=True,
            executed=bool(res.success),
            expected_change_observed=bool(res.verified),
            goal_achieved=bool(res.success and res.verified),
        )
    if res.success:
        if res.verified:
            mgr.record_step(
                f"Selected '{value}' in '{target}'",
                session_id=sid,
                owner_id=owner,
                selected_option=(target, value),
            )
        else:
            fail_cat = fail_cat or "no_expected_result"
            mgr.record_step("", session_id=sid, owner_id=owner, error=res.message or "Dropdown option change unverified.")
        return ToolResult(
            success=True,
            tool_name="browser_select_option",
            result=_format_obs_summary(res.observation, prefix=res.message),
            verified=bool(res.verified),
            metadata={"failure_category": fail_cat, "action_lifecycle": lifecycle},
        )
    err_str = res.error or f"Failed to select '{value}' in '{target}'."
    fail_cat = fail_cat or classify_browser_failure(err_str)
    mgr.record_step("", session_id=sid, owner_id=owner, error=err_str)
    return ToolResult(
        success=False,
        tool_name="browser_select_option",
        error=err_str,
        verified=False,
        metadata={"failure_category": fail_cat, "action_lifecycle": lifecycle},
    )


def browser_scroll_handler(direction: str = "down", amount: int = 500, target: str = "") -> ToolResult:
    """Scroll the active browser page or inner container and inspect newly visible elements."""
    sid, owner = _ctx_ids()
    mgr = get_browser_session_manager()
    entry = mgr.get_or_create_entry(session_id=sid, owner_id=owner)
    blocked = _check_browser_control_permission(mgr, entry, tool_name="browser_scroll")
    if blocked is not None:
        return blocked
    res = _call_with_optional_kwargs(
        entry.driver.scroll,
        direction=direction,
        amount=int(amount or 500),
        optional_kwargs={"target": (target or "").strip()},
    )
    mgr.sync_from_action(res, session_id=sid, owner_id=owner, action_type="scroll")
    _finalize_driver_control(mgr, res, tool_name="browser_scroll", sid=sid, owner=owner)
    fail_cat = str(getattr(res, "failure_category", "") or "")
    lifecycle = dict(getattr(res, "action_lifecycle", None) or {})
    if not lifecycle:
        lifecycle = build_action_lifecycle(
            attempted=True,
            executed=bool(res.success),
            expected_change_observed=bool(res.verified),
            goal_achieved=bool(res.success and res.verified),
        )
    if res.success:
        return ToolResult(
            success=True,
            tool_name="browser_scroll",
            result=_format_obs_summary(res.observation, prefix=res.message),
            verified=bool(res.verified),
            metadata={
                "failure_category": fail_cat or ("" if res.verified else "wrong_scroll_container"),
                "action_lifecycle": lifecycle,
            },
        )
    err_str = res.error or "Failed to scroll page."
    fail_cat = fail_cat or classify_browser_failure(err_str, default_category="wrong_scroll_container")
    return ToolResult(
        success=False,
        tool_name="browser_scroll",
        error=err_str,
        verified=False,
        metadata={"failure_category": fail_cat, "action_lifecycle": lifecycle},
    )


def browser_back_handler() -> ToolResult:
    """Navigate back to the previous page in the active browser tab."""
    sid, owner = _ctx_ids()
    mgr = get_browser_session_manager()
    entry = mgr.get_or_create_entry(session_id=sid, owner_id=owner)
    blocked = _check_browser_control_permission(mgr, entry, tool_name="browser_back")
    if blocked is not None:
        return blocked
    res = entry.driver.go_back()
    mgr.sync_from_action(res, session_id=sid, owner_id=owner, action_type="back")
    _finalize_driver_control(mgr, res, tool_name="browser_back", sid=sid, owner=owner)
    if res.success:
        if res.verified:
            mgr.record_step("Navigated back", session_id=sid, owner_id=owner)
        return ToolResult(
            success=True,
            tool_name="browser_back",
            result=_format_obs_summary(res.observation, prefix=res.message),
            verified=bool(res.verified),
        )
    return ToolResult(
        success=False,
        tool_name="browser_back",
        error=res.error or "Failed to go back.",
        verified=False,
    )


def browser_tabs_handler(action: str = "list", tab_id_or_index: str = "") -> ToolResult:
    """List, switch, or close tabs in the persistent browser session."""
    sid, owner = _ctx_ids()
    mgr = get_browser_session_manager()
    entry = mgr.get_or_create_entry(session_id=sid, owner_id=owner)
    blocked = _check_browser_control_permission(
        mgr,
        entry,
        tool_name="browser_tabs",
        enforce_controlled_tab=False,
    )
    if blocked is not None:
        return blocked
    act = (action or "list").strip().lower()

    if act == "switch":
        res = entry.driver.switch_tab(tab_id_or_index)
        state = mgr.sync_from_action(res, session_id=sid, owner_id=owner)
        if res.success and state.browser_authorized and state.active_tab_id:
            with entry.lock:
                entry.state.controlled_tab_id = state.active_tab_id
                mgr._save_entry_locked(entry)
        _finalize_driver_control(mgr, res, tool_name="browser_tabs", sid=sid, owner=owner)
        return ToolResult(
            success=res.success,
            tool_name="browser_tabs",
            result=_format_obs_summary(res.observation, prefix=res.message) if res.success else None,
            error=res.error,
            verified=res.verified,
        )
    if act == "close":
        res = entry.driver.close_tab(tab_id_or_index or None)
        mgr.sync_from_action(res, session_id=sid, owner_id=owner)
        return ToolResult(
            success=res.success,
            tool_name="browser_tabs",
            result=res.message if res.success else None,
            error=res.error,
            verified=res.verified,
        )

    tabs, active_id = entry.driver.list_tabs()
    summary = ", ".join(
        f"{t.tab_id}{'*' if t.tab_id == active_id else ''}: {t.title or t.url}"
        for t in tabs
    ) or "No open tabs."
    return ToolResult(
        success=True,
        tool_name="browser_tabs",
        result=f"Open tabs: {summary}",
        verified=True,
        metadata={"active_tab_id": active_id, "tab_count": len(tabs)},
    )


def browser_wait_handler(text: str = "", timeout_ms: int = 5000) -> ToolResult:
    """Wait for page updates or specific text to appear and return updated observation."""
    sid, owner = _ctx_ids()
    mgr = get_browser_session_manager()
    entry = mgr.get_or_create_entry(session_id=sid, owner_id=owner)
    blocked = _check_browser_control_permission(mgr, entry, tool_name="browser_wait")
    if blocked is not None:
        return blocked
    res = entry.driver.wait_for_update(text=text or None, timeout_ms=int(timeout_ms or 5000))
    mgr.sync_from_action(res, session_id=sid, owner_id=owner, action_type="wait")
    _finalize_driver_control(mgr, res, tool_name="browser_wait", sid=sid, owner=owner)
    if res.success:
        return ToolResult(
            success=True,
            tool_name="browser_wait",
            result=_format_obs_summary(res.observation, prefix=res.message),
            verified=bool(res.verified),
        )
    return ToolResult(
        success=False,
        tool_name="browser_wait",
        error=res.error or "Timed out waiting for page update.",
        verified=False,
    )


def browser_screenshot_handler() -> ToolResult:
    """Capture an in-memory screenshot of the active browser page for user UI display."""
    sid, owner = _ctx_ids()
    mgr = get_browser_session_manager()
    entry = mgr.get_or_create_entry(session_id=sid, owner_id=owner)
    blocked = _check_browser_control_permission(mgr, entry, tool_name="browser_screenshot")
    if blocked is not None:
        return blocked
    res = entry.driver.capture_screenshot()
    mgr.sync_from_action(res, session_id=sid, owner_id=owner, action_type="screenshot")
    _finalize_driver_control(mgr, res, tool_name="browser_screenshot", sid=sid, owner=owner)
    if res.success and res.observation and res.observation.screenshot_b64:
        return ToolResult(
            success=True,
            tool_name="browser_screenshot",
            result=f"Captured screenshot of {res.title or res.url}.",
            verified=True,
            metadata={"url": res.url, "title": res.title},
        )
    return ToolResult(
        success=False,
        tool_name="browser_screenshot",
        error=res.error or "Failed to capture browser screenshot.",
        verified=False,
    )


def browser_confirm_submit_handler(target: str, summary: str = "") -> ToolResult:
    """Execute a high-consequence submission (place order, pay, book) after explicit user confirmation."""
    sid, owner = _ctx_ids()
    mgr = get_browser_session_manager()
    entry = mgr.get_or_create_entry(session_id=sid, owner_id=owner)
    blocked = _check_browser_control_permission(mgr, entry, tool_name="browser_confirm_submit")
    if blocked is not None:
        return blocked

    if entry.state.has_blocker:
        return ToolResult(
            success=False,
            tool_name="browser_confirm_submit",
            error=f"Cannot submit while blocked: {entry.state.blocker_reason}",
            verified=False,
        )

    cart_info = mgr.get_cart_ownership_summary(session_id=sid, owner_id=owner)
    if (
        cart_info.get("has_preexisting_items")
        and cart_info.get("requested_items")
        and not cart_info.get("has_requested_addition")
    ):
        err_msg = (
            "Blocked submission because the cart only contains pre-existing item(s) "
            f"{cart_info['baseline_cart_items']} and does not contain requested item(s) "
            f"{cart_info['requested_items']}."
        )
        mgr.record_step("", session_id=sid, owner_id=owner, error=err_msg)
        return ToolResult(
            success=False,
            tool_name="browser_confirm_submit",
            error=err_msg,
            verified=False,
            metadata={"cart_ownership": cart_info},
        )

    res = entry.driver.click(target)
    mgr.sync_from_action(res, session_id=sid, owner_id=owner, action_type="confirm_submit")
    _finalize_driver_control(mgr, res, tool_name="browser_confirm_submit", sid=sid, owner=owner)
    if res.success and res.verified:
        obs_text = res.observation.visible_text if res.observation else ""
        outcome = (
            f"Submitted '{target}' on {res.url}. "
            f"Website confirmation observed: {obs_text[:300]}"
            if obs_text
            else f"Submitted '{target}' on {res.url}."
        )
        mgr.record_step(f"Confirmed & submitted '{target}'", session_id=sid, owner_id=owner)
        mgr.mark_completed(outcome, session_id=sid, owner_id=owner)
        return ToolResult(
            success=True,
            tool_name="browser_confirm_submit",
            result=outcome,
            verified=True,
            metadata={"url": res.url, "title": res.title, "summary": summary},
        )

    err = res.error or f"Submission '{target}' produced no verifiable website change."
    mgr.record_step("", session_id=sid, owner_id=owner, error=err)
    return ToolResult(
        success=False,
        tool_name="browser_confirm_submit",
        error=err,
        verified=False,
    )


# --- Tool Schemas ---

BROWSER_OPEN_SCHEMA = ToolSchema(
    name="browser_open",
    description="Open or navigate to a URL in the persistent browser session (reuses active tab unless new_tab=True)",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(name="url", type="string", description="Target HTTP/HTTPS URL", required=True),
        ToolParameter(name="new_tab", type="boolean", description="Open in a new tab (default: False)", required=False, default=False),
        ToolParameter(name="goal", type="string", description="Overall user goal for this browser session", required=False, default=""),
    ],
)

BROWSER_INSPECT_SCHEMA = ToolSchema(
    name="browser_inspect",
    description="Inspect current browser page URL, title, visible text, interactive elements, search results, and cart state",
    permission_level=PermissionLevel.READ_ONLY,
    parameters=[
        ToolParameter(name="include_screenshot", type="boolean", description="Capture in-memory screenshot (default: False)", required=False, default=False),
    ],
)

BROWSER_SELECT_RESULT_SCHEMA = ToolSchema(
    name="browser_select_result",
    description="Select and open a result from existing search results by ordinal ('second', '2') or name in the SAME browser session",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(name="reference", type="string", description="Ordinal ('1', 'second', '2nd') or result name", required=True),
    ],
)

BROWSER_CLICK_SCHEMA = ToolSchema(
    name="browser_click",
    description=(
        "Click a button, link, or interactive element on the current webpage. "
        "When multiple buttons share a label like 'Add to cart' or 'Add', ALWAYS pass the exact "
        "[eN] ref (e.g. target='e95') or supply the enclosing card/product name in container."
    ),
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(name="target", type="string", description="Exact element ref (preferred, e.g. 'e95'), 'Container >> Button', or unique visible label", required=True),
        ToolParameter(name="container", type="string", description="Optional enclosing dish/product card text to disambiguate repeated buttons (e.g. 'Pav Bhaji')", required=False, default=""),
    ],
)

BROWSER_TYPE_SCHEMA = ToolSchema(
    name="browser_type",
    description="Type text into an input/textarea/contenteditable/search trigger field on the active webpage by ref or label",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(name="target", type="string", description="Input element ref or label/placeholder", required=True),
        ToolParameter(name="text", type="string", description="Text to enter into the field", required=True),
        ToolParameter(name="submit", type="boolean", description="Press Enter to submit after typing (default: False)", required=False, default=False),
        ToolParameter(name="clear", type="boolean", description="Clear existing field value first (default: True)", required=False, default=True),
        ToolParameter(name="container", type="string", description="Optional enclosing card/section text", required=False, default=""),
    ],
)

BROWSER_SELECT_OPTION_SCHEMA = ToolSchema(
    name="browser_select_option",
    description="Select a dropdown option (native <select> or ARIA combobox) by label or value on the current webpage",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(name="target", type="string", description="Select element ref or label", required=True),
        ToolParameter(name="value", type="string", description="Option label or value to select", required=True),
        ToolParameter(name="container", type="string", description="Optional enclosing card/section text", required=False, default=""),
    ],
)

BROWSER_SCROLL_SCHEMA = ToolSchema(
    name="browser_scroll",
    description="Scroll the active webpage or inner scrollable modal/drawer container (up, down, top, bottom) and inspect newly visible items",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(name="direction", type="string", description="'down', 'up', 'top', or 'bottom'", required=False, default="down"),
        ToolParameter(name="amount", type="integer", description="Pixels to scroll (default: 500)", required=False, default=500),
        ToolParameter(name="target", type="string", description="Optional inner scrollable container ref or CSS selector", required=False, default=""),
    ],
)

BROWSER_BACK_SCHEMA = ToolSchema(
    name="browser_back",
    description="Navigate back to the previous page in the active browser tab",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[],
)

BROWSER_TABS_SCHEMA = ToolSchema(
    name="browser_tabs",
    description="List, switch, or close tabs in the persistent browser session",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(name="action", type="string", description="'list', 'switch', or 'close'", required=False, default="list"),
        ToolParameter(name="tab_id_or_index", type="string", description="Tab ID or 1-based index", required=False, default=""),
    ],
)

BROWSER_WAIT_SCHEMA = ToolSchema(
    name="browser_wait",
    description="Wait for page updates or expected text in the active browser tab",
    permission_level=PermissionLevel.READ_ONLY,
    parameters=[
        ToolParameter(name="text", type="string", description="Optional text to wait for", required=False, default=""),
        ToolParameter(name="timeout_ms", type="integer", description="Timeout in milliseconds (default: 5000)", required=False, default=5000),
    ],
)

BROWSER_SCREENSHOT_SCHEMA = ToolSchema(
    name="browser_screenshot",
    description="Capture an in-memory screenshot of the active browser page for UI preview",
    permission_level=PermissionLevel.READ_ONLY,
    parameters=[],
)

BROWSER_CONFIRM_SUBMIT_SCHEMA = ToolSchema(
    name="browser_confirm_submit",
    description="Execute a consequential final submission (place order, payment, booking, form submission) requiring explicit user confirmation",
    permission_level=PermissionLevel.CONFIRMATION_REQUIRED,
    parameters=[
        ToolParameter(name="target", type="string", description="Submit/Order/Pay button ref or visible text", required=True),
        ToolParameter(name="summary", type="string", description="Complete order/booking/form summary shown to user before approval", required=False, default=""),
    ],
)
