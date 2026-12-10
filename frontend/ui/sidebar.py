"""Compact minimalist left navigation rail for Hey Luck matching approved reference concept."""

from __future__ import annotations

from typing import Any, Callable

import customtkinter as ctk


class SidebarRail(ctk.CTkFrame):
    """Slim, minimal vertical navigation rail with glowing HL avatar and icon tabs."""

    NAV_ITEMS = [
        ("Voice", "〰", "Voice"),
        ("Chat", "💬", "Live Conversation"),
        ("Memory", "🧊", "Structured Memory"),
        ("History", "🕒", "Session History"),
        ("Devices", "📱", "Registered Devices"),
    ]

    def __init__(self, master: Any, on_nav_select: Callable[[str], None] | None = None, **kwargs: Any) -> None:
        super().__init__(
            master,
            fg_color="#070914",
            corner_radius=0,
            border_width=0,
            width=76,
            **kwargs,
        )
        self.grid_propagate(False)
        self._on_nav_select = on_nav_select
        self._active_tab = "Voice"
        self._buttons: dict[str, ctk.CTkButton] = {}

        self._build_sidebar()

    def _build_sidebar(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(len(self.NAV_ITEMS) + 2, weight=1)

        # 1. Glowing "HL" Brand Avatar at Top
        logo_frame = ctk.CTkFrame(self, fg_color="transparent")
        logo_frame.grid(row=0, column=0, pady=(20, 24))

        brand_avatar = ctk.CTkLabel(
            logo_frame,
            text="HL",
            width=44,
            height=44,
            corner_radius=22,
            fg_color="#062F24",
            text_color="#10B981",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=15),
        )
        brand_avatar.pack()

        # 2. Main Navigation Icons
        for idx, (tab_id, icon, tooltip) in enumerate(self.NAV_ITEMS, start=1):
            is_active = (tab_id == self._active_tab)
            btn = ctk.CTkButton(
                self,
                text=icon,
                font=ctk.CTkFont(size=18),
                fg_color="#0D3B2E" if is_active else "transparent",
                hover_color="#0A281F",
                text_color="#34D399" if is_active else "#64748B",
                width=46,
                height=46,
                corner_radius=14,
                command=lambda t=tab_id: self._select_tab(t),
            )
            btn.grid(row=idx, column=0, pady=6)
            self._buttons[tab_id] = btn

        # 3. Settings at Bottom
        settings_btn = ctk.CTkButton(
            self,
            text="⚙",
            font=ctk.CTkFont(size=18),
            fg_color="transparent",
            hover_color="#131B2E",
            text_color="#64748B",
            width=46,
            height=46,
            corner_radius=14,
            command=lambda: self._select_tab("Settings"),
        )
        settings_btn.grid(row=len(self.NAV_ITEMS) + 3, column=0, pady=(0, 20))
        self._buttons["Settings"] = settings_btn

    def set_active_tab(self, tab_name: str) -> None:
        """Update visual active highlight in sidebar without triggering navigation callback."""
        self._active_tab = tab_name
        for label, btn in self._buttons.items():
            if label == tab_name:
                btn.configure(fg_color="#0D3B2E", text_color="#34D399")
            else:
                btn.configure(fg_color="transparent", text_color="#64748B")

    def _select_tab(self, tab_name: str) -> None:
        self.set_active_tab(tab_name)
        if self._on_nav_select:
            self._on_nav_select(tab_name)
