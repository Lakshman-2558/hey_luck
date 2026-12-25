"""Permission Manager for enforcing safety tiers, user confirmations, and security boundaries.

Phase 9: Centralized Privacy, Blackout and Voice Security.
"""

from __future__ import annotations

import re
from typing import Any

from backend.security.manager import SecurityManager, get_security_manager
from backend.security.types import AuthContext
from backend.tools.tool_schema import PermissionLevel, ToolSchema

# Tools strictly prohibited from executing under BLACKOUT privacy mode
BLACKOUT_PROHIBITED_TOOLS = {
    "start_camera",
    "stop_camera",
    "capture_camera_frame",
    "analyze_camera_frame",
    "list_cameras",
    "take_screenshot",
    "analyze_screen",
    "read_screen_text",
    "get_active_window",
    "capture_audio",
    "record_audio",
    "start_audio_recording",
    "execute_terminal_command",
    "open_website",
    "search_web",
    "research_web",
    "open_browser",
    "navigate_browser",
    "search_youtube_and_play",
    "open_google_maps_directions",
    "search_amazon",
    "browser_open",
    "browser_inspect",
    "browser_select_result",
    "browser_click",
    "browser_type",
    "browser_select_option",
    "browser_scroll",
    "browser_back",
    "browser_tabs",
    "browser_wait",
    "browser_screenshot",
    "browser_confirm_submit",
    "send_email",
    "modify_email_labels",
    "create_email_draft",
    "search_emails",
    "read_email",
    "list_calendar_events",
    "get_calendar_event",
    "create_calendar_event",
    "update_calendar_event",
    "delete_calendar_event",
    "train_search",
    "train_get_status",
    "train_get_tracking",
    "train_start_tracking",
}


class PermissionDecision:
    """Represents the security assessment result for a tool execution request."""

    def __init__(
        self,
        allowed: bool,
        needs_confirmation: bool = False,
        reason: str | None = None,
        confirmation_prompt: str | None = None,
        needs_device_auth: bool = False,
    ) -> None:
        self.allowed = allowed
        self.needs_confirmation = needs_confirmation
        self.reason = reason
        self.confirmation_prompt = confirmation_prompt
        self.needs_device_auth = needs_device_auth


