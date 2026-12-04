"""Permission Manager for enforcing safety tiers, user confirmations, and security boundaries.

Phase 9: Centralized Privacy, Blackout and Voice Security.
"""

from __future__ import annotations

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
            if schema.name in BLACKOUT_PROHIBITED_TOOLS:
                return PermissionDecision(
                    allowed=False,
                    needs_confirmation=False,
                    reason=f"Tool '{schema.name}' is strictly prohibited in BLACKOUT mode.",
                )

        # 2. Voice Identity Boundary (Rule: Voice identity alone NEVER authorizes sensitive actions)
        if auth_context and auth_context.is_voice_only:
            is_sensitive = (
                level in (PermissionLevel.CONFIRMATION_REQUIRED, PermissionLevel.HIGH_RISK)
                or schema.name == "execute_terminal_command"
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

        # 5. Low-Risk Actions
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
