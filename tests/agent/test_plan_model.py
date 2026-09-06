"""Unit tests for backend.agent.plan_model."""

import unittest
from backend.agent.plan_model import Plan, PlanStep, StepStatus
from backend.tools.tool_schema import ToolResult


class TestPlanModel(unittest.TestCase):
    def setUp(self):
        self.step1 = PlanStep(
            id="step_1",
            description="Open Chrome",
            tool_name="open_application",
            arguments={"application": "chrome"},
        )
        self.step2 = PlanStep(
            id="step_2",
            description="Search web for Python tutorials",
            tool_name="search_web",
            arguments={"query": "Python tutorials"},
            dependencies=["step_1"],
        )
        self.plan = Plan(goal_id="goal_123", steps=[self.step1, self.step2])

    def test_plan_step_defaults_and_transitions(self):
        self.assertEqual(self.step1.status, StepStatus.PENDING)

        self.step1.mark_running()
        self.assertEqual(self.step1.status, StepStatus.RUNNING)

        res = ToolResult(success=True, tool_name="open_application", result="Chrome opened")
        self.step1.mark_completed(res)
        self.assertEqual(self.step1.status, StepStatus.COMPLETED)
        self.assertEqual(self.step1.result, res)

    def test_dependency_ordering(self):
        # Initially, step1 is executable (no dependencies)
        next_step = self.plan.get_next_executable_step()
        self.assertIsNotNone(next_step)
        self.assertEqual(next_step.id, "step_1")

        # Step 1 completes
        res = ToolResult(success=True, tool_name="open_application", result="OK")
        self.step1.mark_completed(res)

        # Now step2 is executable (its dependency step_1 is COMPLETED)
        next_step = self.plan.get_next_executable_step()
        self.assertIsNotNone(next_step)
        self.assertEqual(next_step.id, "step_2")

    def test_plan_completion_and_failure(self):
        self.assertFalse(self.plan.is_complete())
        self.assertFalse(self.plan.is_successful())

        res1 = ToolResult(success=True, tool_name="open_application", result="OK")
        res2 = ToolResult(success=True, tool_name="search_web", result="OK")

        self.step1.mark_completed(res1)
        self.step2.mark_completed(res2)

        self.assertTrue(self.plan.is_complete())
        self.assertTrue(self.plan.is_successful())
        self.assertFalse(self.plan.has_failures())

    def test_step_failure_and_skipping(self):
        self.step1.mark_failed("Chrome app missing")
        self.assertTrue(self.plan.has_failures())

        # Step 2 cannot execute because Step 1 failed
        next_step = self.plan.get_next_executable_step()
        self.assertIsNone(next_step)

        # Skip Step 2 due to dependency failure
        self.step2.mark_skipped("Dependency step_1 failed")
        self.assertEqual(self.step2.status, StepStatus.SKIPPED)
        self.assertTrue(self.plan.is_complete())


if __name__ == "__main__":
    unittest.main()
