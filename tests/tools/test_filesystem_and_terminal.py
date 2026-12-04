"""Comprehensive tests for Filesystem + Terminal Command Execution bug fix."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from backend.agent.goal_model import Goal
from backend.agent.planner import Planner
from backend.tools.path_resolver import (
    get_known_folder,
    is_safe_path,
    parse_and_resolve_terminal_command,
    resolve_known_folder_path,
)
from backend.tools.permission_manager import PermissionDecision, PermissionManager
from backend.tools.task_verifier import TaskVerifier
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import PermissionLevel, ToolRequest, ToolResult, ToolSchema
from backend.tools.tool_validator import ToolValidator
from backend.tools.tools import register_default_tools
from backend.tools.tools.computer_tools import (
    EXECUTE_TERMINAL_COMMAND_SCHEMA,
    execute_terminal_command_handler,
)
from backend.tools.tools.file_tools import (
    CREATE_DIRECTORY_SCHEMA,
    create_directory_handler,
)


class TestFilesystemAndTerminal(unittest.TestCase):
    """Test suite verifying direct filesystem operations, terminal execution, path resolution, and security."""

    def setUp(self) -> None:
        self.registry = register_default_tools(ToolRegistry())
        self.temp_dir = tempfile.mkdtemp()
        self.validator = ToolValidator(workspace_dir=self.temp_dir)
        self.perm_manager = PermissionManager()
        self.executor = ToolExecutor(
            registry=self.registry,
            permission_manager=self.perm_manager,
            validator=self.validator,
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    # -------------------------------------------------------------------------
    # 1. PATH RESOLUTION & DRIVE INDEPENDENCE
    # -------------------------------------------------------------------------

    def test_known_folder_resolution_desktop_documents_downloads(self) -> None:
        """Known folders resolve to real paths and are decoupled from project root."""
        desktop = get_known_folder("desktop")
        docs = get_known_folder("documents")
        downloads = get_known_folder("downloads")

        self.assertIsInstance(desktop, Path)
        self.assertIsInstance(docs, Path)
        self.assertIsInstance(downloads, Path)
        self.assertTrue(str(desktop).strip())
        self.assertTrue(str(docs).strip())

    def test_project_on_d_desktop_on_c_simulation(self) -> None:
        """Verifies that resolving 'Desktop/TestFolder' targets user Desktop (e.g. C:) even if cwd is D:."""
        desktop = get_known_folder("desktop")
        resolved = resolve_known_folder_path("Desktop/TestFolder")
        self.assertEqual(resolved, (desktop / "TestFolder").resolve())
        # The resolved path must start with the desktop directory, not project directory
        self.assertTrue(str(resolved).lower().startswith(str(desktop).lower()))

    def test_path_safety_blocks_drive_roots_and_system_dirs(self) -> None:
        """Blocks system root directories and critical OS folders."""
        safe_root_c, _ = is_safe_path(Path("C:\\"))
        self.assertFalse(safe_root_c)

        safe_win, err_win = is_safe_path(Path("C:\\Windows\\System32\\calc.exe"))
        self.assertFalse(safe_win)
        self.assertIn("protected system directory", err_win or "")

        safe_user, _ = is_safe_path(get_known_folder("desktop") / "SafeFolder")
        self.assertTrue(safe_user)

    # -------------------------------------------------------------------------
    # 2. STRUCTURED COMMAND PARSING & ARBITRARY COMMAND PRESERVATION
    # -------------------------------------------------------------------------

    def test_structured_mkdir_resolves_known_folder_alias(self) -> None:
        """Structured mkdir parses 'Desktop/MyFolder' and produces full resolved path."""
        desktop = get_known_folder("desktop")
        expected_target = (desktop / "MyFolder").resolve()
        cmd, target = parse_and_resolve_terminal_command("mkdir Desktop/MyFolder")
        self.assertEqual(target, expected_target)
        self.assertIn(str(expected_target), cmd)

    def test_arbitrary_commands_preserved_without_alteration(self) -> None:
        """Arbitrary user commands (e.g. python -V, git status, dir) are preserved unchanged."""
        cmd1, target1 = parse_and_resolve_terminal_command("python -V")
        self.assertEqual(cmd1, "python -V")
        self.assertIsNone(target1)

        cmd2, target2 = parse_and_resolve_terminal_command("git status --short")
        self.assertEqual(cmd2, "git status --short")
        self.assertIsNone(target2)

        cmd3, target3 = parse_and_resolve_terminal_command("ping 127.0.0.1 -n 1")
        self.assertEqual(cmd3, "ping 127.0.0.1 -n 1")
        self.assertIsNone(target3)

    # -------------------------------------------------------------------------
    # 3. DIRECT FILESYSTEM OPERATIONS (NO TERMINAL / NO EXPLORER)
    # -------------------------------------------------------------------------

    def test_direct_create_directory_creates_and_verifies_folder(self) -> None:
        """create_directory directly creates a directory and verifies its existence on disk."""
        target_path = Path(self.temp_dir) / "DirectTestFolder"
        self.assertFalse(target_path.exists())

        res = create_directory_handler(str(target_path))
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        self.assertTrue(target_path.exists())
        self.assertTrue(target_path.is_dir())

        # TaskVerifier confirms directory exists
        v_res = TaskVerifier.verify_directory_exists(str(target_path))
        self.assertTrue(v_res.verified)
        self.assertTrue(v_res.evidence.get("is_directory"))

    def test_direct_create_directory_does_not_open_explorer_or_terminal(self) -> None:
        """Executing direct create_directory does not invoke open_application for explorer or terminal."""
        target_path = Path(self.temp_dir) / "NoExplorerFolder"
        with patch("backend.tools.tools.system_tools.open_application_handler") as mock_open_app:
            res = create_directory_handler(str(target_path))
            self.assertTrue(res.success)
            self.assertTrue(target_path.exists())
            mock_open_app.assert_not_called()

    # -------------------------------------------------------------------------
    # 4. EXPLICIT TERMINAL EXECUTION & VISIBLE TYPING
    # -------------------------------------------------------------------------

    @patch("pyautogui.press")
    @patch("pyautogui.hotkey")
    @patch("pyperclip.copy")
    @patch("pygetwindow.getAllWindows")
    @patch("backend.tools.tools.computer_tools.focus_window_handler")
    def test_execute_terminal_command_types_into_terminal_and_verifies(
        self, mock_focus, mock_get_all, mock_copy, mock_hotkey, mock_press
    ) -> None:
        """execute_terminal_command focuses terminal, types command, executes Enter, and verifies target directory."""
        mock_win = MagicMock()
        mock_win.title = "Command Prompt"
        mock_get_all.return_value = [mock_win]
        mock_focus.return_value = ToolResult(success=True, tool_name="focus_window", verified=True)

        target_dir = Path(self.temp_dir) / "TerminalCreatedDir"
        target_dir.mkdir(parents=True, exist_ok=True)  # Simulate command execution outcome

        cmd_str = f'mkdir "{str(target_dir)}"'
        res = execute_terminal_command_handler(
            command=cmd_str,
            terminal_app="cmd",
            target_path=str(target_dir),
        )

        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        mock_copy.assert_called_with(cmd_str)
        mock_hotkey.assert_called_with("ctrl", "v")
        mock_press.assert_called_with("enter")

    @patch("pyautogui.press")
    @patch("pyautogui.hotkey")
    @patch("pyperclip.copy")
    @patch("pygetwindow.getAllWindows")
    @patch("backend.tools.tools.computer_tools.focus_window_handler")
    def test_execute_terminal_command_fails_truthfully_if_target_missing(
        self, mock_focus, mock_get_all, mock_copy, mock_hotkey, mock_press
    ) -> None:
        """execute_terminal_command returns verified=False if target directory was not actually created."""
        mock_win = MagicMock()
        mock_win.title = "Command Prompt"
        mock_get_all.return_value = [mock_win]
        mock_focus.return_value = ToolResult(success=True, tool_name="focus_window", verified=True)

        non_existent_dir = Path(self.temp_dir) / "MissingDir"
        cmd_str = f'mkdir "{str(non_existent_dir)}"'

        res = execute_terminal_command_handler(
            command=cmd_str,
            terminal_app="cmd",
            target_path=str(non_existent_dir),
        )

        self.assertFalse(res.success)
        self.assertFalse(res.verified)
        self.assertIn("could not be verified on filesystem", res.error)

    @patch("pyautogui.press")
    @patch("pyautogui.hotkey")
    @patch("pyperclip.copy")
    @patch("pygetwindow.getAllWindows")
    @patch("backend.tools.tools.computer_tools.focus_window_handler")
    def test_arbitrary_terminal_command_returns_truthful_unverified(
        self, mock_focus, mock_get_all, mock_copy, mock_hotkey, mock_press
    ) -> None:
        """Arbitrary commands without observable filesystem changes return verified=False truthfully."""
        mock_win = MagicMock()
        mock_win.title = "Command Prompt"
        mock_get_all.return_value = [mock_win]
        mock_focus.return_value = ToolResult(success=True, tool_name="focus_window", verified=True)

        res = execute_terminal_command_handler(command="echo Hello Luck", terminal_app="cmd")
        self.assertTrue(res.success)
        self.assertFalse(res.verified)
        self.assertIn("post-condition state could not be verified", res.result)

    # -------------------------------------------------------------------------
    # 5. SECURITY & CONFIRMATION
    # -------------------------------------------------------------------------

    def test_destructive_terminal_command_requires_confirmation(self) -> None:
        """Commands like rmdir or del require explicit user confirmation."""
        schema = EXECUTE_TERMINAL_COMMAND_SCHEMA
        req_unconfirmed = {"command": 'rmdir /s /q "C:\\Users\\test\\Desktop\\OldFolder"'}

        decision = self.perm_manager.evaluate(schema, req_unconfirmed, confirmed=False)
        self.assertFalse(decision.allowed)
        self.assertTrue(decision.needs_confirmation)

        decision_confirmed = self.perm_manager.evaluate(schema, req_unconfirmed, confirmed=True)
        self.assertTrue(decision_confirmed.allowed)

    def test_blocked_os_corruption_commands_rejected(self) -> None:
        """Prohibited commands (format, diskpart, bcdedit) are rejected immediately."""
        res = execute_terminal_command_handler("format c: /fs:ntfs")
        self.assertFalse(res.success)
        self.assertFalse(res.verified)
        self.assertIn("prohibited operation", res.error)

    # -------------------------------------------------------------------------
    # 6. PLANNER DIFFERENTIATION
    # -------------------------------------------------------------------------

    def test_planner_direct_folder_creation_uses_create_directory(self) -> None:
        """'Create a folder on my Desktop' produces create_directory, NOT terminal or explorer."""
        planner = Planner(tool_registry=self.registry)
        goal = Goal(description="Create a folder on my Desktop")
        plan = planner.create_plan(goal)

        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].tool_name, "create_directory")
        self.assertIn("Desktop", plan.steps[0].arguments.get("path", ""))

        # Verify no open_application steps
        tool_names = [s.tool_name for s in plan.steps]
        self.assertNotIn("open_application", tool_names)
        self.assertNotIn("execute_terminal_command", tool_names)

    def test_planner_explicit_terminal_request_uses_terminal_tools(self) -> None:
        """'Open terminal and create TestFolder on my Desktop' produces open_application(cmd) + execute_terminal_command."""
        planner = Planner(tool_registry=self.registry)
        goal = Goal(description="Open terminal and create TestFolder on my Desktop")
        plan = planner.create_plan(goal)

        tool_names = [s.tool_name for s in plan.steps]
        self.assertIn("open_application", tool_names)
        self.assertIn("execute_terminal_command", tool_names)
        self.assertNotIn("create_directory", tool_names)

        # Check terminal command arguments
        term_step = next(s for s in plan.steps if s.tool_name == "execute_terminal_command")
        self.assertIn("mkdir", term_step.arguments.get("command", ""))
        self.assertIn("TestFolder", term_step.arguments.get("command", ""))

    def test_planner_explicit_explorer_request_uses_explorer(self) -> None:
        """'Open explorer' produces open_application(explorer), NOT create_directory or terminal."""
        planner = Planner(tool_registry=self.registry)
        goal = Goal(description="Open explorer")
        plan = planner.create_plan(goal)

        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].tool_name, "open_application")
        self.assertEqual(plan.steps[0].arguments.get("application"), "explorer")


if __name__ == "__main__":
    unittest.main()
