"""Floating Live Conversation transcript panel matching Hey Luck approved reference style.

Kept small, subtle, and secondary so it does not overwhelm the central voice presence.
"""

from __future__ import annotations

import datetime
from typing import Any, Callable

import customtkinter as ctk


class LiveConversationPanel(ctk.CTkFrame):
    """Floating translucent card displaying live user & assistant turns with subtle mini-waveform."""

    def __init__(
        self,
        master: Any,
        *,
        on_unarchive_current: Callable[[], None] | None = None,
        on_open_history: Callable[[], None] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            master,
            fg_color="#0C0F1D",
            corner_radius=16,
            border_width=1,
            border_color="#181D33",
            width=350,
            **kwargs,
        )
        self.grid_propagate(False)
        self._on_unarchive_current = on_unarchive_current
        self._on_open_history = on_open_history
        self._build_panel()

    def _build_panel(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        # Header: title + current time
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, padx=18, pady=(14, 6), sticky="ew")
        header.grid_columnconfigure(0, weight=1)

        self._header_title_label = ctk.CTkLabel(
            header,
            text="Today",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=13),
            text_color="#E2E8F0",
            anchor="w",
        )
        self._header_title_label.grid(row=0, column=0, sticky="w")

        now_str = datetime.datetime.now().strftime("%I:%M %p")
        self._time_label = ctk.CTkLabel(
            header,
            text=now_str,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color="#64748B",
            anchor="e",
        )
        self._time_label.grid(row=0, column=1, sticky="e")

        # Subtle Archived Read-Only Notice Bar (hidden in active conversations)
        self._archived_bar = ctk.CTkFrame(
            self,
            fg_color="#1E170A",
            corner_radius=10,
            border_width=1,
            border_color="#854D0E",
        )
        self._archived_bar.grid(row=1, column=0, padx=14, pady=(0, 6), sticky="ew")
        self._archived_bar.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            self._archived_bar,
            text="📦 Archived (Read-Only)",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=11),
            text_color="#FCD34D",
            anchor="w",
        ).grid(row=0, column=0, padx=(10, 6), pady=7, sticky="w")

        bar_btns = ctk.CTkFrame(self._archived_bar, fg_color="transparent")
        bar_btns.grid(row=0, column=1, padx=(0, 8), pady=5, sticky="e")

        self._unarchive_banner_btn = ctk.CTkButton(
            bar_btns,
            text="Unarchive",
            height=24,
            width=78,
            corner_radius=6,
            fg_color="#0D3B2E",
            hover_color="#065F46",
            text_color="#34D399",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=11),
            command=lambda: self._on_unarchive_current() if self._on_unarchive_current else None,
        )
        self._unarchive_banner_btn.pack(side="left", padx=(0, 4))

        ctk.CTkButton(
            bar_btns,
            text="History",
            height=24,
            width=56,
            corner_radius=6,
            fg_color="#1E293B",
            hover_color="#334155",
            text_color="#CBD5E1",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=11),
            command=lambda: self._on_open_history() if self._on_open_history else None,
        ).pack(side="left")

        self._archived_bar.grid_remove()

        # Scrollable Conversation Thread
        self._chat_container = ctk.CTkScrollableFrame(
            self,
            fg_color="transparent",
            corner_radius=0,
            scrollbar_button_color="#161B30",
            scrollbar_button_hover_color="#212845",
        )
        self._chat_container.grid(row=2, column=0, padx=12, pady=4, sticky="nsew")
        self._chat_container.grid_columnconfigure(0, weight=1)

        # Subtle activity indicator
        self._activity_frame = ctk.CTkFrame(self, fg_color="transparent")
        self._activity_frame.grid(row=3, column=0, padx=18, pady=(2, 10), sticky="w")
        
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

    def clear_turns(self) -> None:
        """Remove rendered turns when switching/deleting a conversation."""
        for child in self._chat_container.winfo_children():
            child.destroy()

    def set_header_title(self, title: str) -> None:
        """Update panel header text (e.g. session title or Archived notice)."""
        self._header_title_label.configure(text=title or "Today")

    def set_archived_mode(self, is_archived: bool) -> None:
        """Toggle the read-only Archived banner inside the transcript panel."""
        if is_archived:
            self._archived_bar.grid()
        else:
            self._archived_bar.grid_remove()

    def _scroll_to_bottom(self) -> None:
        try:
            canvas = getattr(self._chat_container, "_parent_canvas", None)
            if canvas is not None:
                canvas.yview_moveto(1.0)
        except Exception:  # noqa: BLE001
            pass
