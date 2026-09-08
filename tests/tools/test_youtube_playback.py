"""Unit tests for YouTube search and playback verification lifecycle."""

import unittest
from unittest.mock import MagicMock, patch

from backend.tools.execution_context import ExecutionContext
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tools import register_default_tools
from backend.tools.tools.browser_tools import (
    resolve_youtube_video_id,
    search_youtube_and_play_handler,
)


class TestYouTubePlayback(unittest.TestCase):
    def setUp(self):
        ExecutionContext.reset_instance()
        self.registry = register_default_tools(ToolRegistry())
        self.executor = ToolExecutor(registry=self.registry)

    def tearDown(self):
        ExecutionContext.reset_instance()

    @patch("backend.tools.tools.browser_tools.resolve_youtube_video_id", return_value="dQw4w9WgXcQ")
    @patch("webbrowser.open", return_value=True)
    @patch("pyautogui.press")
    def test_youtube_opened_but_unverified_signal(self, mock_press, mock_open, mock_resolve):
        """When browser opens and play keystroke is sent, but playback signal is unobservable: verified=False."""
        res = search_youtube_and_play_handler(query="Never Gonna Give You Up")

        self.assertTrue(res.success)
        self.assertFalse(res.verified)
        self.assertEqual(res.metadata.get("status"), "opened but playback not verified")
        self.assertTrue(res.metadata.get("searched"))
        self.assertTrue(res.metadata.get("video_opened"))
        self.assertTrue(res.metadata.get("play_action_sent"))
        self.assertFalse(res.metadata.get("playback_verified"))
        self.assertIn("opened but playback not verified", res.result.lower())
        mock_open.assert_called_once()
        mock_press.assert_called_with("k")

    @patch("backend.tools.tools.browser_tools.resolve_youtube_video_id", return_value="dQw4w9WgXcQ")
    @patch("webbrowser.open", return_value=True)
    @patch("pyautogui.press")
    def test_youtube_verified_with_observable_signal(self, mock_press, mock_open, mock_resolve):
        """When observable playback signal is present: verified=True."""
        ctx = ExecutionContext.get_instance()
        ctx._mock_playback_signal = True

        res = search_youtube_and_play_handler(query="Never Gonna Give You Up")

        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        self.assertEqual(res.metadata.get("status"), "playback_verified")
        self.assertTrue(res.metadata.get("playback_verified"))
        self.assertIn("playback verified", res.result.lower())

    def test_youtube_empty_query_rejected(self):
        res = search_youtube_and_play_handler(query="")
        self.assertFalse(res.success)
        self.assertFalse(res.verified)
        self.assertIn("cannot be empty", res.error)

    @patch("urllib.request.urlopen")
    def test_resolve_youtube_video_id_watch_pattern(self, mock_urlopen):
        mock_resp = MagicMock()
        mock_resp.read.return_value = b'<html>... /watch?v=dQw4w9WgXcQ ...</html>'
        mock_resp.__enter__.return_value = mock_resp
        mock_urlopen.return_value = mock_resp

        vid = resolve_youtube_video_id("never gonna give you up")
        self.assertEqual(vid, "dQw4w9WgXcQ")

    @patch("urllib.request.urlopen")
    def test_resolve_youtube_video_id_json_pattern(self, mock_urlopen):
        mock_resp = MagicMock()
        mock_resp.read.return_value = b'<html>... "videoId":"dQw4w9WgXcQ" ...</html>'
        mock_resp.__enter__.return_value = mock_resp
        mock_urlopen.return_value = mock_resp

        vid = resolve_youtube_video_id("never gonna give you up")
        self.assertEqual(vid, "dQw4w9WgXcQ")

    @patch("urllib.request.urlopen", side_effect=Exception("Network error"))
    def test_resolve_youtube_video_id_network_error(self, mock_urlopen):
        vid = resolve_youtube_video_id("query that fails network")
        self.assertIsNone(vid)


if __name__ == "__main__":
    unittest.main()
