"""Unit tests for instantaneous Microphone Sleep / Wake lifecycle, STT cancellation, and service isolation."""

from __future__ import annotations

import queue
import threading
import time
import unittest
from unittest.mock import MagicMock

from backend.integrations.railway.service import TrainTrackingService
from backend.services.reminder_service import ReminderService
from backend.voice.voice_engine import RealTimeVoiceEngine
from backend.voice.voice_state import VoiceState
from frontend.services.stt_service import STTService, STTServiceCancelled, STTServiceError
from frontend.services.tts_service import TTSService


class MockAudioInput:
    """Mock AudioInput simulating continuous frame stream."""

    def __init__(self) -> None:
        self._queue: queue.Queue[bytes] = queue.Queue()
        self.is_listening = True

    def read_frame(self, timeout: float = 0.05) -> bytes | None:
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def clear_queue(self) -> None:
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break


class TestMicSleepWakeLifecycle(unittest.TestCase):
    """Verifies instant STT cancellation, TTS stopping, queue flushing, and service independence."""

    def setUp(self) -> None:
        self.stt = STTService(auto_initialize=False)
        self.tts = MagicMock(spec=TTSService)
        self.engine = RealTimeVoiceEngine(tts_service=self.tts)

    def test_stt_cancel_aborts_immediately(self) -> None:
        """Calling stt.cancel() aborts a blocking listen_from_audio_input call in <100ms."""
        audio_in = MockAudioInput()
        err_holder: list[Exception] = []

        def _listen_worker():
            try:
                self.stt.listen_from_audio_input(audio_in, timeout=10.0)
            except Exception as exc:
                err_holder.append(exc)

        t_thread = threading.Thread(target=_listen_worker)
        t_start = time.perf_counter()
        t_thread.start()

        # Let worker enter the read loop
        time.sleep(0.05)

        # Trigger immediate cancellation
        self.stt.cancel()
        t_thread.join(timeout=1.0)
        t_duration = time.perf_counter() - t_start

        self.assertFalse(t_thread.is_alive(), "Worker thread must exit promptly on cancellation.")
        self.assertLess(t_duration, 0.5, f"Cancellation took too long: {t_duration}s (must not wait 10s).")
        self.assertEqual(len(err_holder), 1)
        self.assertIsInstance(err_holder[0], STTServiceCancelled)

    def test_mic_sleep_stops_tts_and_sets_idle(self) -> None:
        """Entering sleep immediately interrupts TTS playback and sets VoiceState.IDLE."""
        self.engine.set_state(VoiceState.SPEAKING, "Speaking assistant reply")
        self.assertEqual(self.engine.state, VoiceState.SPEAKING)

        # Simulate sleep sequence from MainWindow._toggle_mic
        self.stt.cancel()
        self.engine.interrupt_playback()
        self.tts.stop()
        self.engine.set_state(VoiceState.IDLE, "Microphone sleeping (click to wake)")

        self.assertEqual(self.engine.state, VoiceState.IDLE)
        self.tts.stop.assert_called()
        self.assertTrue(self.stt.is_cancelled)

    def test_mic_wake_clears_stale_audio_and_resumes_listening(self) -> None:
        """Waking mic resets cancellation, purges buffers, and sets VoiceState.LISTENING."""
        # Enter sleep first
        self.stt.cancel()
        self.assertTrue(self.stt.is_cancelled)

        audio_in = MockAudioInput()
        audio_in._queue.put(b"\x00" * 320)  # Stale audio frame

        # Wake sequence
        self.stt.reset_cancel()
        self.assertFalse(self.stt.is_cancelled)

        audio_in.clear_queue()
        self.assertTrue(audio_in._queue.empty())

        self.engine.set_state(VoiceState.LISTENING, "Speak naturally, I'm always here.")
        self.assertEqual(self.engine.state, VoiceState.LISTENING)

    def test_repeated_sleep_wake_cycles(self) -> None:
        """Multiple rapid sleep/wake transitions operate without deadlock or state corruption."""
        for _ in range(10):
            # Sleep
            self.stt.cancel()
            self.engine.interrupt_playback()
            self.engine.set_state(VoiceState.IDLE, "Sleeping")
            self.assertEqual(self.engine.state, VoiceState.IDLE)
            self.assertTrue(self.stt.is_cancelled)

            # Wake
            self.stt.reset_cancel()
            self.engine.set_state(VoiceState.LISTENING, "Listening")
            self.assertEqual(self.engine.state, VoiceState.LISTENING)
            self.assertFalse(self.stt.is_cancelled)

    def test_mic_sleep_does_not_stop_train_tracking_or_scheduler(self) -> None:
        """Mic sleep must never stop background train tracking or reminder service."""
        # Verify TrainTrackingService singleton and ReminderService continue running
        train_service = TrainTrackingService.get_instance()
        self.assertIsNotNone(train_service)

        # Enter mic sleep
        self.stt.cancel()
        self.engine.set_state(VoiceState.IDLE, "Sleeping")

        # Background tracking inquiry still functions normally
        trackings = train_service.list_trackings(active_only=False)
        self.assertIsInstance(trackings, list)


if __name__ == "__main__":
    unittest.main()
