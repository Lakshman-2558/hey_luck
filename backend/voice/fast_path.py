"""Deterministic Fast Path for Low-Latency Voice Commands (Phase 11).

Bypasses LLM planning entirely for deterministic, unambiguous user requests:
- Time and Date inquiries (English & Telugu)
- Media controls (play/pause/stop/next/previous/volume up/volume down/mute)
- Basic window controls (minimize/maximize/show desktop)

CRITICAL RULES:
- Routes strictly through existing ToolExecutor.
- Preserves security boundaries, permissions, and verification.
- Never executes ambiguous commands: immediately falls back to normal LLM/Agent path.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any

from backend.core.language_policy import format_policy_message
from backend.core.logging import get_logger
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_schema import ToolRequest, ToolResult

logger = get_logger(__name__)


@dataclass
class FastPathResult:
    """Outcome of attempting fast-path matching and execution."""

    matched: bool
    tool_name: str | None = None
    spoken_reply: str = ""
    tool_result: ToolResult | None = None
    is_telemetry_only: bool = False
    execution_time_ms: float = 0.0


class FastPathRouter:
    """Deterministic, unambiguous rule router for instant voice command execution."""

    # Time patterns (English, Telugu script, & Roman Telugu)
    TIME_PATTERNS = [
        r"^(what\s+is\s+the\s+time|what\s+time\s+is\s+it|tell\s+me\s+the\s+time|current\s+time|time\s+now|what's\s+the\s+time)$",
        r"^(సమయం\s*ఎంత|ఇప్పుడు\s*సమయం\s*ఎంత|టైం\s*ఎంత|టైమ్\s*ఎంత)$",
        r"^(samayam\s*entha|ippudu\s*samayam\s*entha|ippudu\s*time\s*entha|time\s*entha)$",
    ]

    # Date patterns (English, Telugu script, & Roman Telugu)
    DATE_PATTERNS = [
        r"^(what\s+is\s+today's\s+date|what\s+date\s+is\s+it|today's\s+date|what\s+is\s+the\s+date|what's\s+the\s+date|what\s+day\s+is\s+it|today\s+date)$",
        r"^(ఈరోజు\s*తేదీ\s*ఎంత|ఈరోజు\s*తేదీ|తేదీ\s*ఎంత|ఈ\s*రోజు\s*తేదీ)$",
        r"^(eroju\s*date\s*entha|eroju\s*tedi\s*entha|eroju\s*date|ee\s*roju\s*date)$",
    ]

    # Media controls
    MEDIA_COMMANDS = {
        "pause": [
            r"^(pause|pause\s+music|pause\s+video|pause\s+playback|పాజ్\s*చేయి)$",
        ],
        "resume": [
            r"^(resume|resume\s+music|resume\s+playback|continue\s+music|ప్లే\s*చేయి)$",
        ],
        "stop": [
            r"^(stop\s+music|stop\s+playback|stop\s+audio|ఆపు|ఆపండి)$",
        ],
        "next": [
            r"^(next\s+track|next\s+song|తర్వాతి\s*పాట)$",
        ],
        "previous": [
            r"^(previous\s+track|previous\s+song|మునుపటి\s*పాట)$",
        ],
        "volume_up": [
            r"^(volume\s+up|increase\s+volume|turn\s+up\s+volume|వాల్యూమ్\s*పెంచు)$",
        ],
        "volume_down": [
            r"^(volume\s+down|decrease\s+volume|turn\s+down\s+volume|వాల్యూమ్\s*తగ్గించు)$",
        ],
        "mute": [
            r"^(mute|mute\s+volume|mute\s+audio|mute\s+sound|మ్యూట్\s*చేయి)$",
        ],
    }

    # Simple window controls
    WINDOW_COMMANDS = {
        "show_desktop": [
            r"^(show\s+desktop|go\s+to\s+desktop|minimize\s+all|డెస్క్‌టాప్\s*చూపించు)$",
        ],
        "minimize": [
            r"^(minimize\s+window|minimize\s+this|విండో\s*మినిమైజ్\s*చేయి)$",
        ],
        "maximize": [
            r"^(maximize\s+window|maximize\s+this|విండో\s*మాక్సిమైజ్\s*చేయి)$",
        ],
    }

    def __init__(self, tool_executor: ToolExecutor | None = None) -> None:
        if tool_executor is None:
            from backend.tools.tool_registry import ToolRegistry
            from backend.tools.tools import register_default_tools
            reg = register_default_tools(ToolRegistry())
            tool_executor = ToolExecutor(registry=reg)
        self._executor = tool_executor

    def _exec(
        self,
        name: str,
        args: dict[str, Any],
        *,
        auth_context: Any | None = None,
    ) -> ToolResult:
        req = ToolRequest(tool_name=name, arguments=args)
        return self._executor.execute(req, auth_context=auth_context)

    def evaluate(
        self,
        utterance: str,
        language: str | None = None,
        *,
        auth_context: Any | None = None,
    ) -> FastPathResult:
        """Evaluates whether the utterance can be executed via deterministic fast path."""
        t_start = time.perf_counter()
        cleaned = (utterance or "").strip().lower()
        cleaned = re.sub(r"[?!.,;]+$", "", cleaned).strip()

        if not cleaned:
            return FastPathResult(matched=False)

        res: FastPathResult | None = None

        # 1. Time Check
        for pat in self.TIME_PATTERNS:
            if re.match(pat, cleaned):
                logger.info("[FAST-PATH] Matched time command: '%s'", cleaned)
                tool_res = self._exec("get_time", {}, auth_context=auth_context)
                time_val = str(tool_res.result) if tool_res.result else "unknown"
                reply = format_policy_message(
                    "time_reply",
                    user_message=utterance,
                    detected_language=language,
                    value=time_val,
                )
                res = FastPathResult(
                    matched=True,
                    tool_name="get_time",
                    spoken_reply=reply,
                    tool_result=tool_res,
                )
                break

        # 2. Date Check
        if not res:
            for pat in self.DATE_PATTERNS:
                if re.match(pat, cleaned):
                    logger.info("[FAST-PATH] Matched date command: '%s'", cleaned)
                    tool_res = self._exec("get_date", {}, auth_context=auth_context)
                    date_val = str(tool_res.result) if tool_res.result else "unknown"
                    reply = format_policy_message(
                        "date_reply",
                        user_message=utterance,
                        detected_language=language,
                        value=date_val,
                    )
                    res = FastPathResult(
                        matched=True,
                        tool_name="get_date",
                        spoken_reply=reply,
                        tool_result=tool_res,
                    )
                    break

        # 3. Media Controls
        if not res:
            for action, patterns in self.MEDIA_COMMANDS.items():
                for pat in patterns:
                    if re.match(pat, cleaned):
                        logger.info("[FAST-PATH] Matched media command: action='%s' utterance='%s'", action, cleaned)
                        tool_res = self._exec("play_media", {"action": action}, auth_context=auth_context)
                        res = FastPathResult(
                            matched=True,
                            tool_name="play_media",
                            spoken_reply=format_policy_message(
                                f"media_{action}",
                                user_message=utterance,
                                detected_language=language,
                            ) or "Done.",
                            tool_result=tool_res,
                        )
                        break
                if res:
                    break

        # 4. Simple Window Controls
        if not res:
            for action, patterns in self.WINDOW_COMMANDS.items():
                for pat in patterns:
                    if re.match(pat, cleaned):
                        logger.info("[FAST-PATH] Matched window control: action='%s'", action)
                        if action == "show_desktop":
                            tool_res = self._exec("press_hotkey", {"keys": ["win", "d"]}, auth_context=auth_context)
                            reply = format_policy_message(
                                "win_show_desktop", user_message=utterance, detected_language=language
                            )
                        elif action == "minimize":
                            tool_res = self._exec("press_hotkey", {"keys": ["win", "down"]}, auth_context=auth_context)
                            reply = format_policy_message(
                                "win_minimize", user_message=utterance, detected_language=language
                            )
                        else:  # maximize
                            tool_res = self._exec("press_hotkey", {"keys": ["win", "up"]}, auth_context=auth_context)
                            reply = format_policy_message(
                                "win_maximize", user_message=utterance, detected_language=language
                            )

                        res = FastPathResult(
                            matched=True,
                            tool_name="press_hotkey",
                            spoken_reply=reply,
                            tool_result=tool_res,
                        )
                        break
                if res:
                    break

        if not res:
            res = FastPathResult(matched=False)

        res.execution_time_ms = (time.perf_counter() - t_start) * 1000.0
        return res
