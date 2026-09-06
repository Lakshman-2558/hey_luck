"""Floating Live Conversation transcript panel matching Hey Luck approved reference style.

Kept small, subtle, and secondary so it does not overwhelm the central voice presence.
"""

from __future__ import annotations

import datetime
from typing import Any

import customtkinter as ctk


class LiveConversationPanel(ctk.CTkFrame):
    """Floating translucent card displaying live user & assistant turns with subtle mini-waveform."""

    def __init__(self, master: Any, **kwargs: Any) -> None:
        super().__init__(
            master,
            fg_color="#0C0F1D",
            corner_radius=16,
            border_width=1,
            border_color="#181D33",
            width=330,
            **kwargs,
        )
        self.grid_propagate(False)
        self._build_panel()

    def _build_panel(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Header: "Today" and current time
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, padx=18, pady=(14, 8), sticky="ew")
        header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            header,
            text="Today",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=13),
            text_color="#94A3B8",
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        now_str = datetime.datetime.now().strftime("%I:%M %p")
        self._time_label = ctk.CTkLabel(
            header,
            text=now_str,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color="#64748B",
            anchor="e",
        )
        self._time_label.grid(row=0, column=1, sticky="e")

        # Scrollable Conversation Thread
        self._chat_container = ctk.CTkScrollableFrame(
            self,
            fg_color="transparent",
            corner_radius=0,
            scrollbar_button_color="#161B30",
            scrollbar_button_hover_color="#212845",
        )
        self._chat_container.grid(row=1, column=0, padx=12, pady=4, sticky="nsew")
        self._chat_container.grid_columnconfigure(0, weight=1)

        # Subtle activity indicator
        self._activity_frame = ctk.CTkFrame(self, fg_color="transparent")
        self._activity_frame.grid(row=2, column=0, padx=18, pady=(2, 10), sticky="w")
        
        ctk.CTkLabel(
            self._activity_frame,
            text="〰〰〰",
            font=ctk.CTkFont(size=14),
            text_color="#34D399",
        ).pack(side="left")

        ctk.CTkLabel(
            self._activity_frame,
            text=" Listening...",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color="#64748B",
        ).pack(side="left", padx=4)

        self._activity_frame.grid_remove()

    def add_turn(self, speaker: str, text: str, *, is_user: bool) -> None:
        """Add a conversation turn to the floating transcript panel."""
        turn_frame = ctk.CTkFrame(
            self._chat_container,
            fg_color="#11162B" if is_user else "#13182E",
            corner_radius=12,
            border_width=1,
            border_color="#1B223F" if is_user else "#1F284A",
        )
        turn_frame.pack(fill="x", pady=5, padx=2)

        # Header row: speaker name + timestamp
        head_row = ctk.CTkFrame(turn_frame, fg_color="transparent")
        head_row.pack(fill="x", padx=12, pady=(10, 2))

        speaker_color = "#93C5FD" if is_user else "#34D399"
        ctk.CTkLabel(
            head_row,
            text=speaker,
            font=ctk.CTkFont(family="Segoe UI Semibold", size=12),
            text_color=speaker_color,
            anchor="w",
        ).pack(side="left")

        now_str = datetime.datetime.now().strftime("%I:%M %p")
        ctk.CTkLabel(
            head_row,
            text=now_str,
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color="#64748B",
            anchor="e",
        ).pack(side="right")

        # Message text
        text_label = ctk.CTkLabel(
            turn_frame,
            text=text,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color="#E2E8F0" if is_user else "#CBD5E1",
            anchor="w",
            justify="left",
            wraplength=270,
        )
        text_label.pack(anchor="w", padx=12, pady=(2, 8))

        # For assistant turns, add a subtle aesthetic mini-waveform line beneath
        if not is_user:
            wave_bar = ctk.CTkLabel(
                turn_frame,
                text="▰▰▰▱▰▱▰▰▱▰▰▰▱▰▰",
                font=ctk.CTkFont(size=9),
                text_color="#059669",
                anchor="w",
            )
            wave_bar.pack(anchor="w", padx=12, pady=(0, 8))

        self._chat_container.update_idletasks()
        self._scroll_to_bottom()

    def set_thinking(self, active: bool) -> None:
        """Show or hide the subtle activity indicator."""
        if active:
            self._activity_frame.grid()
        else:
            self._activity_frame.grid_remove()

    def _scroll_to_bottom(self) -> None:
        try:
            canvas = getattr(self._chat_container, "_parent_canvas", None)
            if canvas is not None:
                canvas.yview_moveto(1.0)
        except Exception:  # noqa: BLE001
            pass
