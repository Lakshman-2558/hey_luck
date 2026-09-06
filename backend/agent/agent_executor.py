"""Agent Executor for step-by-step execution, observation, and verification of Plans."""

from __future__ import annotations

import time
from typing import Any

from pydantic import BaseModel, Field

from backend.agent.goal_model import Goal, GoalStatus
from backend.agent.plan_model import Plan, PlanStep, StepStatus
from backend.agent.plan_validator import PlanValidator
from backend.core.logging import get_logger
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


class AgentExecutor:
    """Orchestrates step-by-step plan execution, observations, and verification.

    MUST NOT execute tools directly; dispatches exclusively to ToolExecutor.
    """

    def __init__(
        self,
        tool_executor: ToolExecutor | None = None,
        plan_validator: PlanValidator | None = None,
        max_execution_time_seconds: float = 30.0,
    ) -> None:
        self._tool_executor = tool_executor or ToolExecutor(registry=ToolRegistry())
        self._validator = plan_validator or PlanValidator()
        self.max_execution_time_seconds = max_execution_time_seconds

    def execute_plan(
        self, goal: Goal, plan: Plan, confirmed: bool = False
    ) -> AgentExecutionSummary:
        """Executes a validated Plan step-by-step, observing and verifying results."""
        start_time = time.perf_counter()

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

            req = ToolRequest(tool_name=next_step.tool_name, arguments=next_step.arguments)
            tool_res = self._tool_executor.execute(req, confirmed=confirmed)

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
                )

            # Observation & Step Verification
            if tool_res.success:
                next_step.mark_completed(tool_res)
                step_summaries.append(f"Step '{next_step.description}' SUCCESS: {tool_res.result}")
            else:
                next_step.mark_failed(tool_res.error or "Tool execution error", result=tool_res)
                step_summaries.append(f"Step '{next_step.description}' FAILED: {tool_res.error}")

        # 3. Goal Status Finalization
        if plan.is_successful():
            goal.mark_completed()
            overall_success = True
            final_summary = "Goal completed successfully.\n" + "\n".join(f"- {s}" for s in step_summaries)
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
        )
