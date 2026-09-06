"""Premium Minimal AI Orb and Organic Voice-Wave Canvas for Hey Luck.

Features:
- Dark obsidian atmospheric background with subtle radial glow.
- Centered glowing Hey Luck glass orb with multi-layer luminous aura/corona.
- Expressive two-eye identity with natural, stochastic, non-rigid blinking.
- Single clean, organic voice-wave field flowing through the orb, driven by REAL audio amplitude.
- Instant responsive state transitions: IDLE -> LISTENING -> PROCESSING -> SPEAKING -> INTERRUPTED.
"""

from __future__ import annotations

import math
import random
import time
import tkinter as tk
from typing import Any

from backend.voice.voice_state import VoiceState


class AIOrbWidget(tk.Canvas):
    """Custom Canvas rendering the minimalist glowing AI orb, natural blinking eyes, and organic voice-wave field."""

    def __init__(self, master: Any, width: int = 700, height: int = 460, **kwargs: Any) -> None:
        super().__init__(
            master,
            width=width,
            height=height,
            bg="#070814",
            highlightthickness=0,
            bd=0,
            **kwargs,
        )
        self.bind("<Configure>", self._on_resize)
        self._state = VoiceState.LISTENING
        self._anim_phase = 0.0
        self._target_amplitude = 1.0
        self._current_amplitude = 1.0
        self._audio_level = 0.0  # Real-time audio RMS energy (0.0 to 1.0)
        self._smoothed_audio_level = 0.0
        self._anim_job: str | None = None

        # Stochastic natural eye blinking state
        self._last_blink_time = time.time() + random.uniform(1.0, 3.0)
        self._next_blink_delay = random.uniform(3.5, 6.5)
        self._is_blinking = False
        self._blink_start_time = 0.0
        self._blink_duration = 0.14  # 140ms natural eye blink
        self._eye_squash = 1.0  # 1.0 = fully open, 0.0 = fully closed
        self._is_double_blink = False

        self._start_animation()

    def set_voice_state(self, state: VoiceState, amplitude: float | None = None) -> None:
        """Update voice state to modulate waveform amplitude, orb aura, and expression."""
        self._state = state
        if amplitude is not None:
            self._target_amplitude = max(0.15, min(4.0, amplitude))
            return

        if state in (VoiceState.SPEAKING, VoiceState.ACTING):
            self._target_amplitude = 2.4
        elif state == VoiceState.PROCESSING:
            self._target_amplitude = 1.3
        elif state == VoiceState.LISTENING:
            self._target_amplitude = 1.0
        elif state == VoiceState.INTERRUPTED:
            self._target_amplitude = 0.4
            self._current_amplitude = 0.4  # Immediate damping collapse on barge-in
            self._smoothed_audio_level = 0.0
        else:
            self._target_amplitude = 0.5

    def set_audio_level(self, level: float) -> None:
        """Feed real-time audio energy level (0.0 to 1.0) from microphone/VAD or TTS playback."""
        self._audio_level = max(0.0, min(1.0, level))

    def _start_animation(self) -> None:
        # Smooth interpolation of real audio energy and target state amplitude
        self._smoothed_audio_level += (self._audio_level - self._smoothed_audio_level) * 0.25
        self._current_amplitude += (self._target_amplitude - self._current_amplitude) * 0.12

        # Advance animation phase
        is_speaking = self._state in (VoiceState.SPEAKING, VoiceState.ACTING)
        is_listening = self._state == VoiceState.LISTENING
        is_processing = self._state == VoiceState.PROCESSING

        if is_speaking:
            speed = 0.08 + self._smoothed_audio_level * 0.10
        elif is_listening:
            speed = 0.05 + self._smoothed_audio_level * 0.08
        elif is_processing:
            speed = 0.09
        else:
            speed = 0.04

        self._anim_phase += speed

        # Update natural stochastic eye blinking
        self._update_blinking()

        # Render frame
        self._draw()

        self._anim_job = self.after(30, self._start_animation)

    def _update_blinking(self) -> None:
        """Stochastic eye blink physics mimicking natural human/organic presence."""
        now = time.time()
        if not self._is_blinking:
            if now - self._last_blink_time >= self._next_blink_delay:
                self._is_blinking = True
                self._blink_start_time = now
                self._is_double_blink = random.random() < 0.18  # 18% chance of double blink
        else:
            elapsed = now - self._blink_start_time
            if elapsed < self._blink_duration:
                # Half cosine curve for smooth squash & return
                progress = elapsed / self._blink_duration
                self._eye_squash = max(0.05, abs(math.cos(progress * math.pi)))
            else:
                self._is_blinking = False
                self._eye_squash = 1.0
                self._last_blink_time = now
                if self._is_double_blink:
                    self._next_blink_delay = random.uniform(0.18, 0.35)
                    self._is_double_blink = False
                else:
                    self._next_blink_delay = random.uniform(3.5, 7.0)

    def _on_resize(self, event: Any) -> None:
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w = self.winfo_width() or 700
        h = self.winfo_height() or 460
        cx = w / 2.0
        cy = h / 2.0 - 16.0

        # Dynamic orb radius with subtle organic breathing
        is_speaking = self._state in (VoiceState.SPEAKING, VoiceState.ACTING)
        is_listening = self._state == VoiceState.LISTENING
        is_processing = self._state == VoiceState.PROCESSING

        base_r = min(w, h) * 0.17
        breath = math.sin(self._anim_phase * 0.8) * 2.0
        audio_boost = self._smoothed_audio_level * (14.0 if is_speaking else 8.0)
        orb_r = base_r + breath + audio_boost

        # 1. Subtle Background Radial Glow
        self._draw_ambient_glow(cx, cy, orb_r)

        # 2. Single Clean Organic Voice-Wave Field (Passing horizontally through/behind the orb)
        self._draw_organic_voice_wave_field(w, h, cx, cy, orb_r)

        # 3. Outer Luminous Aura Rings (Dual-tone Emerald-Cyan / Azure-Violet)
        self._draw_luminous_aura_rings(cx, cy, orb_r)

        # 4. Central Glowing Glass Orb Body
        self._draw_orb_body(cx, cy, orb_r)

        # 5. Expressive Natural Pill Eyes
        self._draw_eyes(cx, cy, orb_r)

        # 6. Status and Minimal Voice State Labeling
        self._draw_status_typography(cx, cy, orb_r, h)

    def _draw_ambient_glow(self, cx: float, cy: float, orb_r: float) -> None:
        """Render soft, deep atmospheric glow behind the central orb."""
        glow_r = orb_r * 2.2
        is_speaking = self._state in (VoiceState.SPEAKING, VoiceState.ACTING)
        fill_color = "#0C1322" if is_speaking else "#09121B"
        outline_color = "#152438" if is_speaking else "#0F1F2C"

        self.create_oval(
            cx - glow_r,
            cy - glow_r,
            cx + glow_r,
            cy + glow_r,
            fill=fill_color,
            outline=outline_color,
            width=1,
        )

    def _draw_luminous_aura_rings(self, cx: float, cy: float, orb_r: float) -> None:
        """Render ethereal dual-gradient corona halo rings around the sphere."""
        is_speaking = self._state in (VoiceState.SPEAKING, VoiceState.ACTING)
        pulse = math.sin(self._anim_phase * 1.5) * 3.0 + self._smoothed_audio_level * 6.0

        # Layered luminous outer glow arcs
        rings = [
            (orb_r + 14 + pulse, "#065F46", "#0369A1", 1),
            (orb_r + 9 + pulse * 0.7, "#059669", "#0284C7", 1),
            (orb_r + 4 + pulse * 0.4, "#10B981" if not is_speaking else "#8B5CF6", "#38BDF8", 2),
        ]

        for r, left_color, right_color, width in rings:
            # Left arc (Emerald / Cyan)
            self.create_arc(
                cx - r, cy - r, cx + r, cy + r,
                start=90, extent=180,
                outline=left_color, width=width, style="arc",
            )
            # Right arc (Azure / Cyan / Violet)
            self.create_arc(
                cx - r, cy - r, cx + r, cy + r,
                start=270, extent=180,
                outline=right_color, width=width, style="arc",
            )

    def _draw_organic_voice_wave_field(
        self,
        w: float,
        h: float,
        cx: float,
        cy: float,
        orb_r: float,
    ) -> None:
        """Render ONE clean, flowing, organic voice-wave field responding directly to REAL audio amplitude."""
        is_speaking = self._state in (VoiceState.SPEAKING, VoiceState.ACTING)
        is_listening = self._state == VoiceState.LISTENING
        is_processing = self._state == VoiceState.PROCESSING

        # Real audio amplitude driver (settles naturally to small resting wave during speech pauses)
        if is_speaking:
            amp_driver = (0.25 + self._smoothed_audio_level * 1.75) * self._current_amplitude
        elif is_listening:
            amp_driver = (0.15 + self._smoothed_audio_level * 1.4) * self._current_amplitude
        elif is_processing:
            amp_driver = 0.55 * self._current_amplitude
        else:
            amp_driver = 0.20 * self._current_amplitude

        num_points = 70
        half_w = w / 2.0

        # Multi-layer harmonious organic ribbon (3 layered luminous spline strands)
        layers = [
            {"freq1": 0.016, "freq2": 0.038, "amp": 28.0 * amp_driver, "phase_mult": 1.0, "l_col": "#10B981", "r_col": "#38BDF8", "w": 2},
            {"freq1": 0.024, "freq2": 0.052, "amp": 18.0 * amp_driver, "phase_mult": -1.2, "l_col": "#059669", "r_col": "#0284C7", "w": 1},
            {"freq1": 0.012, "freq2": 0.028, "amp": 22.0 * amp_driver, "phase_mult": 0.8, "l_col": "#34D399", "r_col": "#60A5FA", "w": 1},
        ]

        for layer in layers:
            points_left: list[float] = []
            points_right: list[float] = []

            for i in range(num_points):
                t = i / (num_points - 1)  # 0.0 (edge) to 1.0 (center)
                x_left = cx - (1.0 - t) * (half_w - 20)
                x_right = cx + t * (half_w - 20)

                # Window envelope so ends taper gracefully to flat line at margins
                dist_l = abs(cx - x_left)
                dist_r = abs(x_right - cx)
                env_l = math.sin(t * math.pi) * (1.0 if dist_l > orb_r * 0.9 else 0.4)
                env_r = math.sin(t * math.pi) * (1.0 if dist_r > orb_r * 0.9 else 0.4)

                ph = self._anim_phase * layer["phase_mult"]
                
                # Multi-harmonic organic wave equation
                y_offset_l = (
                    math.sin(x_left * layer["freq1"] + ph) * 0.65
                    + math.cos(x_left * layer["freq2"] - ph * 1.3) * 0.35
                ) * layer["amp"] * env_l

                y_offset_r = (
                    math.sin(x_right * layer["freq1"] - ph) * 0.65
                    + math.cos(x_right * layer["freq2"] + ph * 1.3) * 0.35
                ) * layer["amp"] * env_r

                points_left.extend([x_left, cy + y_offset_l])
                points_right.extend([x_right, cy + y_offset_r])

            if len(points_left) >= 4:
                self.create_line(points_left, fill=layer["l_col"], width=layer["w"], smooth=True)
            if len(points_right) >= 4:
                self.create_line(points_right, fill=layer["r_col"], width=layer["w"], smooth=True)

    def _draw_orb_body(self, cx: float, cy: float, orb_r: float) -> None:
        """Render obsidian sphere body with dual-tint specular glass reflex."""
        is_speaking = self._state in (VoiceState.SPEAKING, VoiceState.ACTING)

        # Core dark glass body
        self.create_oval(
            cx - orb_r,
            cy - orb_r,
            cx + orb_r,
            cy + orb_r,
            fill="#090D1A",
            outline="#10B981" if not is_speaking else "#8B5CF6",
            width=2,
        )

        # Inner Top-Left Crescent Highlight (Glass Specular Reflex)
        self.create_arc(
            cx - orb_r + 5,
            cy - orb_r + 5,
            cx + orb_r - 5,
            cy + orb_r - 5,
            start=45,
            extent=100,
            outline="#6EE7B7" if not is_speaking else "#C4B5FD",
            width=2,
            style="arc",
        )

        # Inner Bottom-Right Accent Edge
        self.create_arc(
            cx - orb_r + 4,
            cy - orb_r + 4,
            cx + orb_r - 4,
            cy + orb_r - 4,
            start=225,
            extent=90,
            outline="#38BDF8",
            width=2,
            style="arc",
        )

    def _draw_eyes(self, cx: float, cy: float, orb_r: float) -> None:
        """Render minimal, expressive glowing pill eyes with natural stochastic blinking."""
        is_speaking = self._state in (VoiceState.SPEAKING, VoiceState.ACTING)
        is_listening = self._state == VoiceState.LISTENING
        is_processing = self._state == VoiceState.PROCESSING

        eye_w = 9.0
        base_h = 22.0

        if is_listening:
            base_h = 24.0
        elif is_processing:
            base_h = 14.0
        elif is_speaking:
            speech_pulse = math.sin(self._anim_phase * 3.0) * (2.0 + self._smoothed_audio_level * 3.0)
            base_h = 22.0 + speech_pulse

        # Apply natural blink squash
        eye_h = max(2.0, base_h * self._eye_squash)
        spacing = 15.0

        # Micro gaze drift
        gaze_y = math.sin(self._anim_phase * 0.4) * 1.5

        lx1 = cx - spacing - eye_w / 2.0
        ly1 = cy - eye_h / 2.0 + gaze_y
        lx2 = cx - spacing + eye_w / 2.0
        ly2 = cy + eye_h / 2.0 + gaze_y

        rx1 = cx + spacing - eye_w / 2.0
        ry1 = cy - eye_h / 2.0 + gaze_y
        rx2 = cx + spacing + eye_w / 2.0
        ry2 = cy + eye_h / 2.0 + gaze_y

        fill_color = "#E0F2FE" if self._eye_squash > 0.3 else "#38BDF8"
        outline_color = "#38BDF8" if is_listening else ("#A855F7" if is_speaking else "#10B981")

        # Draw left and right pill eyes
        self.create_rectangle(lx1, ly1, lx2, ly2, fill=fill_color, outline=outline_color, width=2)
        self.create_rectangle(rx1, ry1, rx2, ry2, fill=fill_color, outline=outline_color, width=2)

    def _draw_status_typography(self, cx: float, cy: float, orb_r: float, h: float) -> None:
        """Render crisp centered status typography and minimalist microphone indicator."""
        state = self._state
        if state in (VoiceState.SPEAKING, VoiceState.ACTING):
            sub_text = "Speaking..."
            sub_color = "#C084FC"
        elif state == VoiceState.PERFORMING_TASK:
            sub_text = "Performing Task..."
            sub_color = "#F59E0B"
        elif state == VoiceState.PROCESSING:
            sub_text = "Thinking..."
            sub_color = "#38BDF8"
        elif state == VoiceState.INTERRUPTED:
            sub_text = "Listening..."
            sub_color = "#10B981"
        elif state == VoiceState.LISTENING:
            sub_text = "Listening..."
            sub_color = "#34D399"
        else:
            sub_text = "Idle"
            sub_color = "#94A3B8"

        # Center typography under the orb
        text_y = cy + orb_r + 26.0
        self.create_text(
            cx, text_y,
            text="Hey Luck",
            font=("Segoe UI Semibold", 18),
            fill="#FFFFFF",
        )
        self.create_text(
            cx, text_y + 24.0,
            text=sub_text,
            font=("Segoe UI", 13),
            fill=sub_color,
        )

        # Footer secondary prompt and microphone glyph
        footer_y = h - 28.0
        self.create_text(
            cx, footer_y - 18.0,
            text="Speak naturally, I'm always here.",
            font=("Segoe UI", 11),
            fill="#64748B",
        )
        # Minimalist glowing mic glyph
        mic_color = "#10B981" if self._state == VoiceState.LISTENING else ("#A855F7" if self._state == VoiceState.SPEAKING else "#64748B")
        self.create_text(
            cx, footer_y + 2.0,
            text="🎙",
            font=("Segoe UI", 12),
            fill=mic_color,
        )
