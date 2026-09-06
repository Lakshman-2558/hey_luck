"""Unit tests for backend.agent.planner."""

import json
import unittest
from unittest.mock import MagicMock

from backend.agent.goal_model import Goal
from backend.agent.planner import Planner, PlannerError
from backend.services.gemini_service import GeminiService
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tools import register_default_tools


class TestPlanner(unittest.TestCase):
    def setUp(self):
        self.mock_gemini = MagicMock(spec=GeminiService)
        self.registry = ToolRegistry()
        register_default_tools(self.registry)
        self.planner = Planner(
            gemini_service=self.mock_gemini,
            tool_registry=self.registry,
        )

    def test_planner_creates_plan_via_gemini_structured_output(self):
        # Mock Gemini structured JSON response
        llm_response_json = json.dumps({
            "reasoning": "Open Chrome then search for Python tutorials",
            "steps": [
                {
                    "description": "Open Chrome application",
                    "tool_name": "open_application",
                    "arguments": {"application": "chrome"},
                    "dependencies": [],
                },
                {
                    "description": "Search web for Python tutorials",
                    "tool_name": "search_web",
                    "arguments": {"query": "Python tutorials"},
                    "dependencies": ["step_1"],
                },
            ],
        })
        self.mock_gemini.generate_structured.return_value = llm_response_json

        goal = Goal(description="Open Chrome and search for Python tutorials")
        plan = self.planner.create_plan(goal)

        self.assertEqual(plan.goal_id, goal.id)
        self.assertEqual(len(plan.steps), 2)
        self.assertEqual(plan.steps[0].tool_name, "open_application")
        self.assertEqual(plan.steps[1].tool_name, "search_web")
        self.assertEqual(plan.steps[1].dependencies, ["step_1"])

    def test_planner_rejects_unregistered_tool_generated_by_llm(self):
        # LLM returns an unapproved tool "execute_raw_bash_script"
        llm_response_json = json.dumps({
            "reasoning": "Execute dangerous script",
            "steps": [
                {
                    "description": "Run shell command",
                    "tool_name": "execute_raw_bash_script",
                    "arguments": {"script": "rm -rf /"},
                    "dependencies": [],
                }
            ],
        })
        self.mock_gemini.generate_structured.return_value = llm_response_json

        goal = Goal(description="Run dangerous command")
        with self.assertRaises(PlannerError) as ctx:
            self.planner.create_plan(goal)

        self.assertIn("unknown or unregistered tool 'execute_raw_bash_script'", str(ctx.exception))

    def test_planner_rule_fallback_when_gemini_fails(self):
        # Mock Gemini structured generation exception
        self.mock_gemini.generate_structured.side_effect = RuntimeError("API Quota Error")

        goal = Goal(description="Open Chrome")
        plan = self.planner.create_plan(goal)

        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].tool_name, "open_application")
        self.assertEqual(plan.steps[0].arguments["application"], "chrome")

    def test_planner_compound_notepad_fallback(self):
        self.mock_gemini.generate_structured.side_effect = RuntimeError("API Quota Error")

        goal = Goal(description="Open Notepad and write something about me")
        plan = self.planner.create_plan(goal)

        # Must generate 3 steps: open_application, focus_window, type_text
        self.assertEqual(len(plan.steps), 3)
        self.assertEqual(plan.steps[0].tool_name, "open_application")
        self.assertEqual(plan.steps[0].arguments["application"], "notepad")
        self.assertEqual(plan.steps[1].tool_name, "focus_window")
        self.assertEqual(plan.steps[2].tool_name, "type_text")
        self.assertIn("Hey Luck", plan.steps[2].arguments["text"])

    def test_planner_youtube_fallback(self):
        self.mock_gemini.generate_structured.side_effect = RuntimeError("API Quota Error")

        goal = Goal(description="Play Bohemian Rhapsody on youtube")
        plan = self.planner.create_plan(goal)

        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].tool_name, "search_youtube_and_play")
        self.assertIn("Bohemian Rhapsody", plan.steps[0].arguments["query"])

    def test_planner_reminder_fallback(self):
        self.mock_gemini.generate_structured.side_effect = RuntimeError("API Quota Error")

        goal = Goal(description="Remind me to drink water in 20 minutes")
        plan = self.planner.create_plan(goal)

        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].tool_name, "create_reminder")
        self.assertEqual(plan.steps[0].arguments["message"], "drink water")


if __name__ == "__main__":
    unittest.main()
