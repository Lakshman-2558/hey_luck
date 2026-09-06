"""Comprehensive 3-Level End-to-End Hardening Tests for Hey Luck Tools."""

import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from backend.agent.agent_executor import AgentExecutor
from backend.agent.goal_model import Goal
from backend.agent.plan_model import Plan, PlanStep
from backend.tools.permission_manager import PermissionManager
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import PermissionLevel, ToolRequest, ToolResult, ToolSchema
from backend.tools.tools import register_default_tools
from backend.tools.tools.computer_tools import mouse_click_handler
from backend.tools.tools.file_tools import (
    create_file_handler,
    delete_file_handler,
    read_file_handler,
)
from backend.tools.tools.system_tools import calculate_handler, get_time_handler


class TestHardenedToolsEndToEnd(unittest.TestCase):
    """End-to-End Test Suite verifying 3-Level tool execution, verification, and failure isolation."""

    def setUp(self) -> None:
        self.registry = register_default_tools(ToolRegistry())
        self.executor = ToolExecutor(registry=self.registry)
        self.workspace_dir = Path("data/workspace").resolve()
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        self.test_file = "test_end_to_end_hardened.txt"

    def tearDown(self) -> None:
        file_p = self.workspace_dir / self.test_file
        if file_p.exists():
            file_p.unlink(missing_ok=True)

    # -------------------------------------------------------------
    # LEVEL 1: Direct Handler Tests
    # -------------------------------------------------------------
    def test_level_1_file_lifecycle_verification(self) -> None:
        """Create, read, and delete file with real filesystem verification."""
        # 1. Create file & verify content
        res_create = create_file_handler(self.test_file, "Hardened tool verification test.")
        self.assertTrue(res_create.success)
        self.assertTrue(res_create.verified)

        # 2. Read file & verify content match
        res_read = read_file_handler(self.test_file)
        self.assertTrue(res_read.success)
        self.assertTrue(res_read.verified)
        self.assertEqual(res_read.result, "Hardened tool verification test.")

        # 3. Delete file & verify non-existence
        res_del = delete_file_handler(self.test_file)
        self.assertTrue(res_del.success)
        self.assertTrue(res_del.verified)
        self.assertFalse((self.workspace_dir / self.test_file).exists())

    def test_level_1_mouse_boundary_validation(self) -> None:
        """Mouse click outside screen boundaries must fail without claiming success."""
        with patch("pyautogui.size", return_value=(1920, 1080)):
            res_out = mouse_click_handler(x=9999, y=9999)
            self.assertFalse(res_out.success)
            self.assertFalse(res_out.verified)
            self.assertIn("out of screen bounds", res_out.error)

    # -------------------------------------------------------------
    # LEVEL 2: ToolExecutor & Permission Gateway Tests
    # -------------------------------------------------------------
    def test_level_2_tool_executor_confirmation_gateway(self) -> None:
        """Delete file requires confirmation via ToolExecutor."""
        # Pre-create test file
        create_file_handler(self.test_file, "Secret")

        # Attempt unconfirmed delete
        req = ToolRequest(tool_name="delete_file", arguments={"path": self.test_file})
        res_unconfirmed = self.executor.execute(req, confirmed=False)
        self.assertFalse(res_unconfirmed.success)
        self.assertTrue(res_unconfirmed.metadata.get("needs_confirmation"))

        # Confirmed delete
        res_confirmed = self.executor.execute(req, confirmed=True)
        self.assertTrue(res_confirmed.success)
        self.assertTrue(res_confirmed.verified)

    def test_level_2_tool_executor_verified_logging(self) -> None:
        """ToolExecutor must preserve verified attribute on ToolResult."""
        req = ToolRequest(tool_name="calculate", arguments={"expression": "25 * 4"})
        res = self.executor.execute(req)
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        self.assertEqual(res.result, "25 * 4 = 100")

    # -------------------------------------------------------------
    # LEVEL 3: Full Multistep Agent Integration Tests
    # -------------------------------------------------------------
    def test_level_3_multistep_agent_plan_execution(self) -> None:
        """AgentExecutor executes a multistep plan and verifies each step."""
        step1 = PlanStep(
            id="step_1",
            description="Create file",
            tool_name="create_file",
            arguments={"path": self.test_file, "content": "Agent Integration Test"},
        )
        step2 = PlanStep(
            id="step_2",
            description="Read file",
            tool_name="read_file",
            arguments={"path": self.test_file},
            dependencies=["step_1"],
        )

        goal = Goal(description="Create and read a test document.")
        plan = Plan(
            goal_id=goal.id,
            user_utterance="Create test file and read it.",
            steps=[step1, step2],
        )

        agent_exec = AgentExecutor(tool_executor=self.executor)
        summary = agent_exec.execute_plan(goal, plan)
        self.assertTrue(summary.success)
        self.assertEqual(summary.executed_steps_count, 2)
        self.assertTrue(plan.is_successful())

    def test_level_3_failed_step_skips_dependencies(self) -> None:
        """If step 1 fails, step 2 dependency must be SKIPPED cleanly."""
        step1 = PlanStep(
            id="step_1",
            description="Read missing file",
            tool_name="read_file",
            arguments={"path": "non_existent_file_xyz.txt"},
        )
        step2 = PlanStep(
            id="step_2",
            description="Process content",
            tool_name="create_file",
            arguments={"path": "output.txt", "content": "data"},
            dependencies=["step_1"],
        )

        goal = Goal(description="Read non-existent file and modify.")
        plan = Plan(
            goal_id=goal.id,
            user_utterance="Read invalid file",
            steps=[step1, step2],
        )

        agent_exec = AgentExecutor(tool_executor=self.executor)
        summary = agent_exec.execute_plan(goal, plan)
        self.assertFalse(summary.success)
        self.assertEqual(plan.steps[0].status.value, "FAILED")
        self.assertEqual(plan.steps[1].status.value, "SKIPPED")


if __name__ == "__main__":
    unittest.main()
