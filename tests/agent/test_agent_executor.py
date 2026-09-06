"""Unit tests for backend.agent.agent_executor."""

import unittest
from backend.agent.agent_executor import AgentExecutor
from backend.agent.goal_model import Goal, GoalStatus
from backend.agent.plan_model import Plan, PlanStep, StepStatus
from backend.agent.plan_validator import PlanValidator
from backend.tools.permission_manager import PermissionManager
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tools import register_default_tools


class TestAgentExecutor(unittest.TestCase):
    def setUp(self):
        self.registry = ToolRegistry()
        register_default_tools(self.registry)
        self.tool_executor = ToolExecutor(
            registry=self.registry,
            permission_manager=PermissionManager(),
        )
        self.plan_validator = PlanValidator(tool_registry=self.registry)
        self.agent_executor = AgentExecutor(
            tool_executor=self.tool_executor,
            plan_validator=self.plan_validator,
            max_execution_time_seconds=2.0,
        )

    def test_successful_multi_step_execution(self):
        goal = Goal(description="Get time and date")
        step1 = PlanStep(id="step_1", description="Get time", tool_name="get_time")
        step2 = PlanStep(
            id="step_2", description="Get date", tool_name="get_date", dependencies=["step_1"]
        )
        plan = Plan(goal_id=goal.id, steps=[step1, step2])

        summary = self.agent_executor.execute_plan(goal, plan)

        self.assertTrue(summary.success)
        self.assertEqual(summary.executed_steps_count, 2)
        self.assertEqual(goal.status, GoalStatus.COMPLETED)
        self.assertEqual(step1.status, StepStatus.COMPLETED)
        self.assertEqual(step2.status, StepStatus.COMPLETED)

    def test_step_failure_skips_dependent_steps(self):
        goal = Goal(description="Read non-existent file and search")
        step1 = PlanStep(
            id="step_1",
            description="Read missing file",
            tool_name="read_file",
            arguments={"path": "missing_file_xyz.txt"},
        )
        step2 = PlanStep(
            id="step_2",
            description="Search web",
            tool_name="search_web",
            arguments={"query": "python"},
            dependencies=["step_1"],
        )
        plan = Plan(goal_id=goal.id, steps=[step1, step2])

        summary = self.agent_executor.execute_plan(goal, plan)

        self.assertFalse(summary.success)
        self.assertEqual(goal.status, GoalStatus.FAILED)
        self.assertEqual(step1.status, StepStatus.FAILED)
        self.assertEqual(step2.status, StepStatus.SKIPPED)

    def test_confirmation_required_pauses_execution(self):
        goal = Goal(description="Delete a file")
        step1 = PlanStep(
            id="step_1",
            description="Delete file",
            tool_name="delete_file",
            arguments={"path": "notes.txt"},
        )
        plan = Plan(goal_id=goal.id, steps=[step1])

        # Unconfirmed execution
        summary_unconfirmed = self.agent_executor.execute_plan(goal, plan, confirmed=False)
        self.assertFalse(summary_unconfirmed.success)
        self.assertTrue(summary_unconfirmed.needs_confirmation)
        self.assertEqual(goal.status, GoalStatus.WAITING)

        # Confirmed execution
        goal_conf = Goal(description="Delete a file confirmed")
        plan_conf = Plan(goal_id=goal_conf.id, steps=[
            PlanStep(id="step_1", description="Create file", tool_name="create_file", arguments={"path": "notes.txt"}),
            PlanStep(id="step_2", description="Delete file", tool_name="delete_file", arguments={"path": "notes.txt"}, dependencies=["step_1"])
        ])
        summary_confirmed = self.agent_executor.execute_plan(goal_conf, plan_conf, confirmed=True)
        self.assertTrue(summary_confirmed.success)
        self.assertEqual(goal_conf.status, GoalStatus.COMPLETED)


if __name__ == "__main__":
    unittest.main()
