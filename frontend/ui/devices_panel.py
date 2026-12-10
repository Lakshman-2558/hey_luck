"""Desktop CustomTkinter Device Management & Secure Pairing Panel."""

from __future__ import annotations

from typing import Any, Callable

import customtkinter as ctk

from frontend.ui.session_history_panel import _format_friendly_timestamp

_DEVICE_TYPE_ICONS = {
    "desktop": "💻",
    "mobile": "📱",
    "tablet": "📲",
    "tv": "📺",
    "smartwatch": "⌚",
    "other": "🔌",
}


class DevicesPanel(ctk.CTkFrame):
    """Floating dark-glass card managing registered user devices & pairing."""

    def __init__(
        self,
        master: Any,
        *,
        on_pair_device: Callable[[], dict[str, Any] | None] | None = None,
        on_rename_device: Callable[[str, str], None] | None = None,
        on_revoke_device: Callable[[str], None] | None = None,
        on_remove_device: Callable[[str], None] | None = None,
        on_refresh: Callable[[], None] | None = None,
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
        self._on_pair_device = on_pair_device
        self._on_rename_device = on_rename_device
        self._on_revoke_device = on_revoke_device
        self._on_remove_device = on_remove_device
        self._on_refresh = on_refresh
        self._on_close = on_close

        self._devices: list[dict[str, Any]] = []
        self._is_loading = False
        self._is_busy = False

        self._build_ui()

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, padx=16, pady=(14, 8), sticky="ew")
        header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            header,
            text="Devices",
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

        self._pair_btn = ctk.CTkButton(
            btn_group,
            text="+ Pair",
            width=64,
            height=28,
            corner_radius=8,
            fg_color="#0D3B2E",
            hover_color="#065F46",
            text_color="#34D399",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=11),
            command=self._handle_pair_click,
        )
        self._pair_btn.pack(side="left", padx=(0, 6) if self._on_close else (0, 0))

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

        # Summary subtitle bar
        self._summary_label = ctk.CTkLabel(
            self,
            text="Registered devices sharing your Hey Luck brain",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color="#64748B",
            anchor="w",
        )
        self._summary_label.grid(row=1, column=0, padx=16, pady=(0, 6), sticky="ew")

        # Inline status / feedback label
        self._status_label = ctk.CTkLabel(
            self,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color="#34D399",
            wraplength=310,
            anchor="w",
            justify="left",
        )
        self._status_label.grid(row=2, column=0, padx=16, pady=(0, 4), sticky="ew")
        self._status_label.grid_remove()

        # Scrollable device cards
        self._list_frame = ctk.CTkScrollableFrame(
            self,
            fg_color="transparent",
            corner_radius=0,
            scrollbar_button_color="#161B30",
            scrollbar_button_hover_color="#212845",
        )
        self._list_frame.grid(row=3, column=0, padx=12, pady=(0, 12), sticky="nsew")
        self._list_frame.grid_columnconfigure(0, weight=1)

    def set_loading(self, loading: bool) -> None:
        self._is_loading = loading
        self._refresh_btn.configure(state="disabled" if loading else "normal")
        if loading and not self._devices:
            self._render_devices()

    def set_busy(self, busy: bool, status_text: str = "") -> None:
        self._is_busy = busy
        self._pair_btn.configure(state="disabled" if busy else "normal")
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

    def set_devices(self, devices: list[dict[str, Any]] | None) -> None:
        self._is_loading = False
        self._is_busy = False
        self._refresh_btn.configure(state="normal")
        self._pair_btn.configure(state="normal")
        if devices is not None:
            self._devices = list(devices)
        active_count = sum(1 for d in self._devices if d.get("status") == "active")
        online_count = sum(1 for d in self._devices if d.get("is_online"))
        self._summary_label.configure(
            text=f"{active_count} active device(s) • {online_count} online now"
        )
        self._render_devices()

    def _handle_refresh(self) -> None:
        self.set_status("")
        self.set_loading(True)
        if self._on_refresh:
            self._on_refresh()

    def _handle_pair_click(self) -> None:
        if self._is_busy:
            return
        if self._on_pair_device:
            self.show_pairing_dialog()

    def _render_devices(self) -> None:
        for child in self._list_frame.winfo_children():
            child.destroy()

        if self._is_loading:
            ctk.CTkLabel(
                self._list_frame,
                text="Loading registered devices…",
                font=ctk.CTkFont(family="Segoe UI", size=12),
                text_color="#94A3B8",
            ).pack(pady=36)
            return

        if not self._devices:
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
                text="No devices registered yet",
                font=ctk.CTkFont(family="Segoe UI Semibold", size=12),
                text_color="#CBD5E1",
            ).pack(pady=(18, 4))
            ctk.CTkLabel(
                empty_box,
                text="Click + Pair to connect your phone or another device securely.",
                font=ctk.CTkFont(family="Segoe UI", size=11),
                text_color="#64748B",
                wraplength=260,
                justify="center",
            ).pack(pady=(0, 18), padx=14)
            return

        for dev in self._devices:
            self._render_device_card(dev)

    def _render_device_card(self, dev: dict[str, Any]) -> None:
        did = str(dev.get("device_id") or "")
        name = str(dev.get("device_name") or "Device")
        dtype = str(dev.get("device_type") or "other").lower()
        icon = _DEVICE_TYPE_ICONS.get(dtype, "🔌")
        plat_os = str(dev.get("platform_os") or "").strip()
        status_val = str(dev.get("status") or "active").lower()
        is_online = bool(dev.get("is_online"))
        is_current = bool(dev.get("is_current_device"))
        last_seen = _format_friendly_timestamp(str(dev.get("last_seen_at") or ""))

        card = ctk.CTkFrame(
            self._list_frame,
            fg_color="#10192D" if is_current else "#0F1426",
            corner_radius=12,
            border_width=1,
            border_color="#10B981" if is_current else ("#451A1D" if status_val == "revoked" else "#1B223F"),
        )
        card.pack(fill="x", pady=5, padx=2)

        top_row = ctk.CTkFrame(card, fg_color="transparent")
        top_row.pack(fill="x", padx=12, pady=(10, 2))
        top_row.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            top_row,
            text=f"{icon}  {name}",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=12),
            text_color="#F8FAFC" if status_val != "revoked" else "#94A3B8",
            anchor="w",
            wraplength=215,
        ).grid(row=0, column=0, sticky="w")

        if is_current:
            ctk.CTkLabel(
                top_row,
                text="This Device",
                font=ctk.CTkFont(family="Segoe UI Semibold", size=10),
                text_color="#34D399",
                anchor="e",
            ).grid(row=0, column=1, padx=(6, 0), sticky="e")
        elif status_val == "revoked":
            ctk.CTkLabel(
                top_row,
                text="Revoked",
                font=ctk.CTkFont(family="Segoe UI Semibold", size=10),
                text_color="#F87171",
                anchor="e",
            ).grid(row=0, column=1, padx=(6, 0), sticky="e")
        elif is_online:
            ctk.CTkLabel(
                top_row,
                text="● Online",
                font=ctk.CTkFont(family="Segoe UI Semibold", size=10),
                text_color="#34D399",
                anchor="e",
            ).grid(row=0, column=1, padx=(6, 0), sticky="e")
        else:
            ctk.CTkLabel(
                top_row,
                text="○ Offline",
                font=ctk.CTkFont(family="Segoe UI", size=10),
                text_color="#64748B",
                anchor="e",
            ).grid(row=0, column=1, padx=(6, 0), sticky="e")

        meta_parts = [dtype.title()]
        if plat_os:
            meta_parts.append(plat_os)
        if last_seen:
            meta_parts.append(f"Seen {last_seen}")
        ctk.CTkLabel(
            card,
            text=" • ".join(meta_parts),
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color="#64748B",
            anchor="w",
        ).pack(fill="x", padx=12, pady=(0, 8))

        actions = ctk.CTkFrame(card, fg_color="transparent")
        actions.pack(fill="x", padx=10, pady=(0, 10))

        btn_specs = [
            ("Rename", "#162038", "#1E2B4A", "#CBD5E1", lambda d=did, n=name: self._show_rename_dialog(d, n)),
        ]
        if status_val == "active":
            btn_specs.append(
                (
                    "Revoke",
                    "#3B2412",
                    "#5C381B",
                    "#FCD34D",
                    lambda d=did, n=name: self._show_confirm_dialog(
                        d,
                        n,
                        action_label="Revoke Access",
                        body_text=f"'{n}' will immediately lose access on its next request until re-paired.",
                        confirm_fg="#92400E",
                        confirm_hover="#B45309",
                        on_confirm=self._on_revoke_device,
                    ),
                )
            )
        btn_specs.append(
            (
                "Remove",
                "#3F1518",
                "#5F1B20",
                "#FCA5A5",
                lambda d=did, n=name: self._show_confirm_dialog(
                    d,
                    n,
                    action_label="Remove Device",
                    body_text=f"Remove '{n}' permanently from the registry? Shared conversation history stays intact.",
                    confirm_fg="#7F1D1D",
                    confirm_hover="#991B1B",
                    on_confirm=self._on_remove_device,
                ),
            )
        )

        for col_idx, (label, fg, hover, fg_text, cmd) in enumerate(btn_specs):
            actions.grid_columnconfigure(col_idx, weight=1, uniform="dev_btn")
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

    def show_pairing_dialog(self) -> None:
        """Request a short-lived one-time pairing code and display it for mobile/other devices."""
        dialog = ctk.CTkToplevel(self)
        dialog.title("Pair New Device")
        dialog.configure(fg_color="#0F172A")
        dialog.transient(self.winfo_toplevel())
        dialog.grab_set()
        self._center_dialog(dialog, 430, 290)
        dialog.bind("<Escape>", lambda _e: dialog.destroy())

        ctk.CTkLabel(
            dialog,
            text="Pair a New Device",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=15),
            text_color="#F8FAFC",
        ).pack(pady=(18, 6), padx=20, anchor="w")

        ctk.CTkLabel(
            dialog,
            text="Enter this one-time code in Mobile Settings -> Access Token / Pairing Code, or open the Wi-Fi pairing URL.",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color="#94A3B8",
            wraplength=390,
            justify="left",
        ).pack(padx=20, anchor="w")

        code_box = ctk.CTkFrame(dialog, fg_color="#070B14", corner_radius=10, border_width=1, border_color="#1E293B")
        code_box.pack(fill="x", padx=20, pady=(12, 8))

        code_label = ctk.CTkLabel(
            code_box,
            text="Generating pairing code…",
            font=ctk.CTkFont(family="Consolas", size=16, weight="bold"),
            text_color="#34D399",
        )
        code_label.pack(pady=(10, 4), padx=12)

        url_label = ctk.CTkLabel(
            code_box,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color="#64748B",
            wraplength=365,
        )
        url_label.pack(pady=(0, 10), padx=12)

        expiry_label = ctk.CTkLabel(
            dialog,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color="#94A3B8",
        )
        expiry_label.pack(padx=20, anchor="w")

        state: dict[str, str] = {"code": "", "url": ""}

        def _generate() -> None:
            if not self._on_pair_device:
                return
            try:
                res = self._on_pair_device() or {}
                code = str(res.get("pairing_code") or "")
                url = str(res.get("pairing_url") or "")
                ttl = int(res.get("expires_in") or 300)
                state["code"] = code
                state["url"] = url
                code_label.configure(text=code or "Unavailable")
                url_label.configure(text=url)
                expiry_label.configure(text=f"Single-use code • expires in {ttl // 60} min ({ttl}s)")
            except Exception as exc:
                code_label.configure(text="Failed generating code", text_color="#FCA5A5")
                expiry_label.configure(text=str(exc), text_color="#FCA5A5")

        btn_row = ctk.CTkFrame(dialog, fg_color="transparent")
        btn_row.pack(fill="x", padx=20, pady=(14, 16))

        def _copy(value: str, msg: str) -> None:
            if not value:
                return
            try:
                dialog.clipboard_clear()
                dialog.clipboard_append(value)
                expiry_label.configure(text=msg, text_color="#34D399")
            except Exception:
                pass

        ctk.CTkButton(
            btn_row,
            text="Copy Code",
            width=96,
            height=32,
            fg_color="#0D3B2E",
            hover_color="#065F46",
            text_color="#34D399",
            command=lambda: _copy(state["code"], "Pairing code copied to clipboard."),
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            btn_row,
            text="Copy URL",
            width=90,
            height=32,
            fg_color="#162038",
            hover_color="#1E2B4A",
            text_color="#CBD5E1",
            command=lambda: _copy(state["url"], "Pairing URL copied to clipboard."),
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            btn_row,
            text="New Code",
            width=84,
            height=32,
            fg_color="#1E293B",
            hover_color="#334155",
            command=_generate,
        ).pack(side="left")

        ctk.CTkButton(
            btn_row,
            text="Close",
            width=74,
            height=32,
            fg_color="transparent",
            hover_color="#1E293B",
            text_color="#94A3B8",
            command=dialog.destroy,
        ).pack(side="right")

        _generate()

    def _show_rename_dialog(self, device_id: str, current_name: str) -> None:
        if self._is_busy:
            return
        dialog = ctk.CTkToplevel(self)
        dialog.title("Rename Device")
        dialog.configure(fg_color="#0F172A")
        dialog.transient(self.winfo_toplevel())
        dialog.grab_set()
        self._center_dialog(dialog, 390, 185)

        ctk.CTkLabel(
            dialog,
            text="Rename Device",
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
        entry.insert(0, current_name)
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
            new_name = entry.get().strip()
            if not new_name:
                err_label.configure(text="Please enter a device name.")
                return
            dialog.destroy()
            if self._on_rename_device:
                self._on_rename_device(device_id, new_name)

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

    def _show_confirm_dialog(
        self,
        device_id: str,
        name: str,
        *,
        action_label: str,
        body_text: str,
        confirm_fg: str,
        confirm_hover: str,
        on_confirm: Callable[[str], None] | None,
    ) -> None:
        if self._is_busy:
            return
        dialog = ctk.CTkToplevel(self)
        dialog.title(action_label)
        dialog.configure(fg_color="#0F172A")
        dialog.transient(self.winfo_toplevel())
        dialog.grab_set()
        self._center_dialog(dialog, 420, 205)
        dialog.bind("<Escape>", lambda _e: dialog.destroy())

        ctk.CTkLabel(
            dialog,
            text=f"{action_label}?",
            font=ctk.CTkFont(family="Segoe UI Semibold", size=15),
            text_color="#FCA5A5",
        ).pack(pady=(20, 8), padx=20)

        ctk.CTkLabel(
            dialog,
            text=body_text,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color="#94A3B8",
            wraplength=365,
            justify="center",
        ).pack(pady=6, padx=20)

        btn_row = ctk.CTkFrame(dialog, fg_color="transparent")
        btn_row.pack(pady=(16, 16))

        def _confirm() -> None:
            dialog.destroy()
            if on_confirm:
                on_confirm(device_id)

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
            text=action_label,
            width=150,
            height=34,
            fg_color=confirm_fg,
            hover_color=confirm_hover,
            text_color="#FEE2E2",
            command=_confirm,
        ).pack(side="left")
