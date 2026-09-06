"""Agent Orchestrator connecting Goal, Planner, PlanValidator, AgentExecutor, Replanner, and Gemini."""

from __future__ import annotations

from backend.agent.agent_executor import AgentExecutionSummary, AgentExecutor
from backend.agent.goal_model import Goal, GoalStatus
from backend.agent.plan_model import Plan, StepStatus
from backend.agent.plan_validator import PlanValidator
from backend.agent.planner import Planner, PlannerError
from backend.agent.replanner import Replanner
from backend.core.logging import get_logger
from backend.services.gemini_service import GeminiService, GeminiServiceError
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry

logger = get_logger(__name__)


class AgentOrchestrator:
    """End-to-end manager for multi-step goals (Goal ➔ Plan ➔ Validate ➔ Execute ➔ Replan ➔ Voice Response)."""

    def __init__(
        self,
        planner: Planner | None = None,
        validator: PlanValidator | None = None,
        executor: AgentExecutor | None = None,
        replanner: Replanner | None = None,
        gemini_service: GeminiService | None = None,
        tool_registry: ToolRegistry | None = None,
    ) -> None:
        from backend.tools.tools import register_default_tools
        self._registry = tool_registry or register_default_tools(ToolRegistry())
        self._gemini = gemini_service or GeminiService()
        self._planner = planner or Planner(gemini_service=self._gemini, tool_registry=self._registry)
        self._validator = validator or PlanValidator(tool_registry=self._registry)
        self._executor = executor or AgentExecutor(
            tool_executor=ToolExecutor(registry=self._registry),
            plan_validator=self._validator,
        )
        self._replanner = replanner or Replanner(planner=self._planner)

    def process_goal_request(
        self,
        user_request: str,
        *,
        confirmed: bool = False,
        context_brief: str | None = None,
    ) -> tuple[str, Goal, Plan | None]:
        """Processes a multi-step goal request end-to-end, returning (natural_voice_response, Goal, Plan)."""
        goal = Goal(description=user_request)

        # 1. Generate Structured Plan
        try:
            plan = self._planner.create_plan(goal)
        except PlannerError as exc:
            goal.mark_failed(str(exc))
            error_msg = f"I couldn't create a plan for that request: {exc}"
            return error_msg, goal, None

        # 2. Validate Plan
        val_res = self._validator.validate_plan(plan)
        if not val_res.valid:
            goal.mark_failed(val_res.error or "Plan validation failed.")
            error_msg = f"I cannot execute that plan safely: {val_res.error}"
            return error_msg, goal, plan

        # 3. Execute Plan
        summary = self._executor.execute_plan(goal, plan, confirmed=confirmed)

        # Handle Paused Execution (User Confirmation Required)
        if summary.needs_confirmation:
            prompt_text = summary.confirmation_prompt or "This action requires your confirmation. Do you want to proceed?"
            return prompt_text, goal, plan

        # 4. Replanning Evaluation (If Execution Failed)
        if not summary.success and plan.has_failures():
            failed_step = next((s for s in plan.steps if s.status == StepStatus.FAILED), None)
            if failed_step:
                replan_res = self._replanner.evaluate_and_replan(
                    goal=goal,
                    failed_plan=plan,
                    failed_step=failed_step,
                    current_replan_count=0,
                )
                if replan_res.should_replan and replan_res.new_plan:
                    logger.info("Executing alternative recovery plan for goal '%s'...", goal.id)
                    summary = self._executor.execute_plan(goal, replan_res.new_plan, confirmed=confirmed)
                    plan = replan_res.new_plan

        # 5. Synthesize Natural Voice Response using Gemini
        followup_prompt = (
            f"User goal: '{user_request}'. Execution outcome:\n{summary.summary_text}\n"
            "Synthesize a clear, warm, concise 1-2 sentence voice reply summarizing what happened."
        )

        try:
            gemini_res = self._gemini.generate_reply(
                followup_prompt,
                memory_brief=context_brief,
            )
            final_voice_text = gemini_res[0] if isinstance(gemini_res, tuple) else gemini_res
        except GeminiServiceError:
            final_voice_text = summary.summary_text

        if not final_voice_text:
            final_voice_text = "Goal processing complete."

        return final_voice_text, goal, plan
