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
    tool_latency_sec: float = 0.0   # Time spent running computer/system/browser tools
    llm_latency_sec: float = 0.0    # Total LLM planning/generation duration
    total_turn_sec: float = 0.0     # Total turn duration from STT start to speech completion

    def format_dashboard(self) -> str:
        """Format clean ascii latency dashboard table."""
        lines = [
            "==========================================================",
            "                 HEY LUCK LATENCY DASHBOARD               ",
            "==========================================================",
            f" [MIC] Time to Listen:            {self.listen_latency_sec:.2f}s",
            f" [STT] Time to STT:               {self.stt_latency_sec:.2f}s",
            f" [LLM] Gemini First Token (TTFT): {self.gemini_first_token_sec:.2f}s",
            f" [TTS] TTS First Audio (TTFA):    {self.tts_first_audio_sec:.2f}s",
        ]
        if self.tool_latency_sec > 0:
            lines.append(f" [TOOL] Tool Execution:           {self.tool_latency_sec:.2f}s")
        if self.llm_latency_sec > 0:
            lines.append(f" [LLM] Total LLM Duration:        {self.llm_latency_sec:.2f}s")
        lines.extend([
            "----------------------------------------------------------",
            f" [TOTAL] FIRST-AUDIO LATENCY:     {self.total_first_audio_sec:.2f}s",
            f" [HALT]  BARGE-IN LATENCY:        {self.bargein_latency_sec:.2f}s",
        ])
        if self.total_turn_sec > 0:
            lines.append(f" [TURN] Total Turn Duration:      {self.total_turn_sec:.2f}s")
        lines.append("==========================================================")
        return "\n".join(lines)


class LatencyTracker:
    """Instruments voice pipeline stages using high-precision performance timers."""

    def __init__(self) -> None:
        self._t_start: float | None = None
        self._t_listen: float = 0.0
        self._t_stt: float = 0.0
        self._t_first_token: float = 0.0
        self._t_first_audio: float = 0.0
        self._t_bargein: float = 0.0
        self._t_tool: float = 0.0
        self._t_llm: float = 0.0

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

    def record_tool(self, duration_sec: float) -> None:
        """Record tool execution duration."""
        self._t_tool = duration_sec

    def record_llm(self, duration_sec: float) -> None:
        """Record LLM response duration."""
        self._t_llm = duration_sec

    def build_report(self) -> LatencyReport:
        """Calculate and return LatencyReport summary."""
        total_first_audio = self._t_first_token + self._t_first_audio
        total_turn = (time.perf_counter() - self._t_start) if self._t_start else 0.0
        report = LatencyReport(
            listen_latency_sec=self._t_listen,
            stt_latency_sec=self._t_stt,
            gemini_first_token_sec=self._t_first_token,
            tts_first_audio_sec=self._t_first_audio,
            total_first_audio_sec=total_first_audio,
            bargein_latency_sec=self._t_bargein,
            tool_latency_sec=self._t_tool,
            llm_latency_sec=self._t_llm,
            total_turn_sec=total_turn,
        )
        logger.info("\n%s", report.format_dashboard())
        return report
