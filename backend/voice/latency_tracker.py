"""Latency Tracker & Voice Performance Profiler for Hey Luck (Phase 3).

Instruments every step of the real-time voice pipeline using time.perf_counter()
and generates structured latency summaries, identifying bottlenecks empirically.
"""

from __future__ import annotations

import time
from typing import NamedTuple

from backend.core.logging import get_logger

logger = get_logger(__name__)


class LatencyReport(NamedTuple):
    """Structured end-to-end timing metrics report for one voice turn."""

    listen_latency_sec: float       # Time to open mic / pre-warmed listen activation
    stt_latency_sec: float          # Time for speech capture and recognition
    gemini_first_token_sec: float   # Time to first Gemini text chunk (TTFT)
    tts_first_audio_sec: float      # Time to first ElevenLabs streaming audio byte (TTFA)
    total_first_audio_sec: float    # Total time from end of user speech to first audible sound (TTFS)
    bargein_latency_sec: float      # Time to halt playback queue upon interruption signal

    def format_dashboard(self) -> str:
        """Format clean ascii latency dashboard table."""
        return (
            "==========================================================\n"
            "                 HEY LUCK LATENCY DASHBOARD               \n"
            "==========================================================\n"
            f" [MIC] Time to Listen:            {self.listen_latency_sec:.2f}s\n"
            f" [STT] Time to STT:               {self.stt_latency_sec:.2f}s\n"
            f" [LLM] Gemini First Token (TTFT): {self.gemini_first_token_sec:.2f}s\n"
            f" [TTS] TTS First Audio (TTFA):    {self.tts_first_audio_sec:.2f}s\n"
            "----------------------------------------------------------\n"
            f" [TOTAL] FIRST-AUDIO LATENCY:     {self.total_first_audio_sec:.2f}s\n"
            f" [HALT]  BARGE-IN LATENCY:        {self.bargein_latency_sec:.2f}s\n"
            "=========================================================="
        )


class LatencyTracker:
    """Instruments voice pipeline stages using high-precision performance timers."""

    def __init__(self) -> None:
        self._t_start: float | None = None
        self._t_listen: float = 0.0
        self._t_stt: float = 0.0
        self._t_first_token: float = 0.0
        self._t_first_audio: float = 0.0
        self._t_bargein: float = 0.0

    def start_turn(self) -> None:
        """Mark start of voice turn."""
        self._t_start = time.perf_counter()

    def record_listen(self, duration_sec: float = 0.0) -> None:
        """Record microphone listen activation delay."""
        self._t_listen = duration_sec

    def record_stt(self, duration_sec: float) -> None:
        """Record STT capture and recognition duration."""
        self._t_stt = duration_sec

    def record_first_token(self, ttft_sec: float) -> None:
        """Record Gemini first token/chunk generation latency."""
        self._t_first_token = ttft_sec

    def record_first_audio(self, ttfa_sec: float) -> None:
        """Record ElevenLabs streaming TTS first audio chunk latency."""
        self._t_first_audio = ttfa_sec

    def record_bargein(self, duration_sec: float) -> None:
        """Record barge-in interruption halt latency."""
        self._t_bargein = duration_sec

    def build_report(self) -> LatencyReport:
        """Calculate and return LatencyReport summary."""
        total_first_audio = self._t_first_token + self._t_first_audio
        report = LatencyReport(
            listen_latency_sec=self._t_listen,
            stt_latency_sec=self._t_stt,
            gemini_first_token_sec=self._t_first_token,
            tts_first_audio_sec=self._t_first_audio,
            total_first_audio_sec=total_first_audio,
            bargein_latency_sec=self._t_bargein,
        )
        logger.info("\n%s", report.format_dashboard())
        return report
