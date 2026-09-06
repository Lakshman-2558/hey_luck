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
from backend.tools.tools.browser_tools import (
    open_google_maps_directions_handler,
    search_amazon_handler,
)
from backend.tools.tools.computer_tools import mouse_click_handler
from backend.tools.tools.file_tools import (
    create_file_handler,
    delete_file_handler,
    read_file_handler,
)
from backend.tools.tools.system_tools import (
    calculate_handler,
    close_application_handler,
    get_time_handler,
    open_file_or_document_handler,
)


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

    def test_level_1_google_maps_directions_url_and_origin(self) -> None:
        """open_google_maps_directions must format URL with Current Location origin, never leaving FROM empty."""
        mock_win = MagicMock()
        mock_win.title = "Google Maps - Vijayawada"
        with patch("webbrowser.open") as mock_open, patch("pygetwindow.getAllWindows", return_value=[mock_win]):
            res = open_google_maps_directions_handler(destination="Vijayawada", origin="Current Location")
            self.assertTrue(res.success)
            self.assertFalse(res.verified)
            self.assertFalse(res.metadata.get("route_verified", True))
            self.assertTrue(res.metadata.get("maps_window_active"))
            mock_open.assert_called_once()
            called_url = mock_open.call_args[0][0]
            self.assertIn("google.com/maps/dir/Current+Location/Vijayawada", called_url)
            self.assertIn("Vijayawada", res.result)

    def test_level_1_search_amazon_direct_url(self) -> None:
        """search_amazon must open Amazon India search directly without routing through Google."""
        mock_win = MagicMock()
        mock_win.title = "Amazon.in: mechanical keyboard"
        with patch("webbrowser.open") as mock_open, patch("pygetwindow.getAllWindows", return_value=[mock_win]):
            res = search_amazon_handler(query="mechanical keyboard")
            self.assertTrue(res.success)
            self.assertTrue(res.verified)
            mock_open.assert_called_once()
            called_url = mock_open.call_args[0][0]
            self.assertIn("amazon.in/s?k=mechanical+keyboard", called_url)
            self.assertIn("mechanical keyboard", res.result)

    def test_level_1_close_application_verification(self) -> None:
        """close_application must match window and verify closure."""
        mock_win = MagicMock()
        mock_win.title = "Untitled - Notepad"
        with patch("pygetwindow.getAllWindows", side_effect=[[mock_win], []]):
            res = close_application_handler(app_name="Notepad")
            self.assertTrue(res.success)
            self.assertTrue(res.verified)
            mock_win.close.assert_called_once()
            self.assertIn("Notepad", res.result)
            self.assertIn("closed and verified", res.result)

    def test_level_1_close_application_refuses_force_kill_when_unsaved(self) -> None:
        """close_application must not force-kill unsaved work; must report failure truthfully."""
        mock_win = MagicMock()
        mock_win.title = "*Untitled - Notepad"
        # Window remains present even after close attempt (e.g. Save confirmation dialog)
        with patch("pygetwindow.getAllWindows", return_value=[mock_win]):
            res = close_application_handler(app_name="Notepad")
            self.assertFalse(res.success)
            self.assertFalse(res.verified)
            self.assertIn("window remained open", res.error)
            self.assertEqual(res.metadata.get("status"), "close_blocked_or_unsaved")

    def test_level_1_open_file_or_document(self) -> None:
        """open_file_or_document must locate existing file and verify window_found."""
        dummy_doc = self.workspace_dir / "report.docx"
        dummy_doc.write_text("dummy word content", encoding="utf-8")
        try:
            with patch("os.startfile") as mock_startfile, patch("backend.tools.tools.system_tools.wait_for_window_active", return_value=True):
                res = open_file_or_document_handler(str(dummy_doc))
                self.assertTrue(res.success)
                self.assertTrue(res.verified)
                mock_startfile.assert_called_once_with(str(dummy_doc.resolve()))

            with patch("os.startfile"), patch("backend.tools.tools.system_tools.wait_for_window_active", return_value=False):
                res_unverified = open_file_or_document_handler(str(dummy_doc))
                self.assertTrue(res_unverified.success)
                self.assertFalse(res_unverified.verified)
                self.assertEqual(res_unverified.metadata.get("status"), "executed but not verified")
        finally:
            if dummy_doc.exists():
                dummy_doc.unlink(missing_ok=True)

    def test_level_1_truthful_verification_when_window_unconfirmed(self) -> None:
        """type_text and play_media must return verified=False with 'executed but not verified' when window is unconfirmed."""
        from backend.tools.tools.computer_tools import play_media_handler, type_text_handler

        # 1. type_text without confirmed window focus
        with patch("pygetwindow.getActiveWindow", return_value=None), patch("pyperclip.copy"), patch("pyautogui.hotkey"):
            res_type = type_text_handler(text="Hello Luck", window_title="NonExistentWindow_999")
            self.assertTrue(res_type.success)
            self.assertFalse(res_type.verified)
            self.assertEqual(res_type.metadata.get("status"), "executed but not verified")

        # 2. play_media without confirmed media player
        with patch("pygetwindow.getAllWindows", return_value=[]), patch("pyautogui.press"):
            res_media = play_media_handler(window_title=None, action="play")
            self.assertTrue(res_media.success)
            self.assertFalse(res_media.verified)
            self.assertEqual(res_media.metadata.get("status"), "executed but not verified")

    # -------------------------------------------------------------
    # LEVEL 3: Planner Intent & Parameter Tests
    # -------------------------------------------------------------
    def test_goal_a_open_notepad_and_write(self) -> None:
        """Test A: 'Open Notepad and type Hello Luck' -> open notepad, focus notepad, type text."""
        from backend.agent.planner import Planner
        planner = Planner(tool_registry=self.registry)
        goal = Goal(description="Open Notepad and type Hello Luck")
        plan = planner.create_plan(goal)

        self.assertEqual(len(plan.steps), 3)
        self.assertEqual(plan.steps[0].tool_name, "open_application")
        self.assertEqual(plan.steps[1].tool_name, "focus_window")
        self.assertEqual(plan.steps[2].tool_name, "type_text")
        self.assertIn("Hello Luck", str(plan.steps[2].arguments))

    def test_goal_b_close_notepad(self) -> None:
        """Test B: 'Close Notepad' -> close_application planned and executed gracefully."""
        from backend.agent.planner import Planner
        planner = Planner(tool_registry=self.registry)
        goal = Goal(description="Close Notepad")
        plan = planner.create_plan(goal)

        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].tool_name, "close_application")
        self.assertEqual(plan.steps[0].arguments.get("application"), "notepad")

    def test_goal_c_search_amazon_isolation(self) -> None:
        """Test C: 'Search Amazon for a wireless mouse' -> ALWAYS search_amazon, never search_web."""
        from backend.agent.planner import Planner
        planner = Planner(tool_registry=self.registry)
        goal = Goal(description="Search Amazon for a wireless mouse")
        plan = planner.create_plan(goal)

        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].tool_name, "search_amazon")
        self.assertIn("wireless mouse", plan.steps[0].arguments.get("query", ""))

    def test_goal_d_play_specific_youtube_video(self) -> None:
        """Test D: 'Play specific YouTube video' -> search_youtube_and_play planned and verified."""
        from backend.agent.planner import Planner
        planner = Planner(tool_registry=self.registry)
        goal = Goal(description="Play Bohemian Rhapsody on youtube")
        plan = planner.create_plan(goal)

        self.assertEqual(plan.steps[0].tool_name, "search_youtube_and_play")
        self.assertIn("bohemian rhapsody", str(plan.steps[0].arguments).lower())

    def test_goal_e_google_maps_navigation(self) -> None:
        """Test E: 'Open Google Maps and navigate to Vijayawada' -> origin=Current Location, start_navigation=False unless asked."""
        from backend.agent.planner import Planner
        planner = Planner(tool_registry=self.registry)
        
        # 1. Directions overview
        goal1 = Goal(description="Open Google Maps and navigate to Vijayawada")
        plan1 = planner.create_plan(goal1)
        self.assertEqual(plan1.steps[0].tool_name, "open_google_maps_directions")
        self.assertEqual(plan1.steps[0].arguments.get("destination"), "Vijayawada")
        self.assertEqual(plan1.steps[0].arguments.get("origin"), "Current Location")
        self.assertFalse(plan1.steps[0].arguments.get("start_navigation", False))

        # 2. Explicit start navigation request
        goal2 = Goal(description="Navigate to Vijayawada and start navigation")
        plan2 = planner.create_plan(goal2)
        self.assertTrue(plan2.steps[0].arguments.get("start_navigation", False))

    def test_goal_f_open_word_and_edit(self) -> None:
        """Test F: 'Open report.docx and type summary text' -> open docx, focus Word, type edit."""
        from backend.agent.planner import Planner
        planner = Planner(tool_registry=self.registry)
        goal = Goal(description="Open report.docx and type summary text")
        plan = planner.create_plan(goal)

        self.assertEqual(len(plan.steps), 3)
        self.assertEqual(plan.steps[0].tool_name, "open_file_or_document")
        self.assertEqual(plan.steps[1].tool_name, "focus_window")
        self.assertEqual(plan.steps[1].arguments.get("window_title"), "Word")
        self.assertEqual(plan.steps[2].tool_name, "type_text")

    def test_goal_f_unspecified_edit_requires_clarification(self) -> None:
        """When document edit is requested but edit content is unspecified, planner raises PlannerError requiring clarification."""
        from backend.agent.planner import Planner, PlannerError
        planner = Planner(tool_registry=self.registry)
        goal = Goal(description="Open report.docx and edit")
        with self.assertRaises(PlannerError):
            planner.create_plan(goal)

    def test_goal_g_open_powerpoint_and_edit(self) -> None:
        """Test G: 'Open presentation.pptx and type notes' -> open pptx, focus PowerPoint, type edit."""
        from backend.agent.planner import Planner
        planner = Planner(tool_registry=self.registry)
        goal = Goal(description="Open presentation.pptx and type notes")
        plan = planner.create_plan(goal)

        self.assertEqual(len(plan.steps), 3)
        self.assertEqual(plan.steps[0].tool_name, "open_file_or_document")
        self.assertEqual(plan.steps[1].tool_name, "focus_window")
        self.assertEqual(plan.steps[1].arguments.get("window_title"), "PowerPoint")
        self.assertEqual(plan.steps[2].tool_name, "type_text")

    def test_level_2_registry_contains_new_tools(self) -> None:
        """Default registry must contain the newly registered hardened tools."""
        tool_names = self.registry.list_tools()
        self.assertIn("open_google_maps_directions", tool_names)
        self.assertIn("search_amazon", tool_names)
        self.assertIn("close_application", tool_names)
        self.assertIn("open_file_or_document", tool_names)


if __name__ == "__main__":
    unittest.main()
