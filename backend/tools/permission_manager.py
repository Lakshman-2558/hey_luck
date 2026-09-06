"""Permission Manager for enforcing safety tiers and user confirmation requirements."""

from __future__ import annotations

from typing import Any

from backend.tools.tool_schema import PermissionLevel, ToolSchema


class PermissionDecision:
    """Represents the security assessment result for a tool execution request."""

    def __init__(
        self,
        allowed: bool,
        needs_confirmation: bool = False,
        reason: str | None = None,
        confirmation_prompt: str | None = None,
    ) -> None:
        self.allowed = allowed
        self.needs_confirmation = needs_confirmation
        self.reason = reason
        self.confirmation_prompt = confirmation_prompt


class PermissionManager:
    """Enforces safety rules based on ToolSchema permission levels."""

    def __init__(self, allow_high_risk: bool = False) -> None:
        self.allow_high_risk = allow_high_risk

    def evaluate(
        self, schema: ToolSchema, arguments: dict[str, Any], confirmed: bool = False
    ) -> PermissionDecision:
        """Evaluates whether a tool invocation is permitted or requires explicit user confirmation."""
        level = schema.permission_level

        if level == PermissionLevel.READ_ONLY:
            return PermissionDecision(allowed=True)

        if level == PermissionLevel.LOW_RISK:
            return PermissionDecision(allowed=True)

        if level == PermissionLevel.CONFIRMATION_REQUIRED:
            if confirmed:
                return PermissionDecision(allowed=True)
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

        if level == PermissionLevel.HIGH_RISK:
            if self.allow_high_risk and confirmed:
                return PermissionDecision(allowed=True)
            return PermissionDecision(
                allowed=False,
                needs_confirmation=False,
                reason=f"High-risk action '{schema.name}' is blocked by security policy.",
            )

        return PermissionDecision(allowed=False, reason="Unknown permission level.")
