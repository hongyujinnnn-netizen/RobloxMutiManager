"""SettingsNotificationsSection extracted from App shell."""

from __future__ import annotations

import tkinter as tk
from typing import Any

import customtkinter as ctk

from rbx_manager.platform.notifications import NOTIFICATION_EVENTS
from rbx_manager.ui.themes import base as theme


class SettingsNotificationsSection:
    """Builds and manages the Windows Notifications settings card."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self._event_vars: dict[str, tk.BooleanVar] = {}
        self._child_switches: list[ctk.CTkSwitch] = []
        self._child_labels: list[ctk.CTkLabel] = []

    def _build_notifications_card(self, parent: tk.Misc) -> ctk.CTkFrame:
        cfg = self.app.storage.notifications
        self._event_vars = {}
        self._child_switches = []
        self._child_labels = []

        card = ctk.CTkFrame(
            parent,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        self.app._notifications_card = card

        # Header row: title + Send test button + master switch
        hdr = ctk.CTkFrame(card, fg_color="transparent")
        hdr.pack(fill="x", padx=16, pady=(14, 10))

        hdr_left = ctk.CTkFrame(hdr, fg_color="transparent")
        hdr_left.pack(side="left", fill="x", expand=True)

        title_row = ctk.CTkFrame(hdr_left, fg_color="transparent")
        title_row.pack(anchor="w")
        ctk.CTkLabel(
            title_row,
            text=" Windows Notifications",
            image=theme.make_icon("bell", theme.BLUE_FG, size=15),
            compound="left",
            font=(self.app.font, 13, "bold"),
            text_color=theme.TEXT,
        ).pack(side="left")

        ctk.CTkLabel(
            hdr_left,
            text="Show native Windows notification banners for farm, egg reset, and client events.",
            font=(self.app.font, 12),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(2, 0))

        hdr_right = ctk.CTkFrame(hdr, fg_color="transparent")
        hdr_right.pack(side="right", anchor="center")

        self.app._notif_enabled_var = tk.BooleanVar(value=bool(cfg.enabled))
        ctk.CTkSwitch(
            hdr_right,
            text="",
            width=44,
            variable=self.app._notif_enabled_var,
            command=self._on_master_toggled,
            progress_color=theme.accent("primary"),
            button_color="#FFFFFF",
            button_hover_color="#F3F4F6",
            fg_color=theme.BORDER,
        ).pack(side="right")

        ctk.CTkButton(
            hdr_right,
            text="Send test",
            height=30,
            width=92,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.app.font, 12, "bold"),
            command=self._on_send_test,
        ).pack(side="right", padx=(0, 12))

        ctk.CTkFrame(card, height=1, fg_color=theme.BORDER).pack(fill="x", padx=16)

        # Behavior options
        self.app._notif_bg_only_var = tk.BooleanVar(value=bool(cfg.only_when_background))
        self._add_toggle_row(
            card,
            title="Only when app is in background",
            subtitle="Suppress Windows banners while Roblox Multi-Manager is focused.",
            variable=self.app._notif_bg_only_var,
            command=self._on_option_changed,
            pady=(10, 6),
        )

        self.app._notif_sound_var = tk.BooleanVar(value=bool(cfg.sound))
        self._add_toggle_row(
            card,
            title="Play notification sound",
            subtitle="Use the default Windows notification sound (turn off for silent banners).",
            variable=self.app._notif_sound_var,
            command=self._on_option_changed,
            pady=(4, 10),
        )

        ctk.CTkFrame(card, height=1, fg_color=theme.BORDER).pack(fill="x", padx=16)

        # Events header
        ctk.CTkLabel(
            card,
            text="EVENTS",
            font=(self.app.font, 11, "bold"),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", padx=16, pady=(10, 4))

        for idx, ev in enumerate(NOTIFICATION_EVENTS):
            var = tk.BooleanVar(
                value=bool((cfg.events or {}).get(ev.id, ev.default_enabled))
            )
            self._event_vars[ev.id] = var
            is_last = idx == len(NOTIFICATION_EVENTS) - 1
            self._add_toggle_row(
                card,
                title=ev.label,
                subtitle=ev.description,
                variable=var,
                command=lambda eid=ev.id: self._on_event_toggled(eid),
                pady=(4, 14 if is_last else 6),
            )

        self._sync_child_states()
        return card

    def _add_toggle_row(
        self,
        parent: tk.Misc,
        *,
        title: str,
        subtitle: str,
        variable: tk.BooleanVar,
        command: Any,
        pady: tuple[int, int],
    ) -> None:
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=pady)

        left = ctk.CTkFrame(row, fg_color="transparent")
        left.pack(side="left", fill="x", expand=True, padx=(0, 12))

        title_lbl = ctk.CTkLabel(
            left,
            text=title,
            font=(self.app.font, 13),
            text_color=theme.TEXT,
        )
        title_lbl.pack(anchor="w")
        ctk.CTkLabel(
            left,
            text=subtitle,
            font=(self.app.font, 11),
            text_color=theme.TEXT_DIM,
            wraplength=560,
            justify="left",
        ).pack(anchor="w")

        sw = ctk.CTkSwitch(
            row,
            text="",
            width=44,
            variable=variable,
            command=command,
            progress_color=theme.BLUE,
            button_color="#FFFFFF",
            button_hover_color="#F3F4F6",
            fg_color=theme.BORDER,
        )
        sw.pack(side="right")

        self._child_switches.append(sw)
        self._child_labels.append(title_lbl)

    def _sync_child_states(self) -> None:
        enabled = bool(self.app._notif_enabled_var.get())
        state = "normal" if enabled else "disabled"
        text_color = theme.TEXT if enabled else theme.TEXT_DIM
        for sw in self._child_switches:
            theme.set_cfg(sw, state=state)
        for lbl in self._child_labels:
            theme.set_cfg(lbl, text_color=text_color)

    def _save_config(self) -> None:
        cfg = self.app.storage.notifications
        self.app.notifier.update_config(cfg)
        try:
            self.app.storage.save()
        except Exception as exc:
            self.app._append_log(f"[Notifications] Could not save notification settings: {exc}")

    def _on_master_toggled(self) -> None:
        self.app.storage.notifications.enabled = bool(self.app._notif_enabled_var.get())
        self._sync_child_states()
        self._save_config()

    def _on_option_changed(self) -> None:
        cfg = self.app.storage.notifications
        cfg.only_when_background = bool(self.app._notif_bg_only_var.get())
        cfg.sound = bool(self.app._notif_sound_var.get())
        self._save_config()

    def _on_event_toggled(self, event_id: str) -> None:
        var = self._event_vars.get(event_id)
        if var is None:
            return
        self.app.storage.notifications.set_event_enabled(event_id, bool(var.get()))
        self._save_config()

    def _on_send_test(self) -> None:
        ok = self.app.notifier.send_test()
        if ok:
            self.app.show_toast("Sent test Windows notification", kind="ok")
        else:
            self.app.show_toast("Could not send Windows notification", kind="warn")
