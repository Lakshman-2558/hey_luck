"""Tests for Voice Privacy, in-memory constraints, raw-audio discard, and storage protection.

Phase 9: Centralized Privacy, Blackout and Voice Security.
"""

import unittest

from backend.security import (
    VoicePrivacyController,
    VoicePrivacyViolationError,
)


class TestVoicePrivacy(unittest.TestCase):
    """Test suite for voice privacy guarantees."""

    def setUp(self) -> None:
        self.controller = VoicePrivacyController()

    def test_recording_disabled_by_default(self) -> None:
        """allow_voice_recording must be False by default."""
        self.assertFalse(self.controller.allow_voice_recording)
        self.assertFalse(self.controller.is_recording_active)

    def test_start_recording_without_permission_raises_error(self) -> None:
        """Attempting to start recording when allow_voice_recording=False raises VoicePrivacyViolationError."""
        with self.assertRaises(VoicePrivacyViolationError):
            self.controller.start_recording()
        self.assertFalse(self.controller.is_recording_active)

    def test_explicit_recording_workflow(self) -> None:
        """When allow_voice_recording is explicitly enabled, recording starts and stops cleanly."""
        self.controller.allow_voice_recording = True
        self.assertTrue(self.controller.allow_voice_recording)

        self.controller.start_recording()
        self.assertTrue(self.controller.is_recording_active)

        self.controller.stop_recording()
        self.assertFalse(self.controller.is_recording_active)

        # Disabling permission automatically deactivates active recording
        self.controller.start_recording()
        self.assertTrue(self.controller.is_recording_active)
        self.controller.allow_voice_recording = False
        self.assertFalse(self.controller.is_recording_active)

    def test_discard_raw_audio_clears_buffer(self) -> None:
        """discard_raw_audio wipes frame buffers from audio objects."""
        class DummyAudio:
            def __init__(self) -> None:
                self.frame_data = b"raw_pcm_audio_bytes_12345678"

        dummy = DummyAudio()
        self.assertEqual(len(dummy.frame_data), 28)

        self.controller.discard_raw_audio(dummy)
        self.assertEqual(len(dummy.frame_data), 0)

    def test_storage_validation_blocks_binary_audio_streams(self) -> None:
        """Attempting to store binary audio (WAV/RIFF, Ogg, FLAC) raises VoicePrivacyViolationError."""
        riff_audio = b"RIFF" + b"\x00" * 100
        with self.assertRaises(VoicePrivacyViolationError):
            self.controller.validate_storage_payload(riff_audio)

        ogg_audio = b"OggS" + b"\x00" * 100
        with self.assertRaises(VoicePrivacyViolationError):
            self.controller.validate_storage_payload(ogg_audio)

        # In nested dictionary
        nested_dict = {
            "session_id": "123",
            "metadata": {
                "audio_recording": riff_audio,
            }
        }
        with self.assertRaises(VoicePrivacyViolationError):
            self.controller.validate_storage_payload(nested_dict)

    def test_storage_validation_blocks_string_audio_dumps(self) -> None:
        """Attempting to store base64 audio data URI or raw RIFF repr raises VoicePrivacyViolationError."""
        audio_uri = "data:audio/wav;base64,UklGRi4AAABXQVZFZm10IBAAAAABAAEA..."
        with self.assertRaises(VoicePrivacyViolationError):
            self.controller.validate_storage_payload(audio_uri)

        raw_riff_str = "b'RIFF\\x24\\x00\\x00\\x00WAVEfmt \\x10\\x00\\x00\\x00...'" + "x" * 50
        with self.assertRaises(VoicePrivacyViolationError):
            self.controller.validate_storage_payload(raw_riff_str)

    def test_observable_hardware_state_tracking(self) -> None:
        """Controller accurately tracks and exposes actual microphone and camera state."""
        self.assertFalse(self.controller.is_microphone_active)
        self.assertFalse(self.controller.is_camera_active)

        self.controller.set_microphone_active(True)
        self.assertTrue(self.controller.is_microphone_active)

        self.controller.set_camera_active(True)
        self.assertTrue(self.controller.is_camera_active)

        self.controller.set_microphone_active(False)
        self.controller.set_camera_active(False)
        self.assertFalse(self.controller.is_microphone_active)
        self.assertFalse(self.controller.is_camera_active)


if __name__ == "__main__":
    unittest.main()
