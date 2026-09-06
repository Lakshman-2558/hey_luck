"""Unit tests for backend.agent.goal_model."""

import unittest
from backend.agent.goal_model import Goal, GoalPriority, GoalStatus


class TestGoalModel(unittest.TestCase):
    def test_goal_creation_default_values(self):
        goal = Goal(description="Prepare Python project environment")
        self.assertTrue(goal.id.startswith("goal_"))
        self.assertEqual(goal.description, "Prepare Python project environment")
        self.assertEqual(goal.status, GoalStatus.PENDING)
        self.assertEqual(goal.priority, GoalPriority.NORMAL)
        self.assertIsNone(goal.error_message)

    def test_goal_status_transitions(self):
        goal = Goal(description="Test Goal")
        self.assertEqual(goal.status, GoalStatus.PENDING)

        goal.mark_planning()
        self.assertEqual(goal.status, GoalStatus.PLANNING)

        goal.mark_running()
        self.assertEqual(goal.status, GoalStatus.RUNNING)

        goal.mark_waiting()
        self.assertEqual(goal.status, GoalStatus.WAITING)

        goal.mark_completed()
        self.assertEqual(goal.status, GoalStatus.COMPLETED)

    def test_goal_failure_transition(self):
        goal = Goal(description="Failing Goal")
        goal.mark_failed("Missing required tool")
        self.assertEqual(goal.status, GoalStatus.FAILED)
        self.assertEqual(goal.error_message, "Missing required tool")

    def test_goal_cancellation(self):
        goal = Goal(description="Cancelled Goal")
        goal.mark_cancelled()
        self.assertEqual(goal.status, GoalStatus.CANCELLED)


if __name__ == "__main__":
    unittest.main()
