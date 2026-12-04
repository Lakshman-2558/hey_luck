"""Tests for closed-loop execution: ACTION -> OBSERVE -> VERIFY -> RECOVER/RETRY -> REPLAN."""

import unittest
from unittest.mock import MagicMock, patch

from backend.agent.agent_executor import AgentExecutor
from backend.agent.goal_model import Goal
from backend.agent.plan_model import Plan, PlanStep, StepStatus
from backend.agent.replanner import Replanner, ReplanResult
from backend.tools.execution_context import ExecutionContext
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import PermissionLevel, ToolResult, ToolSchema


class TestActionObserveVerify(unittest.TestCase):
    def setUp(self) -> None:
        ExecutionContext.reset_instance()
        self.ctx = ExecutionContext.get_instance()
        self.registry = ToolRegistry()
        self.tool_executor = ToolExecutor(registry=self.registry)

    def test_successful_action_observe_verify_flow(self) -> None:
        """Step execution with positive verification records step as complete in ExecutionContext."""
        mock_handler = MagicMock(return_value=ToolResult(
            success=True,
            tool_name="get_time",
            result="Current time is 10:00 AM",
            verified=True,
            metadata={"source": "system_clock"},
        ))
        schema = ToolSchema(name="get_time", description="get time", permission_level=PermissionLevel.READ_ONLY, parameters=[])
        self.registry.register(schema, mock_handler)

        executor = AgentExecutor(tool_executor=self.tool_executor)
        goal = Goal(description="Check the current time")
        step = PlanStep(id="step_1", description="Get the time", tool_name="get_time", arguments={})
        plan = Plan(id="plan_1", goal_id=goal.id, steps=[step])

        summary = executor.execute_plan(goal, plan)
        self.assertTrue(summary.success)
        self.assertEqual(step.status, StepStatus.COMPLETED)

        # ExecutionContext must contain the verified completed step
        completed = self.ctx.get_completed_steps()
        self.assertEqual(len(completed), 1)
        self.assertEqual(completed[0]["step_id"], "step_1")
        self.assertEqual(completed[0]["tool_name"], "get_time")
        self.assertTrue(completed[0]["verified"])

    def test_safe_idempotent_action_recovers_on_retry(self) -> None:
        """Unverified idempotent action performs at most ONE bounded retry, succeeding if retry verifies."""
        call_count = 0
        def flaky_handler(**kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return ToolResult(
                    success=True,
                    tool_name="read_sensor",
                    result="Sensor reading inconclusive",
                    verified=False,
                    metadata={"status": "unverified"},
                )
            return ToolResult(
                success=True,
                tool_name="read_sensor",
                result="Sensor reading verified: 42",
                verified=True,
                metadata={"status": "verified"},
            )

        schema = ToolSchema(name="read_sensor", description="read sensor", permission_level=PermissionLevel.READ_ONLY, parameters=[])
        self.registry.register(schema, flaky_handler)

        executor = AgentExecutor(tool_executor=self.tool_executor)
        goal = Goal(description="Read temperature sensor")
        step = PlanStep(id="step_read", description="Read sensor", tool_name="read_sensor", arguments={})
        plan = Plan(id="plan_sensor", goal_id=goal.id, steps=[step])

        summary = executor.execute_plan(goal, plan)
        self.assertTrue(summary.success)
        self.assertEqual(call_count, 2)
        self.assertEqual(step.status, StepStatus.COMPLETED)

        completed = self.ctx.get_completed_steps()
        self.assertEqual(len(completed), 1)
        self.assertEqual(completed[0]["step_id"], "step_read")

    def test_destructive_action_refuses_blind_retry(self) -> None:
        """Destructive action that fails verification must NEVER be retried blindly."""
        call_count = 0
        def destructive_handler(**kwargs):
            nonlocal call_count
            call_count += 1
            return ToolResult(
                success=False,
                tool_name="close_application",
                error="Application close dialog blocked or unconfirmed",
                verified=False,
                metadata={"status": "unverified"},
            )

        schema = ToolSchema(name="close_application", description="close app", permission_level=PermissionLevel.LOW_RISK, parameters=[])
        self.registry.register(schema, destructive_handler)

        executor = AgentExecutor(tool_executor=self.tool_executor)
        goal = Goal(description="Close application safely")
        step = PlanStep(id="step_close", description="Close app", tool_name="close_application", arguments={"application": "word"})
        plan = Plan(id="plan_close", goal_id=goal.id, steps=[step])

        summary = executor.execute_plan(goal, plan)
        self.assertFalse(summary.success)
        # MUST ONLY BE CALLED ONCE: blind retry is prohibited for destructive actions!
        self.assertEqual(call_count, 1)
        self.assertEqual(step.status, StepStatus.FAILED)

        # Recorded as a failed action
        failed_actions = self.ctx.get_failed_actions()
        self.assertEqual(len(failed_actions), 1)
        self.assertEqual(failed_actions[0]["step_id"], "step_close")

    def test_unverified_action_triggers_replanning_and_preserves_completed_work(self) -> None:
        """When step 2 fails verification, step 1 is preserved and Replanner continues from recovery point."""
        # Step 1 handler succeeds
        def step1_handler(**kwargs):
            return ToolResult(success=True, tool_name="open_notes", result="Notes opened", verified=True)

        # Step 2 handler fails verification
        def step2_handler(**kwargs):
            return ToolResult(success=True, tool_name="type_notes", result="Text unverified", verified=False)

        # Step 3 alternative handler succeeds
        def step3_handler(**kwargs):
            return ToolResult(success=True, tool_name="append_notes_file", result="Notes written to disk", verified=True)

        self.registry.register(ToolSchema(name="open_notes", description="open", permission_level=PermissionLevel.LOW_RISK, parameters=[]), step1_handler)
        self.registry.register(ToolSchema(name="type_notes", description="type", permission_level=PermissionLevel.LOW_RISK, parameters=[]), step2_handler)
        self.registry.register(ToolSchema(name="append_notes_file", description="write file", permission_level=PermissionLevel.LOW_RISK, parameters=[]), step3_handler)

        mock_replanner = MagicMock(spec=Replanner)
        # Mock recovery plan that uses append_notes_file
        recovery_step = PlanStep(id="step_rec", description="Append notes to file", tool_name="append_notes_file", arguments={})
        recovery_plan = Plan(id="plan_recovery", goal_id="goal_notes", steps=[recovery_step])
        mock_replanner.evaluate_and_replan.return_value = ReplanResult(
            should_replan=True,
            new_plan=recovery_plan,
            reason="Recovered by appending directly to file",
        )

        executor = AgentExecutor(tool_executor=self.tool_executor, replanner=mock_replanner)
        goal = Goal(id="goal_notes", description="Take notes")
        step1 = PlanStep(id="s1", description="Open notes app", tool_name="open_notes", arguments={})
        step2 = PlanStep(id="s2", description="Type notes text", tool_name="type_notes", arguments={})
        initial_plan = Plan(id="plan_init", goal_id=goal.id, steps=[step1, step2])

        summary = executor.execute_plan(goal, initial_plan)
        self.assertTrue(summary.success)

        # Completed steps in ExecutionContext must preserve BOTH step 1 and recovery step!
        completed = self.ctx.get_completed_steps()
        self.assertEqual(len(completed), 2)
        self.assertEqual(completed[0]["step_id"], "s1")
        self.assertEqual(completed[1]["step_id"], "step_rec")

        # Replanner was called with completed_steps
        mock_replanner.evaluate_and_replan.assert_called_once()
        call_kwargs = mock_replanner.evaluate_and_replan.call_args.kwargs
        self.assertIn("completed_steps", call_kwargs)
        self.assertEqual(len(call_kwargs["completed_steps"]), 1)
        self.assertEqual(call_kwargs["completed_steps"][0]["tool_name"], "open_notes")


if __name__ == "__main__":
    unittest.main()
