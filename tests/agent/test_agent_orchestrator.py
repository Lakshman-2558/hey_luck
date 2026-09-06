"""Unit tests for backend.agent.agent_orchestrator."""

import json
import unittest
from unittest.mock import MagicMock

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
        # Mock Gemini structured plan generation response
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

    def test_goal_request_requiring_user_confirmation(self):
        # Mock Gemini plan generation containing delete_file
        plan_json = json.dumps({
            "reasoning": "Delete notes file",
            "steps": [
                {
                    "description": "Delete notes file",
                    "tool_name": "delete_file",
                    "arguments": {"path": "notes.txt"},
                    "dependencies": [],
                }
            ],
        })
        self.mock_gemini.generate_structured.return_value = plan_json

        # Unconfirmed request
        voice_text, goal, plan = self.agent_orchestrator.process_goal_request("Delete notes.txt", confirmed=False)

        self.assertEqual(goal.status, GoalStatus.WAITING)
        self.assertIn("requires your confirmation", voice_text)


if __name__ == "__main__":
    unittest.main()
    unittest.main()
