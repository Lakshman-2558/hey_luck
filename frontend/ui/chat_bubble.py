"""Chat bubble widgets for a messaging-style assistant UI."""

from __future__ import annotations

import customtkinter as ctk

# Soft daylight palette — chat-app feel without purple/glow clichés.
COLORS = {
    "window_bg": "#EEF2F6",
    "header_bg": "#FFFFFF",
    "chat_bg": "#E8EDF3",
    "composer_bg": "#FFFFFF",
    "user_bubble": "#0F6E56",
    "user_text": "#FFFFFF",
    "assistant_bubble": "#FFFFFF",
    "assistant_text": "#1C2430",
    "name_text": "#5B6B7C",
    "status_text": "#5B6B7C",
    "accent": "#0F6E56",
    "accent_hover": "#0B5844",
    "border": "#D5DEE8",
}


class ChatBubble(ctk.CTkFrame):
    """One message row: avatar + bubble, left (assistant) or right (user)."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        *,
        speaker: str,
        text: str,
        is_user: bool,
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self.grid_columnconfigure(1 if not is_user else 0, weight=1)

        bubble_color = COLORS["user_bubble"] if is_user else COLORS["assistant_bubble"]
        text_color = COLORS["user_text"] if is_user else COLORS["assistant_text"]
        side = "e" if is_user else "w"
        avatar_letter = "Y" if is_user else speaker[:1].upper()
        avatar_bg = COLORS["accent"] if is_user else "#2F3A4A"

        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", padx=8, pady=6)

        if not is_user:
            self._avatar(row, avatar_letter, avatar_bg).pack(side="left", padx=(0, 8), anchor="n")
            self._bubble_block(row, speaker, text, bubble_color, text_color, side).pack(
                side="left", fill="x", expand=True, anchor="w"
            )
        else:
            self._bubble_block(row, speaker, text, bubble_color, text_color, side).pack(
                side="right", fill="x", expand=True, anchor="e"
            )
            self._avatar(row, avatar_letter, avatar_bg).pack(side="right", padx=(8, 0), anchor="n")

    def _avatar(self, parent: ctk.CTkFrame, letter: str, bg: str) -> ctk.CTkLabel:
        return ctk.CTkLabel(
            parent,
            text=letter,
            width=34,
            height=34,
            corner_radius=17,
            fg_color=bg,
            text_color="#FFFFFF",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=13),
        )

    def _bubble_block(
        self,
        parent: ctk.CTkFrame,
        speaker: str,
        text: str,
        bubble_color: str,
        text_color: str,
        side: str,
    ) -> ctk.CTkFrame:
        wrap = ctk.CTkFrame(parent, fg_color="transparent")

        name = ctk.CTkLabel(
            wrap,
            text=speaker,
            text_color=COLORS["name_text"],
            font=ctk.CTkFont(family="Segoe UI", size=11),
            anchor=side,
        )
        name.pack(fill="x", padx=4, pady=(0, 2))

        bubble = ctk.CTkFrame(
            wrap,
            fg_color=bubble_color,
            corner_radius=16,
            border_width=0 if side == "e" else 1,
            border_color=COLORS["border"],
        )
        bubble.pack(anchor=side, fill="x")

        label = ctk.CTkLabel(
            bubble,
            text=text,
            text_color=text_color,
            font=ctk.CTkFont(family="Segoe UI", size=14),
            justify="left",
            wraplength=420,
            anchor="w",
        )
        label.pack(padx=14, pady=10, anchor="w")
        return wrap
