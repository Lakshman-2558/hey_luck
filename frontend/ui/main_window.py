"""Main CustomTkinter window — Redesigned Hey Luck Premium Real-Time AI Voice Experience.

Features:
- Dark obsidian glass background with subtle ambient glow.
- Centered glowing Hey Luck AI Orb with natural blinking eyes and organic voice-wave field.
- Floating translucent live transcript panel kept secondary and subtle.
- Minimal left navigation rail and clean secondary status pills.
- Full-duplex continuous voice engine with instantaneous barge-in interruption.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

import customtkinter as ctk

from backend.core.config import get_settings
from backend.core.logging import get_logger
from backend.voice.latency_tracker import LatencyTracker
from backend.voice.voice_engine import RealTimeVoiceEngine
from backend.voice.voice_state import VoiceState
from frontend.services.api_client import APIClient, APIClientError
from frontend.services.stt_service import STTService, STTServiceError
from frontend.services.tts_service import TTSService, TTSServiceError
from frontend.ui.ai_orb import AIOrbWidget
from frontend.ui.live_conversation import LiveConversationPanel
from frontend.ui.sidebar import SidebarRail

logger = get_logger(__name__)

WELCOME_MESSAGE = "Hello{name_part}! {assistant} is online and listening. How can I help you today?"

STATE_TITLES: dict[VoiceState, tuple[str, str]] = {
    VoiceState.STARTING: ("Initializing...", "Setting up voice models and hardware..."),
    VoiceState.LISTENING: ("Listening...", "Speak naturally, I'm always here."),
    VoiceState.PROCESSING: ("Thinking...", "Let me work on that."),
    VoiceState.ACTING: ("Working...", "Executing tools and agent steps."),
    VoiceState.PERFORMING_TASK: ("Performing Task...", "Executing requested action..."),
    VoiceState.SPEAKING: ("Speaking...", "Responding (speak anytime to interrupt)."),
    VoiceState.INTERRUPTED: ("Listening...", "Go ahead, I'm listening."),
    VoiceState.STOPPING: ("Stopping...", "Shutting down engine..."),
    VoiceState.ERROR: ("Recovering...", "Something went wrong, retrying..."),
}


class MainWindow(ctk.CTk):
    """Redesigned dark glass face of Hey Luck matching the approved reference design."""

    def __init__(
        self,
        *,
        api_client: APIClient | None = None,
        stt_service: STTService | None = None,
        tts_service: TTSService | None = None,
        voice_engine: RealTimeVoiceEngine | None = None,
    ) -> None:
        super().__init__()
        self.title("Hey Luck")
        self.geometry("1280x720")
        self.minsize(1024, 600)
        self.configure(fg_color="#070814")

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("dark-blue")

        self._api = api_client or APIClient()
        self._stt = stt_service or STTService(auto_initialize=False)
        self._tts = tts_service or TTSService()
        self._history: list[dict[str, str]] = []
        settings = get_settings()
        self._assistant_name = settings.assistant_name
        self._loop_active = True
        self._mic_paused = False
        self._worker_thread: threading.Thread | None = None

        # Authoritative RealTimeVoiceEngine bound to TTSService for barge-in control
        self._voice_engine = voice_engine or RealTimeVoiceEngine(
            on_state_change=self._handle_voice_state_change,
            on_audio_level=self._handle_audio_level,
            tts_service=self._tts,
        )

        self._build_layout()
        self._start_continuous_voice_assistant()

    def _build_layout(self) -> None:
        self.grid_columnconfigure(0, weight=0)  # Slim Left Sidebar Rail
        self.grid_columnconfigure(1, weight=1)  # Center Main Voice Area
        self.grid_columnconfigure(2, weight=0)  # Right Live Conversation Panel
        self.grid_rowconfigure(0, weight=1)

        # 1. Left Slim Navigation Rail
        self._sidebar = SidebarRail(self, on_nav_select=self._on_nav_select)
        self._sidebar.grid(row=0, column=0, sticky="nsew")

        # 2. Center Stage (Organic Wave Canvas & Minimal Atmosphere)
        center_area = ctk.CTkFrame(self, fg_color="#070814", corner_radius=0)
        center_area.grid(row=0, column=1, sticky="nsew", padx=(10, 16), pady=16)
        center_area.grid_columnconfigure(0, weight=1)
        center_area.grid_rowconfigure(1, weight=1)

        # Subtle Header Bar (Concept 1 Style)
        header_frame = ctk.CTkFrame(center_area, fg_color="transparent")
        header_frame.grid(row=0, column=0, sticky="ew", padx=12, pady=(4, 0))
        header_frame.grid_columnconfigure(0, weight=1)

        sub_desc = ctk.CTkLabel(
            header_frame,
            text="A calm, premium experience. Waves breathe with the voice. Feels like a real presence.",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color="#64748B",
            anchor="w",
        )
        sub_desc.grid(row=0, column=0, sticky="w")

        top_status = ctk.CTkFrame(header_frame, fg_color="transparent")
        top_status.grid(row=0, column=1, sticky="e")

        ctk.CTkLabel(
            top_status,
            text="● Online",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=12),
            text_color="#10B981",
        ).pack(side="left", padx=8)

        # Central AI Orb & Organic Wavefield Canvas
        self._orb_widget = AIOrbWidget(center_area)
        self._orb_widget.grid(row=1, column=0, sticky="nsew", pady=4)

        # Bottom Secondary Status & Minimal Microphone Toggle
        bottom_area = ctk.CTkFrame(center_area, fg_color="transparent")
        bottom_area.grid(row=2, column=0, sticky="ew", pady=(0, 4))
        bottom_area.grid_columnconfigure(0, weight=1)
        bottom_area.grid_columnconfigure(1, weight=0)
        bottom_area.grid_columnconfigure(2, weight=1)

        # Left subtle status
        left_status = ctk.CTkFrame(bottom_area, fg_color="transparent")
        left_status.grid(row=0, column=0, sticky="w", padx=12)

        ctk.CTkLabel(
            left_status,
            text="● Online",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=11),
            text_color="#10B981",
        ).pack(side="left", padx=(0, 10))

        ctk.CTkLabel(
            left_status,
            text="⚡ Full Duplex",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color="#64748B",
        ).pack(side="left")

        # Center minimal glowing mic button
        center_mic = ctk.CTkFrame(bottom_area, fg_color="transparent")
        center_mic.grid(row=0, column=1)

        self._mic_btn = ctk.CTkButton(
            center_mic,
            text="🎙",
            width=48,
            height=48,
            corner_radius=24,
            fg_color="#0D2E24",
            hover_color="#134435",
            text_color="#34D399",
            font=ctk.CTkFont(size=18),
            command=self._toggle_mic,
        )
        self._mic_btn.pack()

        self._mic_label = ctk.CTkLabel(
            center_mic,
            text="Tap to pause",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color="#64748B",
        )
        self._mic_label.pack(pady=(2, 0))

        # Right subtle barge-in indicator
        right_status = ctk.CTkFrame(bottom_area, fg_color="transparent")
        right_status.grid(row=0, column=2, sticky="e", padx=12)

        ctk.CTkLabel(
            right_status,
            text="Barge-in Enabled 〰",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color="#64748B",
        ).pack(side="right")

        # 3. Right Floating Live Conversation Panel (Secondary & Subtle)
        self._conversation_panel = LiveConversationPanel(self)
        self._conversation_panel.grid(row=0, column=2, sticky="nsew", padx=(0, 16), pady=16)

    def _handle_voice_state_change(self, state: VoiceState, message: str) -> None:
        """Callback updating central orb and subtle activity indicators."""
        self._ui(lambda: self._orb_widget.set_voice_state(state))
        self._ui(lambda: self._conversation_panel.set_thinking(state in (VoiceState.PROCESSING, VoiceState.ACTING, VoiceState.PERFORMING_TASK)))

    def _handle_audio_level(self, level: float) -> None:
        """Callback marshaling live audio level updates onto the UI thread."""
        self._ui(lambda: self._orb_widget.set_audio_level(level))

    def _start_continuous_voice_assistant(self) -> None:
        """Launch continuous full-duplex hands-free voice loop thread."""
        self._voice_engine.start_full_duplex()
        self._worker_thread = threading.Thread(
            target=self._continuous_voice_worker,
            daemon=True,
        )
        self._worker_thread.start()

    def _get_user_name_part(self) -> str:
        try:
            from backend.memory.long_term import ProfileRepository
            stored = ProfileRepository().get().display_name
            if stored:
                return f", {stored}"
        except Exception:  # noqa: BLE001
            pass
        return ""

    def _continuous_voice_worker(self) -> None:
        """Autonomous Hands-Free Voice Loop: Startup Greeting ➔ Auto-Listening ➔ Turn Loop."""
        # 1. Startup Spoken Greeting
        name_part = self._get_user_name_part()
        welcome = WELCOME_MESSAGE.format(
            name_part=name_part,
            assistant=self._assistant_name,
        )
        self._ui(lambda: self._conversation_panel.add_turn(self._assistant_name, welcome, is_user=False))

        try:
            self._voice_engine.speak(welcome, bg=False)
            self._history.append({"role": "assistant", "content": welcome})
        except Exception as exc:
            logger.warning("Startup spoken greeting warning: %s", exc)

        self._voice_engine.set_state(VoiceState.LISTENING, "Speak naturally, I'm always here.")
        self._voice_engine.set_listening_mode(True)

        # 2. Continuous Autonomous Loop
        while self._loop_active:
            if self._mic_paused:
                time.sleep(0.2)
                continue

            try:
                turn_tracker = LatencyTracker()
                turn_tracker.start_turn()

                # Consume barge-in flag if triggered during previous playback
                is_barge = False
                if hasattr(self._voice_engine, "consume_barge_in_flag"):
                    is_barge = self._voice_engine.consume_barge_in_flag()

                # Capture speech with full-duplex continuous AudioInput stream
                t_stt_start = time.perf_counter()
                user_text = self._stt.listen_once(
                    audio_input=getattr(self._voice_engine, "_audio_input", None),
                    vad=getattr(self._voice_engine, "_vad", None),
                    is_barge_in=is_barge,
                )
                if not user_text or not user_text.strip():
                    continue

                detected_lang = getattr(self._stt, "last_detected_language", None)

                turn_tracker.record_stt(time.perf_counter() - t_stt_start)

                # If assistant was speaking, trigger barge-in interruption immediately
                if self._voice_engine.state == VoiceState.SPEAKING:
                    t_barge_start = time.perf_counter()
                    self._voice_engine.interrupt_playback()
                    turn_tracker.record_bargein(time.perf_counter() - t_barge_start)

                self._ui(lambda text=user_text: self._conversation_panel.add_turn("You", text, is_user=True))
                self._voice_engine.set_state(VoiceState.PROCESSING, "Thinking & Orchestrating…")

                # Delegate turn processing to ChatOrchestrator / RealTimeVoiceEngine
                history_snapshot = list(self._history)
                t_llm_start = time.perf_counter()
                reply, tools_used = self._api.chat_detailed(
                    user_text,
                    history=history_snapshot,
                    language=detected_lang,
                )
                turn_tracker.record_llm(time.perf_counter() - t_llm_start)

                if tools_used:
                    self._voice_engine.set_state(VoiceState.PERFORMING_TASK, f"Executed: {', '.join(tools_used)}")

                self._history.append({"role": "user", "content": user_text})
                self._history.append({"role": "assistant", "content": reply})

                self._ui(lambda text=reply: self._conversation_panel.add_turn(self._assistant_name, text, is_user=False))

                # Speak output audio via authoritative voice engine (enables full-duplex barge-in)
                t_tts_start = time.perf_counter()
                self._voice_engine.speak(reply, bg=False, language=detected_lang)
                turn_tracker.record_first_audio(time.perf_counter() - t_tts_start)

                turn_tracker.build_report()

            except STTServiceError:
                time.sleep(0.2)
            except APIClientError as exc:
                logger.warning("API client warning: %s", exc)
                self._voice_engine.set_state(VoiceState.ERROR, f"API Error: {exc}")
                time.sleep(1.0)
            except Exception as exc:  # noqa: BLE001
                logger.exception("Continuous voice loop error: %s", exc)
                self._voice_engine.set_state(VoiceState.ERROR, str(exc))
                time.sleep(0.5)
            finally:
                if self._loop_active and not self._mic_paused:
                    self._voice_engine.set_state(VoiceState.LISTENING, "Speak naturally, I'm always here.")
                    thread_alive = getattr(getattr(self._voice_engine, "_audio_input", None), "_worker_thread", None) is not None and self._voice_engine._audio_input._worker_thread.is_alive()
                    is_listening = getattr(getattr(self._voice_engine, "_audio_input", None), "is_listening", False)
                    logger.info("[MIC] alive=%s listening=%s", thread_alive, is_listening)

    def _toggle_mic(self) -> None:
        self._mic_paused = not self._mic_paused
        if self._mic_paused:
            self._mic_btn.configure(fg_color="#4C1D1D", text_color="#EF4444")
            self._mic_label.configure(text="Mic paused")
            self._voice_engine.set_state(VoiceState.IDLE, "Microphone paused")
        else:
            self._mic_btn.configure(fg_color="#0D2E24", text_color="#34D399")
            self._mic_label.configure(text="Tap to pause")
            self._voice_engine.set_state(VoiceState.LISTENING, "Speak naturally, I'm always here.")

    def _on_nav_select(self, tab_name: str) -> None:
        logger.info("Navigation selected tab: %s", tab_name)

    def _on_quit(self) -> None:
        self._loop_active = False
        self._voice_engine.stop_full_duplex()
        self._tts.stop()
        self.destroy()

    def _ui(self, callback: Callable[[], None]) -> None:
        """Marshal UI updates onto the Tk main thread."""
        self.after(0, callback)
