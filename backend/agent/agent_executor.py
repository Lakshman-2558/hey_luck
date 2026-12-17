"""Agent Executor for step-by-step execution, observation, and verification of Plans."""

from __future__ import annotations

import time
from typing import Any

from pydantic import BaseModel, Field

from backend.agent.goal_model import Goal, GoalStatus
from backend.agent.plan_model import Plan, PlanStep, StepStatus
from backend.agent.plan_validator import PlanValidator
from backend.agent.replanner import Replanner
from backend.core.logging import get_logger
from backend.tools.execution_context import ExecutionContext
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import ToolRequest, ToolResult

logger = get_logger(__name__)


class AgentExecutionSummary(BaseModel):
    """Structured summary returned after plan execution."""

    goal_id: str = Field(..., description="ID of goal executed")
    plan_id: str = Field(..., description="ID of plan executed")
    success: bool = Field(..., description="Whether entire plan completed successfully")
    executed_steps_count: int = Field(default=0, description="Total steps executed")
    summary_text: str = Field(..., description="Human-readable outcome summary")
    needs_confirmation: bool = Field(
        default=False, description="Whether plan paused for user confirmation"
    )
    confirmation_prompt: str | None = Field(
        default=None, description="Prompt to speak/show if confirmation required"
    )
    execution_time_ms: float = Field(default=0.0, description="Total execution time in ms")
    final_plan: Any | None = Field(default=None, description="Final executed plan (after any internal replanning)")


