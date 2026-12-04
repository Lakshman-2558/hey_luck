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

        # 2. Prevent Auto-Replanning on Permission Rejection
        if failed_step.error_message and ("Permission" in failed_step.error_message or "Confirmation" in failed_step.error_message):
            return ReplanResult(
                should_replan=False,
                reason="Automatic replanning is blocked for permission or user-confirmation rejections.",
            )

        # 3. Check for Destructive Action Failure
        is_destructive = ctx.is_destructive_action(failed_step.tool_name, failed_step.arguments)
        if is_destructive:
            logger.warning(
                "Failed action '%s' was destructive. Replanner will block repeating this destructive action.",
                failed_step.tool_name,
            )

        # 4. Construct Recovery Goal Prompt preserving completed work
        completed_summary = ""
        if actual_completed:
            completed_tools = [f"{s.get('tool_name')}: {s.get('description')}" for s in actual_completed]
            completed_summary = f" (Already completed and verified steps: {'; '.join(completed_tools)}. Do not repeat these completed steps.)"

        destructive_warning = " Never repeat the failed destructive operation." if is_destructive else ""

        recovery_description = (
            f"{goal.description}{completed_summary} (Note: Previous attempt using '{failed_step.tool_name}' failed "
            f"or was unverified: '{failed_step.error_message}'. Avoid repeating this failure.{destructive_warning})"
        )

        recovery_goal = Goal(
            description=recovery_description,
            priority=goal.priority,
            metadata={
                "parent_goal_id": goal.id,
                "replan_count": current_replan_count + 1,
                "preserved_completed_count": len(actual_completed),
            },
        )

        try:
            new_plan = self._planner.create_plan(recovery_goal)

            # 5. Filter out steps from new_plan that match already completed steps (preserve completed work)
            filtered_steps: list[PlanStep] = []
            for step in new_plan.steps:
                already_done = any(
                    comp.get("tool_name") == step.tool_name and comp.get("description") == step.description
                    for comp in actual_completed
                )
                if not already_done:
                    filtered_steps.append(step)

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
