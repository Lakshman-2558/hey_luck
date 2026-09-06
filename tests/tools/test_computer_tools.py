"""Unit tests for Computer Control & Browser Expansion tools (Phase 4 Expansion)."""

import unittest
from unittest.mock import MagicMock, patch

from backend.tools.tool_schema import PermissionLevel
from backend.tools.tools.browser_tools import (
    NAVIGATE_BROWSER_SCHEMA,
    OPEN_BROWSER_SCHEMA,
    SEARCH_YOUTUBE_AND_PLAY_SCHEMA,
    open_browser_handler,

    search_youtube_and_play_handler,
)
from backend.tools.tools.computer_tools import (
    FOCUS_WINDOW_SCHEMA,
    MOUSE_CLICK_SCHEMA,
    PRESS_HOTKEY_SCHEMA,
    PRESS_KEY_SCHEMA,
    SCROLL_SCHEMA,
    TYPE_TEXT_SCHEMA,
    focus_window_handler,
    mouse_click_handler,
    press_hotkey_handler,
    press_key_handler,
    scroll_handler,
    type_text_handler,
)
from backend.tools.tools.system_tools import open_application_handler


class TestComputerTools(unittest.TestCase):
    def test_focus_window_empty_title(self):
        res = focus_window_handler("")
        self.assertFalse(res.success)
        self.assertIn("cannot be empty", res.error)

    @patch("pygetwindow.getWindowsWithTitle")
    def test_focus_window_success(self, mock_get_windows):
        mock_win = MagicMock()
        mock_win.title = "Untitled - Notepad"
        mock_win.isMinimized = False
        mock_get_windows.return_value = [mock_win]

        res = focus_window_handler("Notepad")
        self.assertTrue(res.success)
        self.assertIn("Notepad", res.result)
        mock_win.activate.assert_called_once()

    @patch("pygetwindow.getWindowsWithTitle")
    @patch("pygetwindow.getAllWindows")
    def test_focus_window_not_found(self, mock_get_all, mock_get_title):
        mock_get_title.return_value = []
        mock_get_all.return_value = []

        res = focus_window_handler("NonExistentWindow")
        self.assertFalse(res.success)
        self.assertIn("No active window found", res.error)

    def test_type_text_empty(self):
        res = type_text_handler("")
        self.assertFalse(res.success)
        self.assertIn("cannot be empty", res.error)

    def test_type_text_exceeds_max_length(self):
        huge_text = "A" * 5001
        res = type_text_handler(huge_text)
        self.assertFalse(res.success)
        self.assertIn("exceeds safety limit", res.error)

    @patch("pygetwindow.getActiveWindow")
    @patch("pyautogui.hotkey")
    @patch("pyperclip.copy")
    def test_type_text_unverified_content(self, mock_copy, mock_hotkey, mock_active):
        mock_win = MagicMock()
        mock_win.title = "Untitled - Notepad"
        mock_active.return_value = mock_win
        res = type_text_handler("Hello World Lakshman")
        self.assertTrue(res.success)
        self.assertFalse(res.verified)
        self.assertIn("Dispatched 20 characters", res.result)
        self.assertEqual(res.metadata.get("status"), "executed but not verified")
        mock_copy.assert_called_once_with("Hello World Lakshman")
        mock_hotkey.assert_called_once_with("ctrl", "v")

    @patch("pyautogui.press")
    def test_press_key_success(self, mock_press):
        res = press_key_handler("enter")
        self.assertTrue(res.success)
        self.assertFalse(res.verified)
        self.assertEqual(res.metadata.get("status"), "executed but not verified")
        mock_press.assert_called_once_with("enter")

    def test_press_key_unapproved(self):
        res = press_key_handler("invalid_command_key")
        self.assertFalse(res.success)
        self.assertIn("not in the approved key allowlist", res.error)

    @patch("pyautogui.hotkey")
    def test_press_hotkey_success(self, mock_hotkey):
        res = press_hotkey_handler(["ctrl", "s"])
        self.assertTrue(res.success)
        self.assertFalse(res.verified)
        self.assertEqual(res.metadata.get("status"), "executed but not verified")
        mock_hotkey.assert_called_once_with("ctrl", "s")

    @patch("pyautogui.size", return_value=(1920, 1080))
    @patch("pyautogui.click")
    def test_mouse_click_success(self, mock_click, mock_size):
        res = mouse_click_handler(x=100, y=200, clicks=1, button="left")
        self.assertTrue(res.success)
        self.assertFalse(res.verified)
        self.assertEqual(res.metadata.get("status"), "executed but not verified")
        mock_click.assert_called_once_with(x=100, y=200, clicks=1, button="left")

    @patch("pyautogui.size", return_value=(1920, 1080))
    def test_mouse_click_out_of_bounds(self, mock_size):
        res = mouse_click_handler(x=5000, y=5000)
        self.assertFalse(res.success)
        self.assertFalse(res.verified)
        self.assertIn("out of screen bounds", res.error)

    @patch("pyautogui.scroll")
    def test_scroll_success(self, mock_scroll):
        res = scroll_handler(amount=-300)
        self.assertTrue(res.success)
        self.assertFalse(res.verified)
        self.assertEqual(res.metadata.get("status"), "executed but not verified")
        mock_scroll.assert_called_once_with(-300)

    @patch("pygetwindow.getAllWindows")
    @patch("backend.tools.tools.browser_tools.resolve_youtube_video_id")
    @patch("webbrowser.open")
    def test_search_youtube_and_play(self, mock_open, mock_resolve, mock_get_all):
        mock_open.return_value = True
        mock_resolve.return_value = "dQw4w9WgXcQ"
        mock_win = MagicMock()
        mock_win.title = "YouTube - FastAPI vs Flask - Google Chrome"
        mock_get_all.return_value = [mock_win]
        res = search_youtube_and_play_handler("FastAPI vs Flask tutorial")
        self.assertTrue(res.success)
        self.assertFalse(res.verified)
        self.assertFalse(res.metadata.get("playback_verified", True))
        self.assertEqual(res.metadata.get("status"), "executed but not verified")
        mock_open.assert_called_once()
        self.assertIn("autoplay=1", res.metadata["url"])

    @patch("pygetwindow.getAllWindows")
    @patch("pyautogui.press")
    def test_play_media_handler(self, mock_press, mock_get_all):
        from backend.tools.tools.computer_tools import PLAY_MEDIA_SCHEMA, play_media_handler
        mock_win = MagicMock()
        mock_win.title = "YouTube - Google Chrome"
        mock_get_all.return_value = [mock_win]
        res = play_media_handler("play")
        self.assertTrue(res.success)
        self.assertIn("play", res.result.lower())
        self.assertTrue(res.verified)
        mock_press.assert_called_once_with("k")

    @patch("backend.tools.tools.computer_tools.focus_window_handler")
    @patch("pyautogui.click")
    def test_click_element_handler(self, mock_click, mock_focus):
        from backend.tools.tools.computer_tools import CLICK_ELEMENT_SCHEMA, click_element_handler
        from backend.tools.tool_schema import ToolResult
        mock_focus.return_value = ToolResult(success=True, tool_name="focus_window", result="Focused Notepad")
        res = click_element_handler(x=200, y=300, window_title="Notepad")
        self.assertTrue(res.success)
        mock_focus.assert_called_once_with("Notepad")
        mock_click.assert_called_once_with(x=200, y=300, clicks=1, button="left")

    @patch("subprocess.Popen")
    @patch("pygetwindow.getWindowsWithTitle")
    @patch("pyautogui.write")
    def test_notepad_workflow_sequence(self, mock_write, mock_get_win, mock_popen):
        # Step 1: Open Notepad
        res_open = open_application_handler("notepad")
        self.assertTrue(res_open.success)

        # Step 2: Focus Notepad window
        mock_win = MagicMock()
        mock_win.title = "Untitled - Notepad"
        mock_win.isMinimized = False
        mock_get_win.return_value = [mock_win]

        res_focus = focus_window_handler("Notepad")
        self.assertTrue(res_focus.success)

        # Step 3: Type text into Notepad
        res_type = type_text_handler("My name is Lakshman. Building Hey Luck.")
        self.assertTrue(res_type.success)

    def test_schemas(self):
        from backend.tools.tools.computer_tools import CLICK_ELEMENT_SCHEMA, PLAY_MEDIA_SCHEMA
        self.assertEqual(FOCUS_WINDOW_SCHEMA.name, "focus_window")
        self.assertEqual(TYPE_TEXT_SCHEMA.name, "type_text")
        self.assertEqual(PRESS_KEY_SCHEMA.name, "press_key")
        self.assertEqual(PRESS_HOTKEY_SCHEMA.name, "press_hotkey")
        self.assertEqual(MOUSE_CLICK_SCHEMA.name, "mouse_click")
        self.assertEqual(SCROLL_SCHEMA.name, "scroll")
        self.assertEqual(PLAY_MEDIA_SCHEMA.name, "play_media")
        self.assertEqual(CLICK_ELEMENT_SCHEMA.name, "click_element")
        self.assertEqual(OPEN_BROWSER_SCHEMA.name, "open_browser")
        self.assertEqual(NAVIGATE_BROWSER_SCHEMA.name, "navigate_browser")
        self.assertEqual(SEARCH_YOUTUBE_AND_PLAY_SCHEMA.name, "search_youtube_and_play")


if __name__ == "__main__":
    unittest.main()
