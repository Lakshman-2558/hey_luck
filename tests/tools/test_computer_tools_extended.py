"""Unit tests for extended computer tools (double click, select all, copy, paste, save file)."""

import unittest
from unittest.mock import MagicMock, patch

from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import ToolRequest
from backend.tools.tools import register_default_tools
from backend.tools.tools.computer_tools import (
    copy_to_clipboard_handler,
    double_click_handler,
    paste_from_clipboard_handler,
    press_key_handler,
    save_file_handler,
    select_all_handler,
)


class TestComputerToolsExtended(unittest.TestCase):
    def setUp(self):
        self.registry = register_default_tools(ToolRegistry())
        self.executor = ToolExecutor(registry=self.registry)

    @patch("pyautogui.size", return_value=(1920, 1080))
    @patch("pyautogui.click")
    def test_double_click_with_coordinates(self, mock_click, mock_size):
        res = double_click_handler(x=500, y=300)
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        mock_click.assert_called_with(x=500, y=300, clicks=2, button="left")

    @patch("pyautogui.size", return_value=(1920, 1080))
    def test_double_click_out_of_bounds(self, mock_size):
        res = double_click_handler(x=5000, y=5000)
        self.assertFalse(res.success)
        self.assertFalse(res.verified)
        self.assertIn("out of screen bounds", res.error)

    @patch("pyautogui.hotkey")
    @patch("pygetwindow.getActiveWindow")
    def test_select_all(self, mock_get_active, mock_hotkey):
        mock_win = MagicMock()
        mock_win.title = "Visual Studio Code"
        mock_get_active.return_value = mock_win

        res = select_all_handler()
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        mock_hotkey.assert_called_with("ctrl", "a")
        self.assertIn("Visual Studio Code", res.result)

    @patch("pyperclip.copy")
    @patch("pyperclip.paste", return_value="Verified text to copy")
    def test_copy_to_clipboard_direct_text(self, mock_paste, mock_copy):
        res = copy_to_clipboard_handler(text="Verified text to copy")
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        mock_copy.assert_called_with("Verified text to copy")

    @patch("pyautogui.hotkey")
    @patch("pyperclip.paste", return_value="Pasted buffer")
    @patch("pygetwindow.getActiveWindow")
    def test_paste_from_clipboard(self, mock_get_active, mock_paste, mock_hotkey):
        mock_win = MagicMock()
        mock_win.title = "Notepad"
        mock_get_active.return_value = mock_win

        res = paste_from_clipboard_handler()
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        mock_hotkey.assert_called_with("ctrl", "v")

    @patch("pyautogui.hotkey")
    @patch("pygetwindow.getActiveWindow")
    def test_save_file_shortcut(self, mock_get_active, mock_hotkey):
        mock_win = MagicMock()
        mock_win.title = "Document - Word"
        mock_get_active.return_value = mock_win

        res = save_file_handler()
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        mock_hotkey.assert_called_with("ctrl", "s")

    @patch("pyautogui.press")
    def test_press_key_allowlist(self, mock_press):
        for k in ("enter", "escape", "esc", "tab", "space", "backspace"):
            res = press_key_handler(key=k)
            self.assertTrue(res.success)
            mock_press.assert_called_with(k)

    def test_press_key_disallowed(self):
        res = press_key_handler(key="invalid_unknown_key_123")
        self.assertFalse(res.success)
        self.assertIn("not in the approved key allowlist", res.error)


if __name__ == "__main__":
    unittest.main()
