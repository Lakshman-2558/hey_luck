"""Latency Tracker & Voice Performance Profiler for Hey Luck.

Instruments every step of the real-time voice pipeline:
speech_end → STT → intent → planner → first AI token → tool start/end → verification → first TTS audio → response complete
"""

from __future__ import annotations

import time
from typing import NamedTuple

from backend.core.logging import get_logger

logger = get_logger(__name__)


class LatencyReport(NamedTuple):
    """Structured end-to-end timing metrics report for one voice turn."""

    listen_latency_sec: float       # Time to open mic / pre-warmed listen activation
    stt_latency_sec: float          # Time from speech_end to STT transcript completion
    gemini_first_token_sec: float   # Time to first AI token / text clause (TTFT)
    tts_first_audio_sec: float      # Time to first TTS audio byte (TTFA)
    total_first_audio_sec: float    # Total time from speech_end to first audible sound (TTFS)
    bargein_latency_sec: float      # Time to halt playback queue upon interruption
    tool_latency_sec: float = 0.0   # Time spent running computer/system/browser tools
    llm_latency_sec: float = 0.0    # Total LLM planning/generation duration
    total_turn_sec: float = 0.0     # Total turn duration from speech_end to completion

    # Extended 9-stage latency metrics
    intent_latency_sec: float = 0.0        # Time for fast-path / intent resolution
    planner_latency_sec: float = 0.0       # Time spent in Agent planner / replanner
    verification_latency_sec: float = 0.0  # Time spent in Action-Observe-Verify verification

    # Absolute or turn-relative stage timestamps (seconds from turn start)
    t_speech_end: float = 0.0
    t_stt_end: float = 0.0
    t_intent_end: float = 0.0
    t_planner_end: float = 0.0
    t_first_ai_token: float = 0.0
    t_tool_start: float = 0.0
    t_tool_end: float = 0.0
    t_verification_end: float = 0.0
    t_first_tts_audio: float = 0.0
    t_response_complete: float = 0.0

    @property
    def speech_end_ms(self) -> float:
        return self.t_speech_end * 1000.0

    @property
    def stt_ms(self) -> float:
        return self.stt_latency_sec * 1000.0

    @property
    def intent_ms(self) -> float:
        return self.intent_latency_sec * 1000.0

    @property
    def planner_ms(self) -> float:
        return self.planner_latency_sec * 1000.0

    @property
    def first_token_ms(self) -> float:
        return self.gemini_first_token_sec * 1000.0

    @property
    def tool_ms(self) -> float:
        return self.tool_latency_sec * 1000.0

    @property
    def verification_ms(self) -> float:
        return self.verification_latency_sec * 1000.0

    @property
    def first_audio_ms(self) -> float:
        return self.tts_first_audio_sec * 1000.0

    @property
    def response_complete_ms(self) -> float:
        return self.t_response_complete * 1000.0 if self.t_response_complete > 0 else self.total_turn_sec * 1000.0

    @property
    def total_ms(self) -> float:
        if self.total_turn_sec > 0:
            return self.total_turn_sec * 1000.0
        if self.t_response_complete > 0:
            return self.t_response_complete * 1000.0
        return 0.0

    def format_dashboard(self) -> str:
        """Format clean ascii latency dashboard table."""
        lines = [
            "==========================================================",
            "                 HEY LUCK LATENCY DASHBOARD               ",
            "==========================================================",
            f" [MIC] Time to Listen:            {self.listen_latency_sec:.3f}s",
            f" [STT] Time to STT:               {self.stt_latency_sec:.3f}s",
        ]
        if self.intent_latency_sec > 0:
            lines.append(f" [INT] Intent / Fast Path:        {self.intent_latency_sec:.3f}s")
        if self.planner_latency_sec > 0:
            lines.append(f" [PLN] Agent Planner:             {self.planner_latency_sec:.3f}s")

        lines.extend([
            f" [LLM] First AI Token (TTFT):     {self.gemini_first_token_sec:.3f}s",
            f" [TTS] TTS First Audio (TTFA):    {self.tts_first_audio_sec:.3f}s",
        ])

        if self.tool_latency_sec > 0:
            lines.append(f" [TOOL] Tool Execution:           {self.tool_latency_sec:.3f}s")
        if self.verification_latency_sec > 0:
            lines.append(f" [VRF] Verification:              {self.verification_latency_sec:.3f}s")
        if self.llm_latency_sec > 0:
            lines.append(f" [LLM] Total LLM Duration:        {self.llm_latency_sec:.3f}s")

        lines.extend([
            "----------------------------------------------------------",
            f" [TOTAL] FIRST-AUDIO LATENCY:     {self.total_first_audio_sec:.3f}s",
            f" [HALT]  BARGE-IN LATENCY:        {self.bargein_latency_sec:.3f}s",
        ])
        if self.total_turn_sec > 0:
            lines.append(f" [TURN] Total Turn Duration:      {self.total_turn_sec:.3f}s")
        lines.append("==========================================================")
        return "\n".join(lines)


