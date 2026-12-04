"""Main CustomTkinter window — Redesigned Hey Luck Premium Real-Time AI Voice & Vision Experience.

Features:
- Dark obsidian glass background with subtle ambient glow.
- Centered glowing Hey Luck AI Orb with natural blinking eyes and organic voice-wave field.
- Embedded in-memory Camera Live Preview with Capture & Analyze action (Rule 12/Rule 16).
- Instantaneous Microphone Sleep / Wake toggling with immediate STT cancellation and audio flush.
- Strict BLACKOUT privacy mode enforcement and automatic camera hardware release.
- Floating translucent live transcript panel kept secondary and subtle.
- Minimal left navigation rail and clean secondary status pills.
- Full-duplex continuous voice engine with instantaneous barge-in interruption.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

import customtkinter as ctk

from backend.camera.models import CameraState
from backend.camera.service import CameraService
from backend.core.config import get_settings
from backend.core.logging import get_logger
from backend.platform.desktop.camera import DesktopCameraPlatform
from backend.security import get_security_manager
from backend.vision.service import VisionService
from backend.voice.latency_tracker import LatencyTracker
from backend.voice.voice_engine import RealTimeVoiceEngine
from backend.voice.voice_state import VoiceState
from frontend.services.api_client import APIClient, APIClientError
from frontend.services.stt_service import STTService, STTServiceCancelled, STTServiceError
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
        camera_service: CameraService | None = None,
        camera_platform: DesktopCameraPlatform | None = None,
        vision_service: VisionService | None = None,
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
        self._stop_event = threading.Event()
        self._mic_resume_event = threading.Event()
        self._mic_resume_event.set()
        self._worker_thread: threading.Thread | None = None

        # Camera & Vision Services (reusing singleton service shared with ToolExecutor)
        from backend.tools.tools.camera_tools import get_camera_service, set_camera_service
        self._camera_service = camera_service or get_camera_service()
        set_camera_service(self._camera_service)
        self._camera_platform = camera_platform or DesktopCameraPlatform(self._camera_service)
        self._vision_service = vision_service or VisionService(camera_service=self._camera_service)
        self._camera_state: CameraState = CameraState.OFF
        self._preview_active = False
        self._preview_thread: threading.Thread | None = None
        self._preview_stop_event = threading.Event()

        # Authoritative RealTimeVoiceEngine bound to TTSService for barge-in control
        self._voice_engine = voice_engine or RealTimeVoiceEngine(
            on_state_change=self._handle_voice_state_change,
            on_audio_level=self._handle_audio_level,
            tts_service=self._tts,
        )

        # Build user interface
        self._build_layout()

        # Subscribe to SecurityManager privacy mode changes
        try:
            sec = get_security_manager()
            sec.subscribe_privacy_mode_change(self._on_privacy_mode_changed)
            if sec.is_blackout:
                self._update_camera_state_ui(CameraState.BLACKOUT, "BLACKOUT (Blocked)")
        except Exception as exc:
            logger.debug("Security manager privacy subscription notice: %s", exc)

        # Start continuous voice loop
        self._start_continuous_voice_assistant()

    def _build_layout(self) -> None:
        self.grid_columnconfigure(0, weight=0)  # Slim Left Sidebar Rail
        self.grid_columnconfigure(1, weight=1)  # Center Main Voice & Vision Area
        self.grid_columnconfigure(2, weight=0)  # Right Live Conversation Panel
        self.grid_rowconfigure(0, weight=1)

        # 1. Left Slim Navigation Rail
        self._sidebar = SidebarRail(self, on_nav_select=self._on_nav_select)
        self._sidebar.grid(row=0, column=0, sticky="nsew")

        # 2. Center Stage (Organic Wave Canvas, Preview Card & Minimal Atmosphere)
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

        # Stage Area holding AI Orb and collapsible Camera Live Preview Card side-by-side
        stage_area = ctk.CTkFrame(center_area, fg_color="transparent")
        stage_area.grid(row=1, column=0, sticky="nsew", pady=4)
        stage_area.grid_columnconfigure(0, weight=1)
        stage_area.grid_columnconfigure(1, weight=0)
        stage_area.grid_rowconfigure(0, weight=1)

        # Central AI Orb & Organic Wavefield Canvas
        self._orb_widget = AIOrbWidget(stage_area)
        self._orb_widget.grid(row=0, column=0, sticky="nsew")

        # Camera Live Preview Card (compact, embedded side-by-side, shown when ACTIVE)
        self._camera_container = ctk.CTkFrame(
            stage_area,
            fg_color="#0B0F19",
            corner_radius=16,
            border_width=1,
            border_color="#1E293B",
            width=344,
        )
        self._camera_container.grid_columnconfigure(0, weight=1)
        self._camera_container.grid_propagate(True)

        cam_header = ctk.CTkFrame(self._camera_container, fg_color="transparent")
        cam_header.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 6))
        cam_header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            cam_header,
            text="📷 Camera Live Stream",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=13),
            text_color="#F8FAFC",
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        self._cam_badge = ctk.CTkLabel(
            cam_header,
            text="● ACTIVE",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=10),
            text_color="#10B981",
        )
        self._cam_badge.grid(row=0, column=1, sticky="e")

        # Preview viewport
        self._preview_label = ctk.CTkLabel(
            self._camera_container,
            text="Initializing preview...",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color="#64748B",
            fg_color="#070914",
            corner_radius=10,
            width=320,
            height=240,
        )
        self._preview_label.grid(row=1, column=0, padx=12, pady=6)

        # In-memory notice
        ctk.CTkLabel(
            self._camera_container,
            text="Temporary in-memory stream • Never saved to disk",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color="#475569",
        ).grid(row=2, column=0, pady=(0, 6))

        # Action Buttons frame: Capture & Analyze, Stop
        cam_btn_frame = ctk.CTkFrame(self._camera_container, fg_color="transparent")
        cam_btn_frame.grid(row=3, column=0, sticky="ew", padx=12, pady=(0, 12))
        cam_btn_frame.grid_columnconfigure(0, weight=1)
        cam_btn_frame.grid_columnconfigure(1, weight=0)

        self._capture_btn = ctk.CTkButton(
            cam_btn_frame,
            text="📸 Capture & Analyze",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=12),
            fg_color="#064E3B",
            hover_color="#065F46",
            text_color="#34D399",
            height=34,
            command=self._capture_and_analyze,
        )
        self._capture_btn.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self._stop_cam_btn = ctk.CTkButton(
            cam_btn_frame,
            text="⏹ Stop",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=12),
            fg_color="#450A0A",
            hover_color="#5F1010",
            text_color="#F87171",
            width=70,
            height=34,
            command=self._stop_camera,
        )
        self._stop_cam_btn.grid(row=0, column=1, sticky="e")

        # Initially hidden until camera is ACTIVE
        self._camera_container.grid_remove()

        # Bottom Secondary Status & Control Buttons (Mic & Camera)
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

        # Center Controls (Microphone & Camera Buttons)
        center_controls = ctk.CTkFrame(bottom_area, fg_color="transparent")
        center_controls.grid(row=0, column=1)

        # Microphone Box
        mic_box = ctk.CTkFrame(center_controls, fg_color="transparent")
        mic_box.pack(side="left", padx=16)

        self._mic_btn = ctk.CTkButton(
            mic_box,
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
            mic_box,
            text="Tap to sleep",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color="#64748B",
        )
        self._mic_label.pack(pady=(2, 0))

        # Camera Box
        cam_box = ctk.CTkFrame(center_controls, fg_color="transparent")
        cam_box.pack(side="left", padx=16)

        self._camera_btn = ctk.CTkButton(
            cam_box,
            text="📷",
            width=48,
            height=48,
            corner_radius=24,
            fg_color="#1E293B",
            hover_color="#334155",
            text_color="#94A3B8",
            font=ctk.CTkFont(size=18),
            command=self._toggle_camera,
        )
        self._camera_btn.pack()

        self._camera_label = ctk.CTkLabel(
            cam_box,
            text="Camera OFF",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color="#64748B",
        )
        self._camera_label.pack(pady=(2, 0))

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

    # -------------------------------------------------------------------------
    # Camera Control & Lifecycle Methods
    # -------------------------------------------------------------------------

    def _toggle_camera(self) -> None:
        """Handles Camera button click: validates BLACKOUT -> requests permission -> starts/stops."""
        try:
            from backend.security import get_security_manager
            if get_security_manager().is_blackout:
                logger.info("Camera activation blocked in BLACKOUT mode.")
                self._update_camera_state_ui(CameraState.BLACKOUT, "BLACKOUT (Blocked)")
                return
        except Exception:
            pass

        if self._camera_service.is_active:
            self._stop_camera()
        else:
            self._start_camera_with_permission()

    def _start_camera_with_permission(self) -> None:
        """Starts camera hardware after verifying user permission (Rule 12)."""
        try:
            from backend.security import get_security_manager
            if get_security_manager().is_blackout:
                self._update_camera_state_ui(CameraState.BLACKOUT, "BLACKOUT (Blocked)")
                return
        except Exception:
            pass

        if not self._camera_service.has_permission():
            self._show_camera_permission_dialog()
            return

        self._execute_start_camera()

    def _show_camera_permission_dialog(self) -> None:
        """Explicit user confirmation dialog for camera activation."""
        dialog = ctk.CTkToplevel(self)
        dialog.title("Camera Permission Required")
        dialog.geometry("420x220")
        dialog.configure(fg_color="#0F172A")
        dialog.transient(self)
        dialog.grab_set()

        try:
            dialog.update_idletasks()
            x = self.winfo_x() + (self.winfo_width() - 420) // 2
            y = self.winfo_y() + (self.winfo_height() - 220) // 2
            dialog.geometry(f"+{x}+{y}")
        except Exception:
            pass

        ctk.CTkLabel(
            dialog,
            text="📷 Allow Camera Access?",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=16),
            text_color="#F8FAFC",
        ).pack(pady=(20, 8))

        ctk.CTkLabel(
            dialog,
            text="Hey Luck requires explicit permission to activate the camera.\n"
                 "Frames are processed strictly in memory and are never\n"
                 "stored to disk or recorded automatically.",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color="#94A3B8",
            justify="center",
        ).pack(pady=8, padx=20)

        btn_frame = ctk.CTkFrame(dialog, fg_color="transparent")
        btn_frame.pack(pady=(16, 12))

        def on_allow():
            dialog.destroy()
            self._camera_service.request_permission("user")
            self._execute_start_camera()

        def on_deny():
            dialog.destroy()
            self._update_camera_state_ui(CameraState.OFF, "Permission denied")
            logger.info("Camera permission denied by user.")

        ctk.CTkButton(
            btn_frame,
            text="Allow Camera",
            fg_color="#0D2E24",
            hover_color="#134435",
            text_color="#34D399",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=12),
            width=120,
            height=34,
            command=on_allow,
        ).pack(side="left", padx=10)

        ctk.CTkButton(
            btn_frame,
            text="Deny",
            fg_color="#1E293B",
            hover_color="#334155",
            text_color="#94A3B8",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=12),
            width=100,
            height=34,
            command=on_deny,
        ).pack(side="left", padx=10)

    def _execute_start_camera(self) -> None:
        """Executes hardware camera start via CameraService / Platform adapter asynchronously."""
        self._update_camera_state_ui(CameraState.STARTING, "Starting camera...")
        self._camera_btn.configure(state="disabled")

        def _start_worker():
            try:
                started = self._camera_platform.start()
                if not started or not self._camera_service.is_active:
                    err = "Could not activate webcam. Verify device is connected."
                    if self._camera_service.state == CameraState.ERROR:
                        err = "Camera initialization failed or verification frame could not be read."
                    self._ui(lambda: self._on_camera_start_failed(err))
                    return

                self._ui(self._on_camera_start_succeeded)
            except Exception as exc:
                logger.warning("Error starting camera: %s", exc)
                self._ui(lambda err=str(exc): self._on_camera_start_failed(err))

        threading.Thread(target=_start_worker, daemon=True, name="CameraStartThread").start()

    def _on_camera_start_succeeded(self) -> None:
        """Called on UI thread when camera has started and verified a real frame."""
        self._camera_btn.configure(state="normal")
        self._update_camera_state_ui(CameraState.ACTIVE, "Camera ACTIVE")
        self._show_camera_preview()

    def _on_camera_start_failed(self, error_msg: str) -> None:
        """Called on UI thread when camera failed to start or verify a frame."""
        self._camera_btn.configure(state="normal")
        self._hide_camera_preview()
        self._update_camera_state_ui(CameraState.ERROR, f"Error: {error_msg}")

    def _stop_camera(self) -> None:
        """Immediately stops the camera, halts preview thread, and releases hardware."""
        self._update_camera_state_ui(CameraState.STOPPING, "Stopping...")
        self._camera_btn.configure(state="disabled")
        self._hide_camera_preview()

        def _stop_worker():
            try:
                self._camera_platform.stop()
            except Exception as exc:
                logger.warning("Error stopping camera: %s", exc)
            finally:
                self._ui(self._on_camera_stop_finished)

        threading.Thread(target=_stop_worker, daemon=True, name="CameraStopThread").start()

    def _on_camera_stop_finished(self) -> None:
        """Called on UI thread when camera has completely stopped."""
        self._camera_btn.configure(state="normal")
        self._update_camera_state_ui(CameraState.OFF, "Camera OFF")

    def _show_camera_preview(self) -> None:
        """Shows preview container card and launches background preview poll worker."""
        self._preview_active = True
        self._camera_container.grid(row=0, column=1, padx=(6, 12), pady=12, sticky="n")

        # Stop any previous preview thread if still active
        if self._preview_thread is not None and self._preview_thread.is_alive():
            self._preview_stop_event.set()
            self._preview_thread.join(timeout=0.2)

        self._preview_stop_event.clear()
        self._preview_thread = threading.Thread(
            target=self._preview_poll_worker,
            daemon=True,
            name="CameraPreviewWorker",
        )
        self._preview_thread.start()

    def _hide_camera_preview(self) -> None:
        """Hides preview card and signals background preview thread to halt."""
        self._preview_active = False
        self._preview_stop_event.set()
        if hasattr(self, "_camera_container") and self._camera_container is not None:
            self._camera_container.grid_remove()
        if hasattr(self, "_preview_label") and self._preview_label is not None:
            self._preview_label.configure(image=None, text="Camera Preview\n320x240")
            self._preview_label.image = None

    def _preview_poll_worker(self) -> None:
        """Background preview loop running strictly outside UI thread."""
        while self._preview_active and not self._preview_stop_event.is_set():
            if not self._camera_service.is_active:
                break
            try:
                frame_pil = self._camera_platform.capture_frame()
                if frame_pil is not None and self._preview_active:
                    thumb = frame_pil.copy()
                    thumb.thumbnail((320, 240))
                    # Safely schedule UI update back onto UI thread
                    self._ui(lambda t=thumb: self._update_preview_image(t))
            except Exception as exc:
                logger.debug("Preview polling exception: %s", exc)

            # Wait ~70ms (14 FPS) before next frame poll, interruptible by stop event
            self._preview_stop_event.wait(timeout=0.07)

    def _update_preview_image(self, thumb: Any) -> None:
        """Updates preview label widget strictly on the UI thread."""
        if not self._preview_active or not self._camera_service.is_active:
            return
        try:
            ctk_img = ctk.CTkImage(light_image=thumb, dark_image=thumb, size=thumb.size)
            self._preview_label.configure(image=ctk_img, text="")
            self._preview_label.image = ctk_img
        except Exception as exc:
            logger.debug("Error configuring preview label image: %s", exc)

    def _capture_and_analyze(self) -> None:
        """Captures a temporary frame, runs vision analysis, posts result, and discards frame."""
        try:
            from backend.security import get_security_manager
            if get_security_manager().is_blackout:
                self._update_camera_state_ui(CameraState.BLACKOUT, "BLACKOUT (Blocked)")
                return
        except Exception:
            pass

        if not self._camera_service.is_active:
            return

        self._capture_btn.configure(state="disabled", text="Analyzing...")

        def _worker():
            try:
                obs = self._vision_service.observe_camera(
                    prompt="Describe the visible objects, text, colors, and scene. If something is unclear, explicitly say what cannot be determined."
                )

                analysis_text = "I captured a frame, but could not discern visual details."
                if obs and getattr(obs, "analysis", None):
                    analysis_text = getattr(obs.analysis, "description", str(obs.analysis))
                elif obs and getattr(obs, "error", None):
                    analysis_text = f"Vision error: {obs.error}"

                # Problem 3: Show actual VisionService/AI response directly as Hey Luck's turn without fake user turn
                self._ui(lambda: self._conversation_panel.add_turn(self._assistant_name, analysis_text, is_user=False))

                self._history.append({"role": "assistant", "content": analysis_text})

                if self._voice_engine and not self._mic_paused:
                    try:
                        self._voice_engine.speak(analysis_text, bg=True)
                    except Exception as spk_exc:
                        logger.debug("Spoken vision analysis warning: %s", spk_exc)

            except Exception as exc:
                logger.warning("Camera capture and analyze error: %s", exc)
                self._ui(lambda: self._conversation_panel.add_turn(self._assistant_name, f"Vision analysis failed: {exc}", is_user=False))
            finally:
                self._ui(lambda: self._capture_btn.configure(state="normal", text="📸 Capture & Analyze"))

        threading.Thread(target=_worker, daemon=True).start()

    def _update_camera_state_ui(self, state: CameraState, message: str = "") -> None:
        """Updates Camera button styling and state pill."""
        self._camera_state = state
        label_text = message or f"Camera {state.value}"

        if state == CameraState.ACTIVE:
            self._camera_btn.configure(fg_color="#0D2E24", hover_color="#134435", text_color="#34D399")
            self._camera_label.configure(text=label_text, text_color="#34D399")
            self._cam_badge.configure(text="● ACTIVE", text_color="#10B981")
        elif state == CameraState.STARTING:
            self._camera_btn.configure(fg_color="#1E3A8A", hover_color="#1E40AF", text_color="#60A5FA")
            self._camera_label.configure(text=label_text, text_color="#60A5FA")
            self._cam_badge.configure(text="● STARTING", text_color="#60A5FA")
        elif state == CameraState.STOPPING:
            self._camera_btn.configure(fg_color="#334155", hover_color="#475569", text_color="#94A3B8")
            self._camera_label.configure(text=label_text, text_color="#94A3B8")
            self._cam_badge.configure(text="● STOPPING", text_color="#94A3B8")
        elif state == CameraState.ERROR:
            self._camera_btn.configure(fg_color="#450A0A", hover_color="#5F1010", text_color="#F87171")
            self._camera_label.configure(text=label_text, text_color="#F87171")
            self._cam_badge.configure(text="● ERROR", text_color="#EF4444")
        elif state == CameraState.BLACKOUT:
            self._camera_btn.configure(fg_color="#1E1E1E", hover_color="#1E1E1E", text_color="#64748B")
            self._camera_label.configure(text="BLACKOUT (Blocked)", text_color="#EF4444")
            self._cam_badge.configure(text="● BLACKOUT", text_color="#EF4444")
        else:  # OFF / STOPPED
            self._camera_btn.configure(fg_color="#1E293B", hover_color="#334155", text_color="#94A3B8")
            self._camera_label.configure(text=label_text, text_color="#64748B")
            self._cam_badge.configure(text="● OFF", text_color="#64748B")

    def _on_privacy_mode_changed(self, mode: Any) -> None:
        """Handle global privacy mode change from SecurityManager."""
        mode_str = getattr(mode, "value", str(mode)).upper()
        if mode_str == "BLACKOUT":
            self._ui(self._handle_blackout_mode)
        elif self._camera_state == CameraState.BLACKOUT:
            self._ui(lambda: self._update_camera_state_ui(CameraState.OFF, "Camera OFF"))

    def _handle_blackout_mode(self) -> None:
        """Immediately shut down camera hardware, hide preview, and block controls."""
        logger.warning("[UI] BLACKOUT privacy mode activated. Shutting down camera immediately.")
        self._hide_camera_preview()
        try:
            self._camera_service.stop()
        except Exception as exc:
            logger.debug("Error stopping camera on blackout: %s", exc)
        self._update_camera_state_ui(CameraState.BLACKOUT, "BLACKOUT (Blocked)")

    # -------------------------------------------------------------------------
    # Voice & Microphone Controls (Instantaneous Sleep/Wake)
    # -------------------------------------------------------------------------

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
                self._mic_resume_event.wait(timeout=0.2)
                continue

            try:
                turn_tracker = LatencyTracker()
                turn_tracker.start_turn()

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

                # Delegate turn processing to ChatOrchestrator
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

                # Speak output audio via authoritative voice engine
                t_tts_start = time.perf_counter()
                self._voice_engine.speak(reply, bg=False, language=detected_lang)
                turn_tracker.record_first_audio(time.perf_counter() - t_tts_start)

                turn_tracker.build_report()

            except STTServiceCancelled:
                # Immediate exit when microphone is paused/sleeping
                logger.debug("[VOICE_WORKER] STTServiceCancelled handled; sleeping cleanly.")
                self._mic_resume_event.wait(timeout=0.2)
                continue
            except STTServiceError:
                self._stop_event.wait(timeout=0.2)
            except APIClientError as exc:
                logger.warning("API client warning: %s", exc)
                self._voice_engine.set_state(VoiceState.ERROR, f"API Error: {exc}")
                self._stop_event.wait(timeout=1.0)
            except Exception as exc:  # noqa: BLE001
                logger.exception("Continuous voice loop error: %s", exc)
                self._voice_engine.set_state(VoiceState.ERROR, str(exc))
                self._stop_event.wait(timeout=0.5)
            finally:
                if self._loop_active and not self._mic_paused:
                    self._voice_engine.set_state(VoiceState.LISTENING, "Speak naturally, I'm always here.")

    def _toggle_mic(self) -> None:
        """Overhauled instantaneous Microphone Sleep / Wake lifecycle."""
        self._mic_paused = not self._mic_paused
        if self._mic_paused:
            # SLEEP: cancel STT, stop TTS/playback, purge audio queue, transition to IDLE
            self._stt.cancel()
            self._mic_resume_event.clear()

            try:
                self._voice_engine.interrupt_playback()
                self._tts.stop()
            except Exception as exc:
                logger.debug("Error stopping playback on mic pause: %s", exc)

            audio_input = getattr(self._voice_engine, "_audio_input", None)
            if audio_input and hasattr(audio_input, "clear_queue"):
                audio_input.clear_queue()

            self._voice_engine.set_state(VoiceState.IDLE, "Microphone sleeping (click to wake)")
            self._mic_btn.configure(fg_color="#4C1D1D", hover_color="#5F1010", text_color="#EF4444")
            self._mic_label.configure(text="😴 Sleeping (tap to wake)", text_color="#EF4444")
            logger.info("[MIC] SLEEP: STT cancelled, playback halted, audio queues purged.")
        else:
            # WAKE: reset cancellation, purge stale audio, restore LISTENING state
            self._stt.reset_cancel()
            audio_input = getattr(self._voice_engine, "_audio_input", None)
            if audio_input and hasattr(audio_input, "clear_queue"):
                audio_input.clear_queue()

            self._mic_resume_event.set()
            self._mic_btn.configure(fg_color="#0D2E24", hover_color="#134435", text_color="#34D399")
            self._mic_label.configure(text="🎙 Listening (tap to sleep)", text_color="#64748B")
            self._voice_engine.set_state(VoiceState.LISTENING, "Speak naturally, I'm always here.")
            logger.info("[MIC] WAKE: cancellation reset, queues purged, listening restored.")

    def _on_nav_select(self, tab_name: str) -> None:
        logger.info("Navigation selected tab: %s", tab_name)

    def _on_quit(self) -> None:
        self._loop_active = False
        self._stop_event.set()
        self._mic_resume_event.set()
        self._hide_camera_preview()
        try:
            self._camera_service.stop()
        except Exception:
            pass
        self._voice_engine.stop_full_duplex()
        self._tts.stop()
        self.destroy()

    def _ui(self, callback: Callable[[], None]) -> None:
        """Marshal UI updates onto the Tk main thread."""
        self.after(0, callback)
