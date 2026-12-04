"""Agent Orchestrator connecting Goal, Planner, PlanValidator, AgentExecutor, Replanner, and Gemini."""

from __future__ import annotations

from backend.agent.agent_executor import AgentExecutionSummary, AgentExecutor
from backend.agent.goal_model import Goal, GoalStatus
from backend.agent.plan_model import Plan, StepStatus
from backend.agent.plan_validator import PlanValidator
from backend.agent.planner import Planner, PlannerError
from backend.agent.replanner import Replanner
from backend.ai import AIProvider, AIProviderError, get_ai_manager
from backend.core.logging import get_logger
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
        ai_provider: AIProvider | None = None,
        gemini_service: Any | None = None,
        tool_registry: ToolRegistry | None = None,
    ) -> None:
        from backend.tools.tools import register_default_tools
        self._registry = tool_registry or register_default_tools(ToolRegistry())
        self._provider = ai_provider or gemini_service or get_ai_manager()
        self._planner = planner or Planner(ai_provider=self._provider, tool_registry=self._registry)
        self._validator = validator or PlanValidator(tool_registry=self._registry)
        self._executor = executor or AgentExecutor(
            tool_executor=ToolExecutor(registry=self._registry),
            plan_validator=self._validator,
        )
        self._replanner = replanner or Replanner(planner=self._planner)

    @property
    def _gemini(self) -> AIProvider:
        """Backwards compatibility property."""
        return self._provider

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

        # 4. Replanning Evaluation (Bounded Loop up to max_replans=2)
        replan_count = 0
        max_replans = 2
        while not summary.success and plan.has_failures() and replan_count < max_replans:
            failed_step = next((s for s in plan.steps if s.status == StepStatus.FAILED), None)
            if not failed_step:
                break

            logger.info("Evaluating replan for goal '%s' (Attempt %d/%d)...", goal.id, replan_count + 1, max_replans)
            replan_res = self._replanner.evaluate_and_replan(
                goal=goal,
                failed_plan=plan,
                failed_step=failed_step,
                current_replan_count=replan_count,
            )
            replan_count += 1

            if not replan_res.should_replan or not replan_res.new_plan:
                logger.info("Replanner declined or could not generate recovery plan: %s", replan_res.reason)
                break

            # Revalidate every new plan before execution
            new_val = self._validator.validate_plan(replan_res.new_plan)
            if not new_val.valid:
                logger.warning("Recovery plan failed validation: %s", new_val.error)
                goal.mark_failed(f"Recovery plan validation failed: {new_val.error}")
                break

            logger.info("Executing alternative recovery plan for goal '%s'...", goal.id)
            recovery_summary = self._executor.execute_plan(goal, replan_res.new_plan, confirmed=confirmed)
            # Use the final plan and summary only
            plan = replan_res.new_plan
            summary = recovery_summary

            if summary.needs_confirmation:
                prompt_text = summary.confirmation_prompt or "This action requires your confirmation. Do you want to proceed?"
                return prompt_text, goal, plan

        # 5. Synthesize Natural Voice Response
        is_truly_successful = summary.success and (plan is not None and plan.is_successful())

        has_unverified = False
        if plan:
            has_unverified = any(
                s.result is not None and s.result.success and not s.result.verified
                for s in plan.steps
            )

        if not is_truly_successful:
            if has_unverified:
                followup_prompt = (
                    f"User goal: '{user_request}'. Outcome: The action was dispatched, but its final state could not be verified on screen.\n"
                    f"Details: {summary.summary_text}\n"
                    "Synthesize a warm, concise 1-2 sentence voice reply informing the user that the action was sent "
                    "but could not be directly verified. Do NOT falsely claim the task succeeded or was verified."
                )
            else:
                followup_prompt = (
                    f"User goal: '{user_request}'. Outcome: Execution failed.\n"
                    f"Details: {summary.summary_text}\n"
                    "Synthesize a warm, concise 1-2 sentence voice reply explaining what failed."
                )
        else:
            followup_prompt = (
                f"User goal: '{user_request}'. Execution outcome: Completed and verified.\n"
                f"{summary.summary_text}\n"
                "Synthesize a clear, warm, concise 1-2 sentence voice reply confirming completion."
            )

        try:
            ai_res = self._provider.generate_reply(
                followup_prompt,
                memory_brief=context_brief,
            )
            final_voice_text = ai_res[0] if isinstance(ai_res, tuple) else ai_res
        except AIProviderError:
            final_voice_text = summary.summary_text

        if not final_voice_text:
            if is_truly_successful:
                final_voice_text = "Goal completed and verified successfully."
            elif has_unverified:
                final_voice_text = "The action was executed, but could not be directly verified."
            else:
                final_voice_text = "I encountered an issue executing that goal."

        return final_voice_text, goal, plan
