"""Tests for API key sanitization, security boundaries, and Planner agent integration."""

import unittest

from backend.agent.goal_model import Goal
from backend.agent.planner import Planner
from backend.security.sanitizer import SecretSanitizer
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tools import register_default_tools


class TestSecurityRedactionAndPlanner(unittest.TestCase):
    def test_rapidapi_key_sanitized_in_text(self):
        sample_key = "69fa5c0fc6msh6e7556b90d64206p13ccfejsn1f1b8d8b8b41"
        raw_log = f"Calling RapidAPI with key {sample_key} and host indian-railway"
        sanitized = SecretSanitizer.sanitize_text(raw_log)
        self.assertNotIn(sample_key, sanitized)
        self.assertIn("[REDACTED_RAPIDAPI_KEY]", sanitized)

    def test_rapidapi_key_sanitized_in_dict(self):
        sample_key = "69fa5c0fc6msh6e7556b90d64206p13ccfejsn1f1b8d8b8b41"
        data = {
            "x-rapidapi-key": sample_key,
            "rapidapi_key": sample_key,
            "train_number": "17239",
        }
        sanitized = SecretSanitizer.sanitize_dict(data)
        self.assertEqual(sanitized["x-rapidapi-key"], "[REDACTED_CONFIDENTIAL]")
        self.assertEqual(sanitized["rapidapi_key"], "[REDACTED_CONFIDENTIAL]")
        self.assertEqual(sanitized["train_number"], "17239")

    def test_planner_train_rule_fallbacks(self):
        registry = register_default_tools(ToolRegistry())
        planner = Planner(tool_registry=registry)

        # 1. "Where is train 17239?"
        g1 = Goal(description="Where is train 17239?")
        plan1 = planner.create_plan(g1)
        self.assertEqual(len(plan1.steps), 1)
        self.assertEqual(plan1.steps[0].tool_name, "train_get_status")
        self.assertEqual(plan1.steps[0].arguments.get("train_number"), "17239")

        # 2. "Track train 17239."
        g2 = Goal(description="Track train 17239.")
        plan2 = planner.create_plan(g2)
        self.assertEqual(len(plan2.steps), 1)
        self.assertEqual(plan2.steps[0].tool_name, "train_start_tracking")
        self.assertEqual(plan2.steps[0].arguments.get("train_number"), "17239")

        # 3. "Stop tracking train 17239."
        g3 = Goal(description="Stop tracking train 17239.")
        plan3 = planner.create_plan(g3)
        self.assertEqual(len(plan3.steps), 1)
        self.assertEqual(plan3.steps[0].tool_name, "train_stop_tracking")
        self.assertEqual(plan3.steps[0].arguments.get("train_number"), "17239")

        # 4. "Show my tracked trains."
        g4 = Goal(description="Show my tracked trains.")
        plan4 = planner.create_plan(g4)
        self.assertEqual(len(plan4.steps), 1)
        self.assertEqual(plan4.steps[0].tool_name, "train_list_tracking")

        # 5. "Search train 17239"
        g5 = Goal(description="Search train 17239 timetable")
        plan5 = planner.create_plan(g5)
        self.assertEqual(len(plan5.steps), 1)
        self.assertEqual(plan5.steps[0].tool_name, "train_search")
        self.assertEqual(plan5.steps[0].arguments.get("train_number"), "17239")
