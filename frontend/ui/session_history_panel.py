"""Desktop CustomTkinter Conversation Management panel (Active & Archived sessions)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

import customtkinter as ctk


def _format_friendly_timestamp(raw_iso: str) -> str:
    """Format an ISO-8601 timestamp into concise, user-friendly local display text."""
    text = (raw_iso or "").strip()
    if not text:
        return ""
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone()
        now = datetime.now(dt.tzinfo)
        if dt.date() == now.date():
            return dt.strftime("Today, %I:%M %p").lstrip("0")
        return dt.strftime("%b %d, %I:%M %p").replace(" 0", " ")
    except ValueError:
        return text[:16].replace("T", " ")


class SessionHistoryPanel(ctk.CTkFrame):
    """Floating dark-glass card managing Active & Archived conversations cleanly."""

    def __init__(
        self,
        master: Any,
        *,
        on_open_active: Callable[[str], None] | None = None,
        on_open_archived: Callable[[str], None] | None = None,
        on_new_session: Callable[[], None] | None = None,
        on_rename_session: Callable[[str, str], None] | None = None,
        on_archive_session: Callable[[str], None] | None = None,
        on_unarchive_session: Callable[[str], None] | None = None,
        on_delete_session: Callable[[str], None] | None = None,
        on_refresh: Callable[[str], None] | None = None,
        on_close: Callable[[], None] | None = None,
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
        self._on_open_active = on_open_active
        self._on_open_archived = on_open_archived
        self._on_new_session = on_new_session
        self._on_rename_session = on_rename_session
        self._on_archive_session = on_archive_session
        self._on_unarchive_session = on_unarchive_session
        self._on_delete_session = on_delete_session
        self._on_refresh = on_refresh
        self._on_close = on_close

        self._current_tab = "active"
        self._current_session_id: str | None = None
        self._active_items: list[dict[str, Any]] = []
        self._archived_items: list[dict[str, Any]] = []
        self._is_loading = False
        self._is_busy = False

        self._build_ui()

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        # Header + New Session + Refresh + Close buttons
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, padx=16, pady=(14, 10), sticky="ew")
        header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            header,
            text="Conversations",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=14),
            text_color="#F8FAFC",
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        btn_group = ctk.CTkFrame(header, fg_color="transparent")
        btn_group.grid(row=0, column=1, sticky="e")

        self._refresh_btn = ctk.CTkButton(
            btn_group,
            text="↻",
            width=28,
            height=28,
            corner_radius=8,
            fg_color="#131B2E",
            hover_color="#1E293B",
            text_color="#94A3B8",
            command=self._handle_refresh,
        )
        self._refresh_btn.pack(side="left", padx=(0, 6))

        self._new_btn = ctk.CTkButton(
            btn_group,
            text="+ New",
            width=62,
            height=28,
            corner_radius=8,
            fg_color="#0D3B2E",
            hover_color="#065F46",
            text_color="#34D399",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=11),
            command=self._handle_new_session,
        )
        self._new_btn.pack(side="left", padx=(0, 6) if self._on_close else (0, 0))

        if self._on_close:
            ctk.CTkButton(
                btn_group,
                text="✕",
                width=28,
                height=28,
                corner_radius=8,
                fg_color="transparent",
                hover_color="#1E293B",
                text_color="#64748B",
                command=self._on_close,
            ).pack(side="left")

        # Tabs: Active | Archived
        tabs = ctk.CTkFrame(self, fg_color="#090C18", corner_radius=10, border_width=1, border_color="#141A2E")
        tabs.grid(row=1, column=0, padx=16, pady=(0, 8), sticky="ew")
        tabs.grid_columnconfigure(0, weight=1)
        tabs.grid_columnconfigure(1, weight=1)

        self._tab_active_btn = ctk.CTkButton(
            tabs,
            text="Active",
            height=30,
            corner_radius=8,
            fg_color="#13253B",
            hover_color="#1E3A5F",
            text_color="#F8FAFC",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=12),
            command=lambda: self.select_tab("active"),
        )
        self._tab_active_btn.grid(row=0, column=0, padx=3, pady=3, sticky="ew")

        self._tab_archived_btn = ctk.CTkButton(
            tabs,
            text="Archived",
            height=30,
            corner_radius=8,
            fg_color="transparent",
            hover_color="#141A2E",
            text_color="#94A3B8",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=12),
            command=lambda: self.select_tab("archived"),
        )
        self._tab_archived_btn.grid(row=0, column=1, padx=3, pady=3, sticky="ew")

        # Inline status / feedback banner
        self._status_label = ctk.CTkLabel(
            self,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color="#F87171",
            wraplength=310,
            anchor="w",
            justify="left",
        )
        self._status_label.grid(row=2, column=0, padx=16, pady=(0, 4), sticky="ew")
        self._status_label.grid_remove()

        # Scrollable sessions list
        self._list_frame = ctk.CTkScrollableFrame(
            self,
            fg_color="transparent",
            corner_radius=0,
            scrollbar_button_color="#161B30",
            scrollbar_button_hover_color="#212845",
        )
        self._list_frame.grid(row=3, column=0, padx=12, pady=(0, 12), sticky="nsew")
        self._list_frame.grid_columnconfigure(0, weight=1)

    @property
    def current_tab(self) -> str:
        return self._current_tab

    def select_tab(self, tab_name: str) -> None:
        self._current_tab = "archived" if tab_name == "archived" else "active"
        is_active = self._current_tab == "active"
        self._tab_active_btn.configure(
            fg_color="#13253B" if is_active else "transparent",
            text_color="#F8FAFC" if is_active else "#94A3B8",
        )
        self._tab_archived_btn.configure(
            fg_color="#13253B" if not is_active else "transparent",
            text_color="#F8FAFC" if not is_active else "#94A3B8",
        )
        self.set_status("")
        self._render_items()
        if self._on_refresh:
            self._on_refresh(self._current_tab)

    def _handle_new_session(self) -> None:
        if self._is_busy:
            return
        if self._on_new_session:
            self._on_new_session()

    def _handle_refresh(self) -> None:
        self.set_status("")
        self.set_loading(True)
        if self._on_refresh:
            self._on_refresh(self._current_tab)

    def set_loading(self, loading: bool) -> None:
        self._is_loading = loading
        self._refresh_btn.configure(state="disabled" if loading else "normal")
        if loading and not (self._active_items if self._current_tab == "active" else self._archived_items):
            self._render_items()

    def set_busy(self, busy: bool, status_text: str = "") -> None:
        self._is_busy = busy
        self._new_btn.configure(state="disabled" if busy else "normal")
        if status_text:
            self.set_status(status_text, is_error=False)

    def set_status(self, message: str, *, is_error: bool = True) -> None:
        if message:
            self._status_label.configure(
                text=message,
                text_color="#FCA5A5" if is_error else "#34D399",
            )
            self._status_label.grid()
        else:
            self._status_label.grid_remove()

    def set_sessions(
        self,
        *,
        active: list[dict[str, Any]] | None = None,
        archived: list[dict[str, Any]] | None = None,
        current_session_id: str | None = None,
    ) -> None:
        self._is_loading = False
        self._is_busy = False
        self._refresh_btn.configure(state="normal")
        self._new_btn.configure(state="normal")
        if active is not None:
            self._active_items = list(active)
        if archived is not None:
            self._archived_items = list(archived)
        if current_session_id is not None:
            self._current_session_id = current_session_id

        self._tab_active_btn.configure(text=f"Active ({len(self._active_items)})")
        self._tab_archived_btn.configure(text=f"Archived ({len(self._archived_items)})")
        self._render_items()

    def _render_items(self) -> None:
        for child in self._list_frame.winfo_children():
            child.destroy()

        if self._is_loading:
            ctk.CTkLabel(
                self._list_frame,
                text="Loading conversations…",
                font=ctk.CTkFont(family="Segoe UI", size=12),
                text_color="#94A3B8",
            ).pack(pady=36)
            return

        items = self._active_items if self._current_tab == "active" else self._archived_items
        if not items:
            title_txt = (
                "No active conversations"
                if self._current_tab == "active"
                else "No archived conversations"
            )
            sub_txt = (
                "Click + New or start speaking to begin."
                if self._current_tab == "active"
                else "Archived chats stay stored safely without touching memories."
            )
            empty_box = ctk.CTkFrame(
                self._list_frame,
                fg_color="#0A0E1B",
                corner_radius=12,
                border_width=1,
                border_color="#161D33",
            )
            empty_box.pack(fill="x", padx=4, pady=20)
            ctk.CTkLabel(
                empty_box,
                text=title_txt,
                font=ctk.CTkFont(family="Segoe UI Semibold", size=12),
                text_color="#CBD5E1",
            ).pack(pady=(18, 4))
            ctk.CTkLabel(
                empty_box,
                text=sub_txt,
                font=ctk.CTkFont(family="Segoe UI", size=11),
                text_color="#64748B",
                wraplength=260,
                justify="center",
            ).pack(pady=(0, 18), padx=14)
            return

        for item in items:
            self._render_card(item)

    def _render_card(self, item: dict[str, Any]) -> None:
        sid = str(item.get("session_id") or "")
        title = str(item.get("title") or "").strip() or "Untitled Conversation"
        last_act = _format_friendly_timestamp(
            str(item.get("last_activity_at") or item.get("started_at") or "")
        )
        is_current = bool(
            self._current_tab == "active" and self._current_session_id and sid == self._current_session_id
        )

        card = ctk.CTkFrame(
            self._list_frame,
            fg_color="#10192D" if is_current else "#0F1426",
            corner_radius=12,
            border_width=1,
            border_color="#10B981" if is_current else "#1B223F",
        )
        card.pack(fill="x", pady=5, padx=2)

        title_row = ctk.CTkFrame(card, fg_color="transparent")
        title_row.pack(fill="x", padx=12, pady=(10, 2))
        title_row.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            title_row,
            text=title,
            font=ctk.CTkFont(family="Segoe UI Semibold", size=12),
            text_color="#F8FAFC",
            anchor="w",
            wraplength=220,
        ).grid(row=0, column=0, sticky="w")

        if is_current:
            ctk.CTkLabel(
                title_row,
                text="● Active",
                font=ctk.CTkFont(family="Segoe UI Semibold", size=10),
                text_color="#34D399",
                anchor="e",
            ).grid(row=0, column=1, padx=(6, 0), sticky="e")
        elif self._current_tab == "archived":
            ctk.CTkLabel(
                title_row,
                text="Archived",
                font=ctk.CTkFont(family="Segoe UI Semibold", size=10),
                text_color="#FBBF24",
                anchor="e",
            ).grid(row=0, column=1, padx=(6, 0), sticky="e")

        ctk.CTkLabel(
            card,
            text=last_act or sid[:12],
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color="#64748B",
            anchor="w",
        ).pack(fill="x", padx=12, pady=(0, 8))

        actions = ctk.CTkFrame(card, fg_color="transparent")
        actions.pack(fill="x", padx=10, pady=(0, 10))

        if self._current_tab == "active":
            btn_specs = [
                ("Open", "#0D3B2E", "#065F46", "#34D399", lambda s=sid: self._on_open_active(s) if self._on_open_active else None),
                ("Rename", "#162038", "#1E2B4A", "#CBD5E1", lambda s=sid, t=title: self._show_rename_dialog(s, t)),
                ("Archive", "#1E293B", "#334155", "#94A3B8", lambda s=sid: self._on_archive_session(s) if self._on_archive_session else None),
                ("Delete", "#3F1518", "#5F1B20", "#FCA5A5", lambda s=sid, t=title: self._show_delete_confirm_dialog(s, t)),
            ]
        else:
            btn_specs = [
                ("Open", "#162038", "#1E2B4A", "#CBD5E1", lambda s=sid: self._on_open_archived(s) if self._on_open_archived else None),
                ("Unarchive", "#0D3B2E", "#065F46", "#34D399", lambda s=sid: self._on_unarchive_session(s) if self._on_unarchive_session else None),
                ("Delete", "#3F1518", "#5F1B20", "#FCA5A5", lambda s=sid, t=title: self._show_delete_confirm_dialog(s, t)),
            ]

        for col_idx, (label, fg, hover, fg_text, cmd) in enumerate(btn_specs):
            actions.grid_columnconfigure(col_idx, weight=1, uniform="sess_btn")
            ctk.CTkButton(
                actions,
                text=label,
                height=26,
                corner_radius=7,
                fg_color=fg,
                hover_color=hover,
                text_color=fg_text,
                font=ctk.CTkFont(family="Segoe UI Semibold", size=11),
                command=cmd,
            ).grid(row=0, column=col_idx, padx=(0 if col_idx == 0 else 4, 0), sticky="ew")

    def _center_dialog(self, dialog: ctk.CTkToplevel, width: int, height: int) -> None:
        dialog.geometry(f"{width}x{height}")
        try:
            parent = self.winfo_toplevel()
            parent.update_idletasks()
            x = parent.winfo_x() + (parent.winfo_width() - width) // 2
            y = parent.winfo_y() + (parent.winfo_height() - height) // 2
            dialog.geometry(f"{width}x{height}+{x}+{y}")
        except Exception:
            pass

    def _show_rename_dialog(self, session_id: str, current_title: str) -> None:
        if self._is_busy:
            return
        dialog = ctk.CTkToplevel(self)
        dialog.title("Rename Conversation")
        dialog.configure(fg_color="#0F172A")
        dialog.transient(self.winfo_toplevel())
        dialog.grab_set()
        self._center_dialog(dialog, 390, 185)

        ctk.CTkLabel(
            dialog,
            text="Rename Conversation",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=14),
            text_color="#F8FAFC",
        ).pack(pady=(18, 8), padx=20, anchor="w")

        entry = ctk.CTkEntry(
            dialog,
            fg_color="#090D16",
            border_color="#1E293B",
            text_color="#F8FAFC",
            height=34,
        )
        entry.insert(0, current_title)
        entry.pack(padx=20, fill="x")
        entry.focus()

        err_label = ctk.CTkLabel(
            dialog,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color="#FCA5A5",
        )
        err_label.pack(padx=20, pady=(4, 0), anchor="w")

        btn_row = ctk.CTkFrame(dialog, fg_color="transparent")
        btn_row.pack(pady=(10, 16), padx=20, fill="x")

        def _save(_evt: Any = None) -> None:
            new_title = entry.get().strip()
            if not new_title:
                err_label.configure(text="Please enter a conversation title.")
                return
            dialog.destroy()
            if self._on_rename_session:
                self._on_rename_session(session_id, new_title)

        entry.bind("<Return>", _save)
        dialog.bind("<Escape>", lambda _e: dialog.destroy())

        ctk.CTkButton(
            btn_row,
            text="Cancel",
            width=92,
            height=32,
            fg_color="#1E293B",
            hover_color="#334155",
            command=dialog.destroy,
        ).pack(side="right")

        ctk.CTkButton(
            btn_row,
            text="Save",
            width=92,
            height=32,
            fg_color="#0D3B2E",
            hover_color="#065F46",
            text_color="#34D399",
            command=_save,
        ).pack(side="right", padx=(0, 8))

    def _show_delete_confirm_dialog(self, session_id: str, title: str) -> None:
        if self._is_busy:
            return
        dialog = ctk.CTkToplevel(self)
        dialog.title("Confirm Permanent Deletion")
        dialog.configure(fg_color="#0F172A")
        dialog.transient(self.winfo_toplevel())
        dialog.grab_set()
        self._center_dialog(dialog, 420, 210)

        ctk.CTkLabel(
            dialog,
            text="Delete Conversation Permanently?",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=15),
            text_color="#FCA5A5",
        ).pack(pady=(20, 8), padx=20)

        ctk.CTkLabel(
            dialog,
            text=f"'{title}' and all of its messages will be permanently deleted.\n"
                 "Long-term extracted memories will NOT be affected.",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color="#94A3B8",
            wraplength=360,
            justify="center",
        ).pack(pady=6, padx=20)

        btn_row = ctk.CTkFrame(dialog, fg_color="transparent")
        btn_row.pack(pady=(16, 16))

        def _confirm() -> None:
            dialog.destroy()
            if self._on_delete_session:
                self._on_delete_session(session_id)

        dialog.bind("<Escape>", lambda _e: dialog.destroy())

        ctk.CTkButton(
            btn_row,
            text="Cancel",
            width=116,
            height=34,
            fg_color="#1E293B",
            hover_color="#334155",
            command=dialog.destroy,
        ).pack(side="left", padx=(0, 10))

        ctk.CTkButton(
            btn_row,
            text="Delete Permanently",
            width=156,
            height=34,
            fg_color="#7F1D1D",
            hover_color="#991B1B",
            text_color="#FEE2E2",
            command=_confirm,
        ).pack(side="left")