class LatencyTracker:
    """Instruments every step of the voice pipeline using time.perf_counter()."""

    def __init__(self) -> None:
        self._t_start: float = time.perf_counter()
        self._t_speech_end: float = 0.0
        self._t_stt_end: float = 0.0
        self._t_intent_end: float = 0.0
        self._t_planner_end: float = 0.0
        self._t_first_token: float = 0.0
        self._t_tool_start: float = 0.0
        self._t_tool_end: float = 0.0
        self._t_verification_end: float = 0.0
        self._t_first_audio: float = 0.0
        self._t_response_complete: float = 0.0

        # Duration records
        self._listen_latency: float = 0.0
        self._stt_latency: float = 0.0
        self._intent_latency: float = 0.0
        self._planner_latency: float = 0.0
        self._first_token_latency: float = 0.0
        self._first_audio_latency: float = 0.0
        self._bargein_latency: float = 0.0
        self._tool_latency: float = 0.0
        self._verification_latency: float = 0.0
        self._llm_latency: float = 0.0

    def start_turn(self) -> None:
        """Mark start of voice turn."""
        self._t_start = time.perf_counter()

    def record_speech_end(self, t: float | None = None) -> None:
        """Timestamp when user speech ended (VAD silence detected)."""
        self._t_speech_end = t or time.perf_counter()

    def record_listen(self, duration_sec: float = 0.0) -> None:
        """Record microphone listen activation delay."""
        self._listen_latency = duration_sec

    def record_stt(self, duration_sec: float, t_end: float | None = None) -> None:
        """Record STT capture and recognition duration."""
        self._stt_latency = duration_sec
        self._t_stt_end = t_end or time.perf_counter()

    def record_intent(self, duration_sec: float, t_end: float | None = None) -> None:
        """Record intent classification / fast path determination duration."""
        self._intent_latency = duration_sec
        self._t_intent_end = t_end or time.perf_counter()

    def record_planner(self, duration_sec: float, t_end: float | None = None) -> None:
        """Record Agent planner / replanner execution duration."""
        self._planner_latency = duration_sec
        self._t_planner_end = t_end or time.perf_counter()

    def record_first_token(self, ttft_sec: float, t_token: float | None = None) -> None:
        """Record AI first token/clause latency."""
        self._first_token_latency = ttft_sec
        self._t_first_token = t_token or time.perf_counter()

    def record_tool_start(self, t_start: float | None = None) -> None:
        """Record start timestamp of tool execution."""
        self._t_tool_start = t_start or time.perf_counter()

    def record_tool_end(self, duration_sec: float | None = None, t_end: float | None = None) -> None:
        """Record completion of tool execution."""
        self._t_tool_end = t_end or time.perf_counter()
        if duration_sec is not None:
            self._tool_latency = duration_sec
        elif self._t_tool_start > 0:
            self._tool_latency = self._t_tool_end - self._t_tool_start

    def record_tool(self, duration_sec: float) -> None:
        """Record tool execution duration directly."""
        self._tool_latency = duration_sec

    def record_verification(self, duration_sec: float, t_end: float | None = None) -> None:
        """Record Action-Observe-Verify post-condition verification duration."""
        self._verification_latency = duration_sec
        self._t_verification_end = t_end or time.perf_counter()

    def record_first_audio(self, ttfa_sec: float, t_audio: float | None = None) -> None:
        """Record streaming TTS first audible sound latency."""
        self._first_audio_latency = ttfa_sec
        self._t_first_audio = t_audio or time.perf_counter()

    def record_bargein(self, duration_sec: float) -> None:
        """Record barge-in interruption halt latency."""
        self._bargein_latency = duration_sec

    def record_llm(self, duration_sec: float) -> None:
        """Record total LLM response duration."""
        self._llm_latency = duration_sec

    def record_response_complete(self, t_comp: float | None = None) -> None:
        """Record full turn completion timestamp."""
        self._t_response_complete = t_comp or time.perf_counter()

    def build_report(self) -> LatencyReport:
        """Calculate and return comprehensive LatencyReport summary."""
        t_now = self._t_response_complete or time.perf_counter()
        if self._t_response_complete > 0 and self._t_response_complete < self._t_start:
            total_turn = self._t_response_complete
        else:
            total_turn = t_now - self._t_start if self._t_start else 0.0

        # Total first audio: if t_speech_end is set, from speech_end to first audio
        if self._t_speech_end > 0 and self._t_first_audio > self._t_speech_end:
            total_first_audio = self._t_first_audio - self._t_speech_end
        elif self._first_token_latency > 0 or self._first_audio_latency > 0:
            total_first_audio = self._first_token_latency + self._first_audio_latency
        else:
            total_first_audio = total_turn

        report = LatencyReport(
            listen_latency_sec=self._listen_latency,
            stt_latency_sec=self._stt_latency,
            gemini_first_token_sec=self._first_token_latency,
            tts_first_audio_sec=self._first_audio_latency,
            total_first_audio_sec=total_first_audio,
            bargein_latency_sec=self._bargein_latency,
            tool_latency_sec=self._tool_latency,
            llm_latency_sec=self._llm_latency,
            total_turn_sec=total_turn,
            intent_latency_sec=self._intent_latency,
            planner_latency_sec=self._planner_latency,
            verification_latency_sec=self._verification_latency,
            t_speech_end=self._t_speech_end,
            t_stt_end=self._t_stt_end,
            t_intent_end=self._t_intent_end,
            t_planner_end=self._t_planner_end,
            t_first_ai_token=self._t_first_token,
            t_tool_start=self._t_tool_start,
            t_tool_end=self._t_tool_end,
            t_verification_end=self._t_verification_end,
            t_first_tts_audio=self._t_first_audio,
            t_response_complete=t_now,
        )
        logger.info("\n%s", report.format_dashboard())
        return report
