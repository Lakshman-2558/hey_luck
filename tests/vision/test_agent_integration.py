"""Integration tests for VisionService with AgentExecutor and ExecutionContext."""

import unittest
from unittest.mock import MagicMock

from backend.agent.agent_executor import AgentExecutor
from backend.agent.goal_model import Goal
from backend.agent.plan_model import Plan, PlanStep
from backend.tools.execution_context import ExecutionContext
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_schema import ToolResult
from backend.vision.models import ScreenObservation, WindowMetadata
from backend.vision.service import VisionService


class TestAgentVisionIntegration(unittest.TestCase):
    def setUp(self):
        ExecutionContext.reset_instance()
        self.mock_vision = MagicMock(spec=VisionService)
        self.mock_tool_executor = MagicMock(spec=ToolExecutor)
        self.agent_executor = AgentExecutor(
            tool_executor=self.mock_tool_executor,
            vision_service=self.mock_vision,
        )

    def test_observe_desktop_explicit_and_updates_execution_context(self):
        fake_obs = ScreenObservation(
            source="fullscreen",
            active_window=WindowMetadata(title="Editor Window"),
            status="success",
        )
        self.mock_vision.observe_screen.return_value = fake_obs

        # Explicit observation
        obs = self.agent_executor.observe_desktop()
        self.assertEqual(obs.status, "success")
        self.assertEqual(obs.active_window.title, "Editor Window")

        # Verify saved in ExecutionContext
        saved = ExecutionContext.get_instance().get_screen_observation()
        self.assertIsNotNone(saved)
        self.assertEqual(saved.get("active_window", {}).get("title"), "Editor Window")

    def test_no_blanket_observation_for_non_ui_plan(self):
        # A plan with a non-UI tool (e.g. "copy_to_clipboard")
        goal = Goal(description="Copy text")
        step = PlanStep(
            id="step_1",
            description="Copy hello",
            tool_name="copy_to_clipboard",
            arguments={"text": "hello"},
        )
        plan = Plan(goal_id=goal.id, steps=[step])

        self.mock_tool_executor.execute.return_value = ToolResult(
            tool_name="copy_to_clipboard",
            success=True,
            verified=True,
            result="Copied",
        )

        summary = self.agent_executor.execute_plan(goal, plan)
        self.assertTrue(summary.success)

        # Vision should NOT have been called automatically for non-UI tools (latency rule)
        self.mock_vision.observe_screen.assert_not_called()

    def test_ui_interaction_tool_triggers_observation(self):
        # A plan with a UI interaction tool (e.g. "focus_window")
        goal = Goal(description="Focus code window")
        step = PlanStep(
            id="step_1",
            description="Focus visual studio code",
            tool_name="focus_window",
            arguments={"title": "Visual Studio Code"},
        )
        plan = Plan(goal_id=goal.id, steps=[step])

        fake_obs = ScreenObservation(
            source="active_window",
            active_window=WindowMetadata(title="Visual Studio Code"),
            status="success",
        )
        self.mock_vision.observe_screen.return_value = fake_obs
        self.mock_tool_executor.execute.return_value = ToolResult(
            tool_name="focus_window",
            success=True,
            verified=True,
            result="Focused",
        )

        summary = self.agent_executor.execute_plan(goal, plan)
        self.assertTrue(summary.success)

        # Vision SHOULD have been triggered for the UI interaction tool
        self.mock_vision.observe_screen.assert_called_once_with(capture_active_window=True)
        # ExecutionContext should now hold the observation
        saved = ExecutionContext.get_instance().get_screen_observation()
        self.assertIsNotNone(saved)
        self.assertEqual(saved.get("active_window", {}).get("title"), "Visual Studio Code")


if __name__ == "__main__":
    unittest.main()