class PermissionManager:
    """Enforces safety rules based on ToolSchema permission levels and SecurityManager policy."""

    def __init__(
        self,
        allow_high_risk: bool = False,
        security_manager: SecurityManager | None = None,
    ) -> None:
        self.allow_high_risk = allow_high_risk
        self._security_manager = security_manager

    @property
    def security_manager(self) -> SecurityManager:
        return self._security_manager or get_security_manager()

    def evaluate(
        self,
        schema: ToolSchema,
        arguments: dict[str, Any],
        confirmed: bool = False,
        auth_context: AuthContext | None = None,
    ) -> PermissionDecision:
        """Evaluates whether a tool invocation is permitted or requires explicit user confirmation/device auth."""
        sec_mgr = self.security_manager
        level = schema.permission_level

        # 1. Absolute BLACKOUT Enforcement (Overrides any previous confirmation)
        if sec_mgr.is_blackout:
            if (
                schema.name in BLACKOUT_PROHIBITED_TOOLS
                or schema.name.startswith("mcp__")
                or level
                in (
                    PermissionLevel.CONFIRMATION_REQUIRED,
                    PermissionLevel.HIGH_RISK,
                )
            ):
                return PermissionDecision(
                    allowed=False,
                    needs_confirmation=False,
                    reason=f"Tool '{schema.name}' is strictly prohibited in BLACKOUT mode.",
                )

        # Resolve semantic context for browser actions (resolves e12 refs -> element label/role/container)
        resolved_browser_label = ""
        resolved_browser_url = ""
        browser_sensitive_match = ""
        browser_cart_conflict_reason = ""
        is_browser_sensitive = False
        if schema.name in ("browser_click", "browser_type", "browser_select_option"):
            from backend.browser.security import is_sensitive_browser_action
            from backend.tools.execution_context import ExecutionContext

            target_txt = str(arguments.get("target") or "")
            label_parts = [target_txt]
            cart_info: dict[str, Any] = {}
            try:
                from backend.browser.session_manager import get_browser_session_manager

                sid = ExecutionContext.get_current_session_id() or "default"
                ctx = ExecutionContext.get_instance(sid)
                owner_id = str(ctx.get_metadata("owner_id") or "local")
                b_mgr = get_browser_session_manager()
                el = b_mgr.resolve_element_ref(target_txt, session_id=sid, owner_id=owner_id)
                if el is not None:
                    for part in (el.name, el.text, el.placeholder, el.href, el.role):
                        if part:
                            label_parts.append(str(part))
                entry = b_mgr.get_entry(session_id=sid, owner_id=owner_id)
                if entry is not None:
                    resolved_browser_url = str(entry.state.current_url or "")
                    modals_txt = " ".join(entry.last_observation.modals) if entry.last_observation else ""
                    combined_low = " ".join(label_parts).lower()
                    # Detect restaurant / cart replacement modal or checkout with pre-existing mismatched cart
                    if entry.last_observation and modals_txt:
                        if any(k in modals_txt.lower() for k in ("replace cart", "start afresh", "items from another restaurant", "already has items")):
                            if any(tok in combined_low for tok in ("yes", "replace", "fresh", "ok", "confirm", "continue", "proceed", "clear")):
                                browser_cart_conflict_reason = "Modal asks to replace existing cart items"
                    cart_info = b_mgr.get_cart_ownership_summary(session_id=sid, owner_id=owner_id)
                    if (
                        "checkout" in combined_low
                        and cart_info.get("has_preexisting_items")
                        and cart_info.get("requested_items")
                        and not cart_info.get("has_requested_addition")
                    ):
                        browser_cart_conflict_reason = (
                            f"Cart contains pre-existing items {cart_info['baseline_cart_items']} "
                            f"without requested items {cart_info['requested_items']}"
                        )
            except Exception:
                pass

            resolved_browser_label = " ".join(p.strip() for p in label_parts if p and p.strip())
            is_submit = schema.name == "browser_type" and bool(arguments.get("submit"))
            sens = False
            matched = ""
            for cand in [*label_parts, resolved_browser_label]:
                c_clean = str(cand or "").strip()
                if not c_clean:
                    continue
                s_ok, s_match = is_sensitive_browser_action(
                    action_text=c_clean,
                    element_name=c_clean,
                    url=resolved_browser_url,
                )
                if s_ok:
                    sens = True
                    matched = s_match
                    break
            if not sens and cart_info.get("current_cart_items"):
                c_words = set(re.findall(r"[a-z0-9]+", resolved_browser_label.lower()))
                if c_words & {"remove", "delete"}:
                    sens = True
                    matched = "remove/delete cart item"
            if sens or browser_cart_conflict_reason or (is_submit and any(w in resolved_browser_label.lower() for w in ("order", "payment", "pay", "checkout"))):
                is_browser_sensitive = True
                browser_sensitive_match = matched or browser_cart_conflict_reason or resolved_browser_label

        # 2. Voice Identity Boundary (Rule: Voice identity alone NEVER authorizes sensitive actions)
        if auth_context and auth_context.is_voice_only:
            is_sensitive = (
                level in (PermissionLevel.CONFIRMATION_REQUIRED, PermissionLevel.HIGH_RISK)
                or schema.name == "execute_terminal_command"
                or is_browser_sensitive
            )
            if is_sensitive:
                prompt = (
                    f"Action '{schema.name}' requires explicit secondary confirmation. "
                    f"Voice identity alone cannot authorize sensitive actions."
                )
                return PermissionDecision(
                    allowed=False,
                    needs_confirmation=True,
                    reason="Voice identity alone cannot authorize sensitive actions.",
                    confirmation_prompt=prompt,
                )

        # 3. Read-Only Actions
        if level == PermissionLevel.READ_ONLY:
            return PermissionDecision(allowed=True)

        # 4. Destructive Terminal Commands
        if schema.name == "execute_terminal_command":
            cmd = str(arguments.get("command", "")).strip().lower()
            destructive_tokens = ("rmdir", "rd ", "del ", "erase ", "format", "rm -rf", "drop ")
            if any(token in cmd for token in destructive_tokens):
                if confirmed:
                    return PermissionDecision(allowed=True)
                prompt = (
                    f"Destructive terminal command '{arguments.get('command')}' requires explicit confirmation. "
                    f"Do you want to proceed?"
                )
                return PermissionDecision(
                    allowed=False,
                    needs_confirmation=True,
                    reason="Confirmation required for destructive terminal action.",
                    confirmation_prompt=prompt,
                )

        # 5. Consequential Browser Mutation Guard (Place order, payment, cart removal/replacement, checkout)
        if is_browser_sensitive:
            if confirmed:
                return PermissionDecision(allowed=True)
            prompt = (
                f"Sensitive browser action ('{browser_sensitive_match}') requires your explicit confirmation. "
                "Do you want to proceed?"
            )
            return PermissionDecision(
                allowed=False,
                needs_confirmation=True,
                reason="Explicit confirmation required for sensitive browser submission or cart change.",
                confirmation_prompt=prompt,
            )

        # 6. Low-Risk Actions
        if level == PermissionLevel.LOW_RISK:
            return PermissionDecision(allowed=True)

        # 6. Actions Requiring Confirmation
        if level == PermissionLevel.CONFIRMATION_REQUIRED:
            if confirmed:
                return PermissionDecision(allowed=True)

            # Explicit UI camera permission check: do not require a second conversational confirmation
            if schema.name == "start_camera":
                try:
                    from backend.tools.tools.camera_tools import get_camera_service
                    cam_svc = get_camera_service()
                    if cam_svc.has_permission():
                        return PermissionDecision(allowed=True)
                except Exception:
                    pass

            prompt = (
                f"Tool '{schema.name}' requires your confirmation before proceeding with "
                f"arguments: {arguments}. Do you want to continue?"
            )
            return PermissionDecision(
                allowed=False,
                needs_confirmation=True,
                reason="Confirmation required for sensitive action.",
                confirmation_prompt=prompt,
            )

        # 7. High-Risk Actions & Device Authentication
        if level == PermissionLevel.HIGH_RISK:
            # Device authentication check if configured
            if sec_mgr.authenticator.required_for_high_risk:
                if not (auth_context and auth_context.device_authenticated):
                    return PermissionDecision(
                        allowed=False,
                        needs_confirmation=False,
                        needs_device_auth=True,
                        reason=f"High-risk action '{schema.name}' requires device authentication.",
                    )

            if self.allow_high_risk and confirmed:
                return PermissionDecision(allowed=True)

            return PermissionDecision(
                allowed=False,
                needs_confirmation=False,
                reason=f"High-risk action '{schema.name}' is blocked by security policy.",
            )

        return PermissionDecision(allowed=False, reason="Unknown permission level.")
