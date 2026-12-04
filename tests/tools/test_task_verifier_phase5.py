"""Tests for Phase 5 TaskVerifier methods and standardized TaskVerificationResult."""

import unittest
from unittest.mock import MagicMock, patch

from backend.tools.execution_context import ExecutionContext
from backend.tools.task_verifier import TaskVerificationResult, TaskVerifier


class TestTaskVerifierPhase5(unittest.TestCase):
    def setUp(self) -> None:
        ExecutionContext.reset_instance()
        self.ctx = ExecutionContext.get_instance()

    def test_standardized_task_verification_result(self) -> None:
        """TaskVerificationResult must expose standard 5 fields and backwards-compatible aliases."""
        res = TaskVerificationResult(
            action_attempted="type_text",
            observation_attempted=True,
            verification_method="win32_edit_control_inspection",
            verified=True,
            evidence={"expected": "hello", "observed": "hello"},
        )
        self.assertEqual(res.action_attempted, "type_text")
        self.assertEqual(res.action_performed, "type_text")
        self.assertTrue(res.observation_attempted)
        self.assertTrue(res.verification_attempted)
        self.assertEqual(res.verification_method, "win32_edit_control_inspection")
        self.assertTrue(res.verified)
        self.assertEqual(res.evidence["expected"], "hello")
        self.assertEqual(res.verification_details["observed"], "hello")

        d = res.to_dict()
        self.assertIn("action_attempted", d)
        self.assertIn("observation_attempted", d)
        self.assertIn("verification_method", d)
        self.assertIn("verified", d)
        self.assertIn("evidence", d)

    def test_verify_typed_text_unconfirmed(self) -> None:
        """Typing must never report verified=True if text cannot be found in edit control."""
        with patch("pygetwindow.getActiveWindow") as mock_active:
            mock_win = MagicMock()
            mock_win.title = "Untitled - Notepad"
            mock_win._hWnd = 12345
            mock_active.return_value = mock_win

            with patch("win32gui.FindWindowEx") as mock_find, \
                 patch("win32gui.SendMessage") as mock_send, \
                 patch("win32gui.GetWindowText") as mock_get_text:
                mock_find.return_value = 67890
                mock_send.return_value = 20
                mock_get_text.return_value = "different text content"

                res = TaskVerifier.verify_typed_text("My Secret Note", window_title="Notepad")
                self.assertFalse(res.verified)
                self.assertEqual(res.verification_method, "unconfirmed_visual")
                self.assertEqual(res.evidence["status"], "text_presence_unconfirmed")

    def test_verify_typed_text_confirmed(self) -> None:
        """Typing reports verified=True when text is found in edit control."""
        with patch("pygetwindow.getActiveWindow") as mock_active:
            mock_win = MagicMock()
            mock_win.title = "Untitled - Notepad"
            mock_win._hWnd = 12345
            mock_active.return_value = mock_win

            with patch("win32gui.FindWindowEx") as mock_find, \
                 patch("win32gui.SendMessage") as mock_send, \
                 patch("win32gui.GetWindowText") as mock_get_text:
                mock_find.return_value = 67890
                mock_send.return_value = 50
                mock_get_text.return_value = "Here is My Secret Note saved in notepad."

                res = TaskVerifier.verify_typed_text("My Secret Note", window_title="Notepad")
                self.assertTrue(res.verified)
                self.assertEqual(res.verification_method, "win32_edit_control_inspection")
                self.assertIn("My Secret Note", res.evidence["observed_snippet"])

    def test_verify_app_opened(self) -> None:
        with patch("pygetwindow.getActiveWindow") as mock_active, \
             patch("pygetwindow.getAllWindows") as mock_all:
            mock_win = MagicMock()
            mock_win.title = "Calculator"
            mock_win.isActive = True
            mock_active.return_value = mock_win
            mock_all.return_value = [mock_win]

            res = TaskVerifier.verify_app_opened("calc", ["calculator", "calc"])
            self.assertTrue(res.verified)
            self.assertEqual(res.evidence["app_key"], "calc")
            self.assertEqual(res.evidence["matched_title"], "Calculator")

    def test_verify_app_closed(self) -> None:
        with patch("pygetwindow.getAllWindows") as mock_all:
            mock_all.return_value = []
            res = TaskVerifier.verify_app_closed("notepad", ["notepad"])
            self.assertTrue(res.verified)
            self.assertTrue(res.evidence["closed"])

    def test_verify_amazon_search(self) -> None:
        with patch("pygetwindow.getAllWindows") as mock_all:
            mock_win = MagicMock()
            mock_win.title = "Amazon.in : noise cancelling headphones - Google Chrome"
            mock_all.return_value = [mock_win]

            res = TaskVerifier.verify_amazon_search("noise cancelling headphones", domain="amazon.in")
            self.assertTrue(res.verified)
            self.assertIn("Amazon", res.evidence["matched_window"])

    def test_verify_maps_directions(self) -> None:
        with patch("pygetwindow.getAllWindows") as mock_all:
            mock_win = MagicMock()
            mock_win.title = "Current Location to Vijayawada - Google Maps - Chrome"
            mock_all.return_value = [mock_win]

            res = TaskVerifier.verify_maps_directions(destination="Vijayawada", origin="Current Location")
            self.assertTrue(res.verified)
            self.assertEqual(res.evidence["destination"], "Vijayawada")

    def test_verify_youtube_state_distinguishes_opened_from_playback(self) -> None:
        with patch("pygetwindow.getAllWindows") as mock_all:
            mock_win = MagicMock()
            mock_win.title = "Lofi Hip Hop Radio - YouTube - Google Chrome"
            mock_all.return_value = [mock_win]

            # 1. When playback is not required: video_opened is enough
            res_opened = TaskVerifier.verify_youtube_state("lofi hip hop", require_playback=False)
            self.assertTrue(res_opened.verified)
            self.assertTrue(res_opened.evidence["video_opened"])
            self.assertFalse(res_opened.evidence["playback_verified"])

            # 2. When playback is required: strictly False unless playback signal is confirmed!
            res_playing_unconfirmed = TaskVerifier.verify_youtube_state("lofi hip hop", require_playback=True)
            self.assertFalse(res_playing_unconfirmed.verified)
            self.assertTrue(res_playing_unconfirmed.evidence["video_opened"])
            self.assertFalse(res_playing_unconfirmed.evidence["playback_verified"])

            # 3. With explicit playback signal: True
            self.ctx._mock_playback_signal = True
            res_playing_confirmed = TaskVerifier.verify_youtube_state("lofi hip hop", require_playback=True)
            self.assertTrue(res_playing_confirmed.verified)
            self.assertTrue(res_playing_confirmed.evidence["playback_verified"])

    def test_verify_ui_state_transition(self) -> None:
        before = {"active_window": "Window A", "cursor_position": [100, 200], "clipboard_length": 0}
        after = {"active_window": "Window B", "cursor_position": [150, 250], "clipboard_length": 15}

        res = TaskVerifier.verify_ui_state_transition("mouse_click", before, after)
        self.assertTrue(res.verified)
        self.assertTrue(res.evidence["transition_observed"])
        self.assertIn("active_window", res.evidence["diffs"])

        # No transition case
        res_no_change = TaskVerifier.verify_ui_state_transition("noop", before, before)
        self.assertFalse(res_no_change.verified)
        self.assertFalse(res_no_change.evidence["transition_observed"])


if __name__ == "__main__":
    unittest.main()
