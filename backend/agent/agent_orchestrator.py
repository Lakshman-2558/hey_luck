"""Agent Orchestrator connecting Goal, Planner, PlanValidator, AgentExecutor, Replanner, and Gemini."""

from __future__ import annotations

from contextlib import nullcontext
from typing import Any

from backend.agent.agent_executor import AgentExecutionSummary, AgentExecutor
from backend.agent.goal_model import Goal, GoalStatus
from backend.agent.plan_model import Plan, StepStatus
from backend.agent.plan_validator import PlanValidator
from backend.agent.planner import Planner, PlannerError
from backend.agent.replanner import Replanner
from backend.ai import AIProvider, AIProviderError, ModelProfileName, build_routing_kwargs, get_ai_manager
from backend.core.language_policy import build_system_language_policy, build_turn_language_directive
from backend.core.logging import get_logger
from backend.tools.execution_context import ExecutionContext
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
        tool_executor: ToolExecutor | None = None,
    ) -> None:
        from backend.tools.tools import register_default_tools
        self._registry = tool_registry or (tool_executor.registry if tool_executor is not None else None) or register_default_tools(ToolRegistry())
        self._provider = ai_provider or gemini_service or get_ai_manager()
        self._planner = planner or Planner(ai_provider=self._provider, tool_registry=self._registry)
        self._validator = validator or PlanValidator(tool_registry=self._registry)
        self._replanner = replanner or Replanner(planner=self._planner)
        self._executor = executor or AgentExecutor(
            tool_executor=tool_executor or ToolExecutor(registry=self._registry),
            plan_validator=self._validator,
            replanner=self._replanner,
        )
        if getattr(self._executor, "_replanner", None) is None:
            self._executor._replanner = self._replanner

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
        auth_context: Any | None = None,
        language: str | None = None,
        session_id: str | None = None,
    ) -> tuple[str, Goal, Plan | None]:
        """Processes a multi-step goal request end-to-end, returning (natural_voice_response, Goal, Plan)."""
        bind_cm = ExecutionContext.bind_session(session_id) if session_id else nullcontext()
        with bind_cm:
            return self._process_goal_request_inner(
                user_request,
                confirmed=confirmed,
                context_brief=context_brief,
                auth_context=auth_context,
                language=language,
            )

    def _process_goal_request_inner(
        self,
        user_request: str,
        *,
        confirmed: bool = False,
        context_brief: str | None = None,
        auth_context: Any | None = None,
        language: str | None = None,
    ) -> tuple[str, Goal, Plan | None]:
        goal = Goal(description=user_request)

        # 1. Generate Structured Plan (passing live browser/execution context when supported)
        try:
            try:
                plan = self._planner.create_plan(goal, context_brief=context_brief)
            except TypeError:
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
        if auth_context is not None:
            summary = self._executor.execute_plan(goal, plan, confirmed=confirmed, auth_context=auth_context)
        else:
            summary = self._executor.execute_plan(goal, plan, confirmed=confirmed)
        if getattr(summary, "final_plan", None) is not None:
            plan = summary.final_plan

        # Handle Paused Execution (User Confirmation Required)
        if summary.needs_confirmation:
            prompt_text = summary.confirmation_prompt or "This action requires your confirmation. Do you want to proceed?"
            return prompt_text, goal, plan

        # 4. Bounded Outer Replanning Loop (respects genuine blockers & confirmation gates)
        replan_count = 0
        max_replans = 2
        while not summary.success and plan.has_failures() and replan_count < max_replans:
            failed_step = next((s for s in plan.steps if s.status == StepStatus.FAILED), None)
            if not failed_step:
                break
            goal_completed = [
                {
                    "step_id": s.id,
                    "tool_name": s.tool_name,
                    "description": s.description,
                }
                for s in plan.steps
                if s.status == StepStatus.COMPLETED
            ]

            logger.info("Evaluating replan for goal '%s' (Attempt %d/%d)...", goal.id, replan_count + 1, max_replans)
            replan_res = self._replanner.evaluate_and_replan(
                goal=goal,
                failed_plan=plan,
                failed_step=failed_step,
                current_replan_count=replan_count,
                completed_steps=goal_completed,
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
            if auth_context is not None:
                recovery_summary = self._executor.execute_plan(
                    goal, replan_res.new_plan, confirmed=confirmed, auth_context=auth_context
                )
            else:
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

        lang_directive = build_turn_language_directive(user_request, language, concise_followup=True)

        if not is_truly_successful:
            if has_unverified:
                followup_prompt = (
                    f"User goal: '{user_request}'. Outcome: The action was dispatched, but its final state could not be verified on screen.\n"
                    f"Details: {summary.summary_text}\n"
                    "Synthesize a warm, concise 1-2 sentence voice reply informing the user that the action was sent "
                    "but could not be directly verified. Do NOT falsely claim the task succeeded or was verified.\n"
                    f"{lang_directive}"
                )
            else:
                followup_prompt = (
                    f"User goal: '{user_request}'. Outcome: Execution failed.\n"
                    f"Details: {summary.summary_text}\n"
                    "Synthesize a warm, concise 1-2 sentence voice reply explaining what failed.\n"
                    f"{lang_directive}"
                )
        else:
            followup_prompt = (
                f"User goal: '{user_request}'. Execution outcome: Completed and verified.\n"
                f"{summary.summary_text}\n"
                "Synthesize a clear, warm, concise 1-2 sentence voice reply confirming completion.\n"
                f"{lang_directive}"
            )

        merged_brief = (
            f"{build_system_language_policy()}\n\n{context_brief}"
            if context_brief
            else build_system_language_policy()
        )
        try:
            ai_res = self._provider.generate_reply(
                followup_prompt,
                memory_brief=merged_brief,
                **build_routing_kwargs(
                    self._provider,
                    profile=ModelProfileName.FAST_CHAT,
                    task_category="goal_synthesis",
                ),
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
