"""Unit tests for backend.agent.replanner."""

import unittest
from unittest.mock import MagicMock

from backend.agent.goal_model import Goal
from backend.agent.plan_model import Plan, PlanStep, StepStatus
from backend.agent.planner import Planner
from backend.agent.replanner import Replanner


class TestReplanner(unittest.TestCase):
    def setUp(self):
        self.mock_planner = MagicMock(spec=Planner)
        self.replanner = Replanner(planner=self.mock_planner, max_replan_attempts=2)

    def test_replanning_limit_exceeded(self):
        goal = Goal(description="Open web page")
        failed_plan = Plan(goal_id=goal.id, steps=[])
        failed_step = PlanStep(id="step_1", description="Open chrome", tool_name="open_application")
        failed_step.mark_failed("Chrome app launch failed")

        result = self.replanner.evaluate_and_replan(
            goal=goal,
            failed_plan=failed_plan,
            failed_step=failed_step,
            current_replan_count=2,  # Max limit reached
        )

        self.assertFalse(result.should_replan)
        self.assertIn("Maximum replan attempts limit", result.reason)

    def test_replanning_blocked_for_permission_rejection(self):
        goal = Goal(description="Delete folder")
        failed_plan = Plan(goal_id=goal.id, steps=[])
        failed_step = PlanStep(id="step_1", description="Delete file", tool_name="delete_file")
        failed_step.mark_failed("Permission denied / User confirmation required")

        result = self.replanner.evaluate_and_replan(
            goal=goal,
            failed_plan=failed_plan,
            failed_step=failed_step,
            current_replan_count=0,
        )

        self.assertFalse(result.should_replan)
        self.assertIn("permission or user-confirmation rejections", result.reason)

    def test_successful_alternative_replan(self):
        goal = Goal(description="Search Python tutorials")
        failed_plan = Plan(goal_id=goal.id, steps=[])
        failed_step = PlanStep(
            id="step_1",
            description="Open chrome",
            tool_name="open_application",
            arguments={"application": "chrome"},
        )
        failed_step.mark_failed("Chrome launch failed")

        # Mock planner generating alternative tool plan (search_web directly)
        alternative_step = PlanStep(
            id="step_1",
            description="Search web directly",
            tool_name="search_web",
            arguments={"query": "Python tutorials"},
        )
        alternative_plan = Plan(goal_id=goal.id, steps=[alternative_step])
        self.mock_planner.create_plan.return_value = alternative_plan

        result = self.replanner.evaluate_and_replan(
            goal=goal,
            failed_plan=failed_plan,
            failed_step=failed_step,
            current_replan_count=0,
        )

        self.assertTrue(result.should_replan)
        self.assertIsNotNone(result.new_plan)
        self.assertEqual(result.new_plan.steps[0].tool_name, "search_web")

    def test_identical_failing_plan_is_rejected(self):
        goal = Goal(description="Open chrome")
        failed_plan = Plan(goal_id=goal.id, steps=[])
        failed_step = PlanStep(
            id="step_1",
            description="Open chrome",
            tool_name="open_application",
            arguments={"application": "chrome"},
        )
        failed_step.mark_failed("Chrome launch failed")

        # Planner attempts to generate the exact same failing step again
        same_plan = Plan(goal_id=goal.id, steps=[failed_step])
        self.mock_planner.create_plan.return_value = same_plan

        result = self.replanner.evaluate_and_replan(
            goal=goal,
            failed_plan=failed_plan,
            failed_step=failed_step,
            current_replan_count=0,
        )

        self.assertFalse(result.should_replan)
        self.assertIn("identical failing step structure", result.reason)


if __name__ == "__main__":
    unittest.main()
