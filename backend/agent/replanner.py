"""Replanner for failure evaluation, completed work preservation, and dynamic plan recovery."""

from __future__ import annotations

from typing import Any
from pydantic import BaseModel, Field

from backend.agent.goal_model import Goal
from backend.agent.plan_model import Plan, PlanStep, StepStatus
from backend.agent.planner import Planner, PlannerError
from backend.core.logging import get_logger
from backend.tools.execution_context import ExecutionContext

logger = get_logger(__name__)


class ReplanResult(BaseModel):
    """Outcome of a replanning evaluation."""

    should_replan: bool = Field(..., description="Whether a new recovery plan was successfully created")
    new_plan: Plan | None = Field(default=None, description="Alternative Plan if replanning succeeded")
    reason: str = Field(default="", description="Explanation of replanning decision")


class Replanner:
    """Evaluates failed or unverified steps in an Agent Plan and constructs safe alternative recovery plans.

    Strictly preserves completed and verified work. Never repeats destructive actions blindly.
    """

    def __init__(
        self,
        planner: Planner | None = None,
        max_replan_attempts: int = 2,
    ) -> None:
        self._planner = planner or Planner()
        self.max_replan_attempts = max_replan_attempts

    def evaluate_and_replan(
        self,
        goal: Goal,
        failed_plan: Plan,
        failed_step: PlanStep,
        current_replan_count: int = 0,
        completed_steps: list[dict[str, Any]] | None = None,
        failed_actions: list[dict[str, Any]] | None = None,
    ) -> ReplanResult:
        """Evaluates a failure, preserves completed steps, and attempts to construct an alternative recovery plan."""
        ctx = ExecutionContext.get_instance()
        actual_completed = completed_steps if completed_steps is not None else ctx.get_completed_steps()
        actual_failed = failed_actions if failed_actions is not None else ctx.get_failed_actions()

        # 1. Enforce Replanning Attempt Limit
        if current_replan_count >= self.max_replan_attempts:
            logger.warning("Replanning limit (%s) reached for goal '%s'.", self.max_replan_attempts, goal.id)
            return ReplanResult(
                should_replan=False,
                reason=f"Maximum replan attempts limit ({self.max_replan_attempts}) reached.",
            )

        # 2. Prevent Auto-Replanning on Permission Rejections, Ambiguous Clarification, or Security Gates
        last_meta = getattr(getattr(failed_step, "result", None), "metadata", None) or {}
        failure_category = str(last_meta.get("failure_category") or "")
        if not failure_category and failed_step.error_message:
            from backend.browser.targeting import classify_browser_failure
            if failed_step.tool_name.startswith("browser_"):
                failure_category = classify_browser_failure(failed_step.error_message)

        if failure_category in ("unauthorized", "security_gate"):
            return ReplanResult(
                should_replan=False,
                reason=f"Automatic replanning halted ({failure_category}): explicit user input or authorization required.",
            )
        if failed_step.error_message and any(
            blocker in failed_step.error_message
            for blocker in ("Permission", "Confirmation", "CAPTCHA", "BLACKOUT", "security gate", "pre-existing")
        ):
            return ReplanResult(
                should_replan=False,
                reason="Automatic replanning is blocked for permission or user-confirmation rejections (or security gate blocks).",
            )

        recovery_hint = ""
        if failure_category:
            from backend.browser.targeting import FAILURE_RECOVERY_HINTS
            hint_txt = FAILURE_RECOVERY_HINTS.get(failure_category, "")
            if hint_txt:
                recovery_hint = f" [Recovery strategy for {failure_category}: {hint_txt}]"

        browser_context = ""
        try:
            from backend.browser.session_manager import get_browser_session_manager

            sid = ExecutionContext.get_current_session_id() or "default"
            owner = str(ctx.get_metadata("owner_id") or "local")
            b_mgr = get_browser_session_manager()
            b_state = b_mgr.get_state(session_id=sid, owner_id=owner)
            if b_state is not None and b_state.has_blocker:
                return ReplanResult(
                    should_replan=False,
                    reason=f"Automatic replanning halted by browser security gate: {b_state.blocker_reason}",
                )
            browser_context = b_mgr.format_context_brief(session_id=sid, owner_id=owner)
        except Exception:
            pass

        # 3. Check for Destructive Action Failure
        is_destructive = ctx.is_destructive_action(failed_step.tool_name, failed_step.arguments)
        if is_destructive:
            logger.warning(
                "Failed action '%s' was destructive. Replanner will block repeating this destructive action.",
                failed_step.tool_name,
            )

        # 4. Construct Recovery Goal Prompt preserving completed work without nesting prior notes
        import re
        raw_base = str((goal.metadata or {}).get("original_goal") or goal.description or "")
        base_description = re.split(
            r"\s*\((?:Already completed and verified steps:|Note: Previous attempt)",
            raw_base,
            maxsplit=1,
        )[0].strip() or raw_base

        completed_summary = ""
        if actual_completed:
            completed_tools = [f"{s.get('tool_name')}: {s.get('description')}" for s in actual_completed]
            completed_summary = f" (Already completed and verified steps: {'; '.join(completed_tools)}. Do not repeat these completed steps.)"

        destructive_warning = " Never repeat the failed destructive operation." if is_destructive else ""

        recovery_description = (
            f"{base_description}{completed_summary} (Note: Previous attempt using '{failed_step.tool_name}' failed "
            f"or was unverified: '{failed_step.error_message}'. Use an alternative selector/container/inspection step; "
            f"avoid repeating this failure.{recovery_hint}{destructive_warning})"
        )

        recovery_goal = Goal(
            description=recovery_description,
            priority=goal.priority,
            metadata={
                "parent_goal_id": goal.id,
                "original_goal": base_description,
                "failed_tool": failed_step.tool_name,
                "failed_error": str(failed_step.error_message or "")[:240],
                "replan_count": current_replan_count + 1,
                "preserved_completed_count": len(actual_completed),
            },
        )

        try:
            if browser_context:
                try:
                    new_plan = self._planner.create_plan(recovery_goal, context_brief=browser_context)
                except TypeError:
                    new_plan = self._planner.create_plan(recovery_goal)
            else:
                new_plan = self._planner.create_plan(recovery_goal)

            # 5. Filter out already completed steps and prune dangling dependency IDs cleanly
            filtered_steps: list[PlanStep] = []
            for step in new_plan.steps:
                already_done = any(
                    comp.get("tool_name") == step.tool_name and comp.get("description") == step.description
                    for comp in actual_completed
                )
                if not already_done:
                    filtered_steps.append(step)

            surviving_ids = {s.id for s in filtered_steps}
            for step in filtered_steps:
                if step.dependencies:
                    step.dependencies = [dep for dep in step.dependencies if dep in surviving_ids]

            new_plan.steps = filtered_steps

            if not new_plan.steps:
                return ReplanResult(
                    should_replan=False,
                    reason="All planned recovery steps were already completed. No additional steps required.",
                )

            # 6. Ensure the new plan does not immediately repeat the failing step or a destructive action
            if self._is_identical_failing_plan(new_plan, failed_step):
                return ReplanResult(
                    should_replan=False,
                    reason="Planner generated an identical failing step structure. Halting recovery.",
                )

            if is_destructive and new_plan.steps[0].tool_name == failed_step.tool_name:
                return ReplanResult(
                    should_replan=False,
                    reason="Planner attempted to immediately re-execute a failed destructive action. Refusing recovery.",
                )

            logger.info("Replanning successful for goal '%s' (Attempt %s). Preserved %d completed steps.",
                        goal.id, current_replan_count + 1, len(actual_completed))
            return ReplanResult(
                should_replan=True,
                new_plan=new_plan,
                reason=f"Alternative recovery plan created (Attempt {current_replan_count + 1}). Preserved {len(actual_completed)} completed steps.",
            )
        except PlannerError as exc:
            logger.warning("Replanning failed: %s", exc)
            return ReplanResult(
                should_replan=False,
                reason=f"Failed to generate alternative plan: {exc}",
            )

    def _is_identical_failing_plan(self, new_plan: Plan, failed_step: PlanStep) -> bool:
        """Checks if the new plan begins with the exact same tool and arguments that just failed."""
        if not new_plan.steps:
            return True
        first_step = new_plan.steps[0]
        return (
            first_step.tool_name == failed_step.tool_name
            and first_step.arguments == failed_step.arguments
        )
