"""Tests for AIOrbWidget dynamic beat visualization."""

import unittest
import tkinter as tk
from backend.voice.voice_state import VoiceState
from frontend.ui.ai_orb import AIOrbWidget


class TestAIOrbWidget(unittest.TestCase):
    """Test AIOrbWidget initialization, state updates, and audio level handling."""

    def setUp(self) -> None:
        try:
            self.root = tk.Tk()
            self.root.withdraw()
            self.widget = AIOrbWidget(self.root)
        except tk.TclError:
            self.skipTest("Tkinter display not available")

    def tearDown(self) -> None:
        if hasattr(self, "widget") and self.widget:
            if self.widget._anim_job:
                self.widget.after_cancel(self.widget._anim_job)
            self.widget.destroy()
        if hasattr(self, "root") and self.root:
            self.root.destroy()

    def test_voice_states_modulation(self) -> None:
        for state in [VoiceState.SPEAKING, VoiceState.LISTENING, VoiceState.PROCESSING, VoiceState.IDLE]:
            self.widget.set_voice_state(state)
            self.assertEqual(self.widget._state, state)
            self.widget._draw()

    def test_set_audio_level(self) -> None:
        self.widget.set_audio_level(0.85)
        self.assertEqual(self.widget._audio_level, 0.85)
        self.widget._draw()


if __name__ == "__main__":
    unittest.main()
