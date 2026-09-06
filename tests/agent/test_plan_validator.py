"""Unit tests for backend.agent.plan_validator."""

import unittest
from backend.agent.plan_model import Plan, PlanStep
from backend.agent.plan_validator import PlanValidator
from backend.tools.permission_manager import PermissionLevel
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import ToolSchema
from backend.tools.tools import register_default_tools


class TestPlanValidator(unittest.TestCase):
    def setUp(self):
        self.registry = ToolRegistry()
        register_default_tools(self.registry)
        self.validator = PlanValidator(tool_registry=self.registry, max_steps=5)

    def test_valid_plan_passes_validation(self):
        step1 = PlanStep(
            id="step_1",
            description="Open Chrome",
            tool_name="open_application",
            arguments={"application": "chrome"},
        )
        step2 = PlanStep(
            id="step_2",
            description="Search web",
            tool_name="search_web",
            arguments={"query": "Python tutorials"},
            dependencies=["step_1"],
        )
        plan = Plan(goal_id="goal_1", steps=[step1, step2])

        result = self.validator.validate_plan(plan)
        self.assertTrue(result.valid)
        self.assertEqual(len(result.issues), 0)

    def test_empty_and_max_steps_limit(self):
        empty_plan = Plan(goal_id="goal_1", steps=[])
        res_empty = self.validator.validate_plan(empty_plan)
        self.assertFalse(res_empty.valid)

        # Exceed max steps limit
        too_many_steps = [
            PlanStep(id=f"step_{i}", description=f"Step {i}", tool_name="get_time")
            for i in range(6)
        ]
        large_plan = Plan(goal_id="goal_1", steps=too_many_steps)
        res_large = self.validator.validate_plan(large_plan)
        self.assertFalse(res_large.valid)
        self.assertIn("exceeds maximum limit", res_large.error)

    def test_unknown_tool_and_invalid_argument_rejection(self):
        bad_tool_step = PlanStep(
            id="step_1",
            description="Bad tool",
            tool_name="unknown_tool_name",
        )
        bad_arg_step = PlanStep(
            id="step_2",
            description="Bad argument",
            tool_name="open_application",
            arguments={"application": 12345},  # Int instead of String
        )
        plan = Plan(goal_id="goal_1", steps=[bad_tool_step, bad_arg_step])
        res = self.validator.validate_plan(plan)

        self.assertFalse(res.valid)
        self.assertEqual(len(res.issues), 2)

    def test_non_existent_dependency_rejection(self):
        step = PlanStep(
            id="step_1",
            description="Search web",
            tool_name="search_web",
            arguments={"query": "Python"},
            dependencies=["non_existent_step_99"],
        )
        plan = Plan(goal_id="goal_1", steps=[step])
        res = self.validator.validate_plan(plan)

        self.assertFalse(res.valid)
        self.assertIn("references non-existent dependency", res.error)

    def test_circular_dependency_detection(self):
        step1 = PlanStep(
            id="step_1",
            description="Step 1",
            tool_name="get_time",
            dependencies=["step_2"],
        )
        step2 = PlanStep(
            id="step_2",
            description="Step 2",
            tool_name="get_date",
            dependencies=["step_1"],
        )
        plan = Plan(goal_id="goal_1", steps=[step1, step2])
        res = self.validator.validate_plan(plan)

        self.assertFalse(res.valid)
        self.assertIn("Circular dependency cycle detected", res.error)

    def test_high_risk_tool_rejection(self):
        high_risk_schema = ToolSchema(
            name="format_hard_drive",
            description="Format drive",
            permission_level=PermissionLevel.HIGH_RISK,
        )
        self.registry.register(high_risk_schema, lambda: None)

        step = PlanStep(
            id="step_1",
            description="Format drive",
            tool_name="format_hard_drive",
        )
        plan = Plan(goal_id="goal_1", steps=[step])
        res = self.validator.validate_plan(plan)

        self.assertFalse(res.valid)
        self.assertIn("high-risk operation", res.error)


if __name__ == "__main__":
    unittest.main()