class AgentExecutor:
    """Orchestrates closed-loop plan execution: PLAN -> ACTION -> OBSERVE -> VERIFY.

    Handles safe bounded retries, preserves completed work, blocks destructive retries,
    and coordinates dynamic replanning when verification fails.
    """

    def __init__(
        self,
        tool_executor: ToolExecutor | None = None,
        plan_validator: PlanValidator | None = None,
        max_execution_time_seconds: float = 30.0,
        vision_service: Any | None = None,
        replanner: Replanner | None = None,
    ) -> None:
        self._tool_executor = tool_executor or ToolExecutor(registry=ToolRegistry())
        self._validator = plan_validator or PlanValidator(tool_registry=getattr(self._tool_executor, "registry", None))
        self.max_execution_time_seconds = max_execution_time_seconds
        self._vision_service = vision_service
        self._replanner = replanner

    @property
    def vision_service(self) -> Any | None:
        return self._vision_service

    @property
    def replanner(self) -> Replanner | None:
        return self._replanner

    def observe_desktop(
        self,
        *,
        force: bool = False,
        capture_active_window: bool = False,
    ) -> Any | None:
        """Observe desktop state on-demand and update ExecutionContext."""
        if not self._vision_service:
            return None
        try:
            obs = self._vision_service.observe_screen(capture_active_window=capture_active_window)
            ExecutionContext.get_instance().set_screen_observation(obs)
            return obs
        except Exception as exc:
            logger.warning("AgentExecutor observe_desktop failed: %s", exc)
            return None

    def execute_plan(
        self,
        goal: Goal,
        plan: Plan,
        confirmed: bool = False,
        auth_context: Any | None = None,
    ) -> AgentExecutionSummary:
        """Executes a validated Plan step-by-step: ACTION -> OBSERVE -> VERIFY -> RECOVER/RETRY -> REPLAN."""
        start_time = time.perf_counter()
        ctx = ExecutionContext.get_instance()

        # 1. Validate Plan before execution
        val_result = self._validator.validate_plan(plan)
        if not val_result.valid:
            goal.mark_failed(val_result.error or "Plan validation failed.")
            elapsed = (time.perf_counter() - start_time) * 1000
            return AgentExecutionSummary(
                goal_id=goal.id,
                plan_id=plan.id,
                success=False,
                summary_text=f"Plan validation failed: {val_result.error}",
                execution_time_ms=elapsed,
            )

        goal.mark_running()
        executed_count = 0
        replan_count = 0
        step_summaries: list[str] = []

        # 2. Execution Loop
        while not plan.is_complete():
            # Check overall timeout limit
            elapsed_sec = time.perf_counter() - start_time
            if elapsed_sec > self.max_execution_time_seconds:
                goal.mark_failed(f"Agent execution timed out after {self.max_execution_time_seconds}s.")
                step_summaries.append(f"Execution timed out ({self.max_execution_time_seconds}s limit reached).")
                break

            next_step = plan.get_next_executable_step()
            if not next_step:
                # Check for remaining pending steps blocked by failed dependencies
                for step in plan.steps:
                    if step.status == StepStatus.PENDING:
                        step.mark_skipped("Prerequisite dependency step failed or was skipped.")
                        step_summaries.append(f"Step '{step.description}' SKIPPED (dependency failed).")
                break

            # Execute Step via ToolExecutor
            next_step.mark_running()
            executed_count += 1

            # On-demand vision: observe when UI interaction tool requires current screen state
            UI_INTERACTION_TOOLS = {
                "focus_window", "type_text", "press_key", "press_hotkey", "mouse_click", "scroll"
            }
            if self._vision_service and (
                next_step.tool_name in UI_INTERACTION_TOOLS
                or next_step.arguments.get("observe_screen")
            ):
                self.observe_desktop(capture_active_window=True)

            req = ToolRequest(tool_name=next_step.tool_name, arguments=next_step.arguments)
            tool_res = self._tool_executor.execute(req, confirmed=confirmed, auth_context=auth_context)

            # Check for Permission Confirmation Requirement
            if tool_res.metadata.get("needs_confirmation"):
                goal.mark_waiting()
                prompt_text = tool_res.metadata.get(
                    "confirmation_prompt",
                    f"Step '{next_step.description}' requires user confirmation.",
                )
                elapsed = (time.perf_counter() - start_time) * 1000
                return AgentExecutionSummary(
                    goal_id=goal.id,
                    plan_id=plan.id,
                    success=False,
                    executed_steps_count=executed_count,
                    summary_text=f"Plan paused for confirmation: {prompt_text}",
                    needs_confirmation=True,
                    confirmation_prompt=prompt_text,
                    execution_time_ms=elapsed,
                    final_plan=plan,
                )

            # Observation & Step Verification
            if tool_res.success and tool_res.verified:
                next_step.mark_completed(tool_res)
                ctx.record_completed_step(
                    step_id=next_step.id,
                    tool_name=next_step.tool_name,
                    description=next_step.description,
                    tool_result=tool_res,
                    verification=tool_res.metadata,
                )
                step_summaries.append(f"Step '{next_step.description}' SUCCESS: {tool_res.result}")
            else:
                is_destructive = ctx.is_destructive_action(next_step.tool_name, next_step.arguments)
                ctx.record_failed_action(
                    step_id=next_step.id,
                    tool_name=next_step.tool_name,
                    description=next_step.description,
                    error=tool_res.error or tool_res.result or "Action verification unconfirmed",
                    verification=tool_res.metadata,
                )

                recovered = False
                failure_category = str(tool_res.metadata.get("failure_category") or "")
                non_retryable_browser_cats = {
                    "ambiguous_target",
                    "stale_element_ref",
                    "element_disabled",
                    "click_intercepted",
                    "wrong_scroll_container",
                    "input_resolution_failure",
                    "unauthorized",
                    "security_gate",
                }
                # Rule: NEVER blindly retry destructive actions or deterministic targeting/auth failures!
                if is_destructive:
                    logger.warning(
                        "[AGENT_EXECUTOR] Step '%s' (%s) unverified/failed and is DESTRUCTIVE. Refusing blind retry.",
                        next_step.description,
                        next_step.tool_name,
                    )
                    step_summaries.append(
                        f"Step '{next_step.description}' DESTRUCTIVE REFUSAL TO RETRY: {tool_res.error or tool_res.result}"
                    )
                elif failure_category in non_retryable_browser_cats:
                    logger.info(
                        "[AGENT_EXECUTOR] Step '%s' failed with category '%s'; skipping identical retry and escalating to strategy replanner.",
                        next_step.description,
                        failure_category,
                    )
                elif self._is_safe_to_retry(next_step.tool_name, next_step.arguments):
                    logger.info(
                        "[AGENT_EXECUTOR] Step '%s' unverified/failed and is safe/idempotent. Attempting bounded retry (1/1)...",
                        next_step.description,
                    )
                    retry_res = self._tool_executor.execute(req, confirmed=confirmed, auth_context=auth_context)
                    if retry_res.success and retry_res.verified:
                        tool_res = retry_res
                        recovered = True
                        next_step.mark_completed(tool_res)
                        ctx.record_completed_step(
                            step_id=next_step.id,
                            tool_name=next_step.tool_name,
                            description=next_step.description,
                            tool_result=tool_res,
                            verification=tool_res.metadata,
                        )
                        step_summaries.append(f"Step '{next_step.description}' SUCCESS (recovered on retry): {tool_res.result}")

                if not recovered:
                    msg = f"Executed but not verified: {tool_res.result or tool_res.error or 'Action verification unconfirmed'}"
                    next_step.mark_failed(msg, result=tool_res)
                    step_summaries.append(f"Step '{next_step.description}' UNVERIFIED/FAILED: {tool_res.result or tool_res.error}")

                    # Attempt dynamic replanning preserving completed steps from THIS goal
                    if self._replanner:
                        current_goal_completed = [
                            {
                                "step_id": s.id,
                                "tool_name": s.tool_name,
                                "description": s.description,
                            }
                            for s in plan.steps
                            if s.status == StepStatus.COMPLETED
                        ]
                        replan_res = self._replanner.evaluate_and_replan(
                            goal=goal,
                            failed_plan=plan,
                            failed_step=next_step,
                            current_replan_count=replan_count,
                            completed_steps=current_goal_completed,
                            failed_actions=ctx.get_failed_actions(),
                        )
                        if replan_res.should_replan and replan_res.new_plan:
                            replan_count += 1
                            logger.info("[AGENT_EXECUTOR] Swapping in replanned recovery plan (attempt %d)", replan_count)
                            step_summaries.append(f"Replanning triggered (Attempt {replan_count}): {replan_res.reason}")
                            plan = replan_res.new_plan
                            continue
                        else:
                            logger.warning("[AGENT_EXECUTOR] Replanning was not possible: %s", replan_res.reason)
                            step_summaries.append(f"Replanning halted: {replan_res.reason}")
                            for s in plan.steps:
                                if s.status == StepStatus.PENDING:
                                    s.mark_skipped("Prerequisite dependency step failed or was skipped.")
                                    step_summaries.append(f"Step '{s.description}' SKIPPED (dependency failed).")
                            break
                    else:
                        for s in plan.steps:
                            if s.status == StepStatus.PENDING:
                                s.mark_skipped("Prerequisite dependency step failed or was skipped.")
                                step_summaries.append(f"Step '{s.description}' SKIPPED (dependency failed).")
                        break

        # 3. Goal Status Finalization
        if plan.is_successful():
            goal.mark_completed()
            overall_success = True
            final_summary = "Goal completed successfully.\n" + "\n".join(f"- {s}" for s in step_summaries)
        else:
            has_unverified = any(
                s.result and s.result.success and not s.result.verified
                for s in plan.steps
            )
            if has_unverified:
                goal.mark_failed("Goal executed but one or more steps could not be verified.")
                overall_success = False
                final_summary = "Goal executed but not verified.\n" + "\n".join(f"- {s}" for s in step_summaries)
            else:
                goal.mark_failed("One or more steps failed during execution.")
                overall_success = False
                final_summary = "Goal execution incomplete or failed.\n" + "\n".join(f"- {s}" for s in step_summaries)

        elapsed_ms = (time.perf_counter() - start_time) * 1000
        return AgentExecutionSummary(
            goal_id=goal.id,
            plan_id=plan.id,
            success=overall_success,
            executed_steps_count=executed_count,
            summary_text=final_summary,
            execution_time_ms=elapsed_ms,
            final_plan=plan,
        )

    def _is_safe_to_retry(self, tool_name: str, arguments: dict[str, Any] | None = None) -> bool:
        """Determines if a tool is safe for at most ONE bounded retry (non-destructive, idempotent, or read-only)."""
        if ExecutionContext.is_destructive_action(tool_name, arguments):
            return False

        registry = getattr(self._tool_executor, "registry", None)
        if registry and hasattr(registry, "has_tool") and registry.has_tool(tool_name):
            try:
                registered = registry.get(tool_name)
                schema = registered.schema
                from backend.tools.tool_schema import PermissionLevel
                return schema.permission_level in (PermissionLevel.READ_ONLY, PermissionLevel.LOW_RISK)
            except Exception:
                pass
        return True
