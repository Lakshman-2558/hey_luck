"""Unit tests for backend.agent.agent_orchestrator."""

import json
import unittest
from unittest.mock import MagicMock, patch

from backend.agent.agent_orchestrator import AgentOrchestrator
from backend.agent.goal_model import GoalStatus
from backend.agent.planner import Planner
from backend.services.gemini_service import GeminiService
from backend.tools.permission_manager import PermissionManager
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tools import register_default_tools


class TestAgentOrchestrator(unittest.TestCase):
    def setUp(self):
        self.mock_gemini = MagicMock(spec=GeminiService)
        self.registry = ToolRegistry()
        register_default_tools(self.registry)
        self.tool_executor = ToolExecutor(
            registry=self.registry,
            permission_manager=PermissionManager(),
        )

        self.agent_orchestrator = AgentOrchestrator(
            gemini_service=self.mock_gemini,
        )

    def test_end_to_end_goal_request_success(self):
        """Multi-step plan executes and completes successfully."""
        plan_json = json.dumps({
            "reasoning": "Get time and get date",
            "steps": [
                {
                    "description": "Get current time",
                    "tool_name": "get_time",
                    "arguments": {},
                    "dependencies": [],
                },
                {
                    "description": "Get current date",
                    "tool_name": "get_date",
                    "arguments": {},
                    "dependencies": ["step_1"],
                },
            ],
        })
        self.mock_gemini.generate_structured.return_value = plan_json
        self.mock_gemini.generate_reply.return_value = "I've fetched the current time and date for you."

        voice_text, goal, plan = self.agent_orchestrator.process_goal_request("What is the time and date?")

        self.assertEqual(goal.status, GoalStatus.COMPLETED)
        self.assertIsNotNone(plan)
        self.assertEqual(len(plan.steps), 2)
        self.assertIn("fetched the current time", voice_text)

    def test_goal_request_unverified_execution_truthful_response(self):
        """When tool returns success=True, verified=False, goal fails and reply does NOT claim success."""
        plan_json = json.dumps({
            "reasoning": "Press hotkey",
            "steps": [
                {
                    "description": "Press Ctrl+S",
                    "tool_name": "press_hotkey",
                    "arguments": {"keys": ["ctrl", "s"]},
                    "dependencies": [],
                }
            ],
        })
        self.mock_gemini.generate_structured.return_value = plan_json
        self.mock_gemini.generate_reply.return_value = "The save shortcut was dispatched, but I couldn't visually confirm the save on screen."

        with patch("pyautogui.hotkey"):
            voice_text, goal, plan = self.agent_orchestrator.process_goal_request("Save the file")

        self.assertEqual(goal.status, GoalStatus.FAILED)
        self.assertIsNotNone(plan)
        # Final voice reply is truthful and Gemini prompt cautioned against false success
        prompt_passed_to_gemini = self.mock_gemini.generate_reply.call_args[0][0]
        self.assertIn("could not be directly verified", prompt_passed_to_gemini)
        self.assertIn("Do NOT falsely claim", prompt_passed_to_gemini)

    def test_failed_step_one_replan_successful_recovery(self):
        """When a step fails, replanner generates a recovery plan, which is revalidated and executed successfully."""
        from backend.agent.replanner import ReplanResult
        from backend.agent.plan_model import Plan, PlanStep

        # Initial plan that will fail (read missing file)
        plan_json = json.dumps({
            "reasoning": "Read missing file",
            "steps": [
                {
                    "description": "Read config",
                    "tool_name": "read_file",
                    "arguments": {"path": "missing_config.txt"},
                    "dependencies": [],
                }
            ],
        })
        self.mock_gemini.generate_structured.return_value = plan_json
        self.mock_gemini.generate_reply.return_value = "I recovered by reading the system info."

        # Mock replanner returning a valid alternative plan
        mock_replanner = MagicMock()
        recovery_plan = Plan(
            goal_id="recovery_goal",
            steps=[
                PlanStep(id="rec_step_1", description="Get system info", tool_name="get_system_info", arguments={})
            ]
        )
        mock_replanner.evaluate_and_replan.return_value = ReplanResult(
            should_replan=True,
            new_plan=recovery_plan,
            reason="Use system info fallback",
        )
        self.agent_orchestrator._replanner = mock_replanner

        voice_text, goal, plan = self.agent_orchestrator.process_goal_request("Read config or system info")

        mock_replanner.evaluate_and_replan.assert_called_once()
        self.assertEqual(goal.status, GoalStatus.COMPLETED)
        self.assertIsNotNone(plan)
        self.assertEqual(plan.steps[0].tool_name, "get_system_info")

    def test_repeated_failures_stop_at_max_replans(self):
        """Repeated execution failures must stop at max_replans=2 to prevent infinite loops."""
        from backend.agent.replanner import ReplanResult
        from backend.agent.plan_model import Plan, PlanStep

        # Failing initial plan
        plan_json = json.dumps({
            "reasoning": "Failing plan",
            "steps": [
                {
                    "description": "Failing step",
                    "tool_name": "read_file",
                    "arguments": {"path": "missing.txt"},
                    "dependencies": [],
                }
            ],
        })
        self.mock_gemini.generate_structured.return_value = plan_json
        self.mock_gemini.generate_reply.return_value = "All recovery attempts failed."

        # Mock replanner always providing another failing plan
        mock_replanner = MagicMock()
        mock_replanner.evaluate_and_replan.side_effect = [
            ReplanResult(
                should_replan=True,
                new_plan=Plan(goal_id="g1", steps=[PlanStep(id="r1", description="Fail again 1", tool_name="read_file", arguments={"path": "missing1.txt"})]),
                reason="Attempt 1",
            ),
            ReplanResult(
                should_replan=True,
                new_plan=Plan(goal_id="g1", steps=[PlanStep(id="r2", description="Fail again 2", tool_name="read_file", arguments={"path": "missing2.txt"})]),
                reason="Attempt 2",
            ),
            ReplanResult(
                should_replan=True,
                new_plan=Plan(goal_id="g1", steps=[PlanStep(id="r3", description="Fail again 3", tool_name="read_file", arguments={"path": "missing3.txt"})]),
                reason="Attempt 3",
            ),
        ]
        self.agent_orchestrator._replanner = mock_replanner

        voice_text, goal, plan = self.agent_orchestrator.process_goal_request("Failing goal")

        # Must have been evaluated exactly twice (max_replans=2)
        self.assertEqual(mock_replanner.evaluate_and_replan.call_count, 2)
        self.assertEqual(goal.status, GoalStatus.FAILED)

    def test_confirmation_pause_and_resume(self):
        """Unconfirmed request pauses and returns confirmation prompt; confirmed request executes and succeeds."""
        # 1. Unconfirmed request pauses
        plan_json = json.dumps({
            "reasoning": "Delete temporary file",
            "steps": [
                {
                    "description": "Delete temp file",
                    "tool_name": "delete_file",
                    "arguments": {"path": "temp_delete.txt"},
                    "dependencies": [],
                }
            ],
        })
        self.mock_gemini.generate_structured.return_value = plan_json
        self.mock_gemini.generate_reply.return_value = "File deleted."

        # Create file first so deletion can succeed when confirmed
        from pathlib import Path
        (Path.cwd() / "data" / "workspace" / "temp_delete.txt").parent.mkdir(parents=True, exist_ok=True)
        (Path.cwd() / "data" / "workspace" / "temp_delete.txt").write_text("temporary content", encoding="utf-8")

        try:
            voice_text, goal, plan = self.agent_orchestrator.process_goal_request("Delete temp_delete.txt", confirmed=False)
            self.assertEqual(goal.status, GoalStatus.WAITING)
            self.assertIn("requires your confirmation", voice_text)

            # 2. Resumed with confirmed=True
            voice_text_conf, goal_conf, plan_conf = self.agent_orchestrator.process_goal_request("Delete temp_delete.txt", confirmed=True)
            self.assertEqual(goal_conf.status, GoalStatus.COMPLETED)
        finally:
            (Path.cwd() / "data" / "workspace" / "temp_delete.txt").unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
