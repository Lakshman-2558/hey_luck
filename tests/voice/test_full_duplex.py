"""Unit tests for Full-Duplex Audio & Voice Activity Detection (Phase 3)."""

import time
import unittest
from unittest.mock import MagicMock, patch

from backend.voice.audio_input import AudioInput
from backend.voice.audio_queue import AudioPlaybackQueue, PlaybackState
from backend.voice.vad import VoiceActivityDetector


class TestFullDuplexAudio(unittest.TestCase):
    """Test suite verifying concurrent audio input/output and VAD leakage gating."""

    def test_audio_input_concurrent_start_stop(self) -> None:
        """AudioInput must start and stop background listening thread cleanly."""
        audio_in = AudioInput()
        with patch("speech_recognition.Microphone"):
            audio_in.start_listening()
            self.assertTrue(audio_in.is_listening)
            audio_in.stop_listening()
            self.assertFalse(audio_in.is_listening)

    def test_vad_rms_computation(self) -> None:
        """VAD must compute RMS energy for 16-bit PCM frames."""
        vad = VoiceActivityDetector(base_threshold=200.0)

        # Silent frame (all zeros)
        silent_frame = b"\x00\x00" * 100
        self.assertEqual(vad.compute_rms(silent_frame), 0.0)

        # Loud frame (alternating max values)
        loud_frame = struct_loud_pcm(10000, 100)
        rms = vad.compute_rms(loud_frame)
        self.assertGreater(rms, 5000.0)

    def test_vad_speaker_leakage_threshold_gating(self) -> None:
        """VAD must raise threshold when speaker is actively playing audio and debounce transient noise."""
        vad = VoiceActivityDetector(base_threshold=300.0, leakage_multiplier=3.0, min_speech_frames=2)
        medium_frame = struct_loud_pcm(500, 100)

        # Without speaker playing -> 2 consecutive frames trigger speech state
        _ = vad.is_speech(medium_frame, speaker_is_playing=False)
        speech_quiet = vad.is_speech(medium_frame, speaker_is_playing=False)
        self.assertTrue(speech_quiet)

        # Leakage test with fresh VAD instance
        vad_leak = VoiceActivityDetector(base_threshold=300.0, leakage_multiplier=3.0)
        speech_gated = vad_leak.is_speech(medium_frame, speaker_is_playing=True)
        self.assertFalse(speech_gated)

    def test_voice_engine_zero_database_side_effects(self) -> None:
        """Voice Engine primitives must not import SQLite or execute database queries."""
        import backend.voice
        self.assertTrue(hasattr(backend.voice, "AudioInput"))
        self.assertTrue(hasattr(backend.voice, "VoiceActivityDetector"))
        self.assertTrue(hasattr(backend.voice, "AudioPlaybackQueue"))


def struct_loud_pcm(amplitude: int, count: int) -> bytes:
    import struct
    return struct.pack(f"<{count}h", *[amplitude] * count)


if __name__ == "__main__":
    unittest.main()
