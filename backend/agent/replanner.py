"""Replanner for failure evaluation and dynamic plan recovery."""

from __future__ import annotations

from pydantic import BaseModel, Field

from backend.agent.goal_model import Goal
from backend.agent.plan_model import Plan, PlanStep, StepStatus
from backend.agent.planner import Planner, PlannerError
from backend.core.logging import get_logger

logger = get_logger(__name__)


class ReplanResult(BaseModel):
    """Outcome of a replanning evaluation."""

    should_replan: bool = Field(..., description="Whether a new recovery plan was successfully created")
    new_plan: Plan | None = Field(default=None, description="Alternative Plan if replanning succeeded")
    reason: str = Field(default="", description="Explanation of replanning decision")


class Replanner:
    """Evaluates failed steps in an Agent Plan and constructs safe alternative recovery plans."""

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
    ) -> ReplanResult:
        """Evaluates a failure and attempts to construct an alternative recovery plan."""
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

        # 3. Construct Alternative Recovery Goal Prompt
        recovery_description = (
            f"{goal.description} (Note: Previous attempt using '{failed_step.tool_name}' failed "
            f"with error: '{failed_step.error_message}'. Avoid repeating this failure)."
        )

        recovery_goal = Goal(
            description=recovery_description,
            priority=goal.priority,
            metadata={"parent_goal_id": goal.id, "replan_count": current_replan_count + 1},
        )

        try:
            new_plan = self._planner.create_plan(recovery_goal)
            if new_plan.steps and not self._is_identical_failing_plan(new_plan, failed_step):
                logger.info("Replanning successful for goal '%s' (Attempt %s).", goal.id, current_replan_count + 1)
                return ReplanResult(
                    should_replan=True,
                    new_plan=new_plan,
                    reason=f"Alternative recovery plan created (Attempt {current_replan_count + 1}).",
                )
            else:
                return ReplanResult(
                    should_replan=False,
                    reason="Planner generated an identical failing step structure. Halting recovery.",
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
