"""Farm target Roblox window selector card."""

from __future__ import annotations

import tkinter as tk
from typing import Any

import customtkinter as ctk

from rbx_manager.ui.themes import base as theme

_FOCUSED_TARGET_LABEL = "Focused Roblox window"


class FarmTargetCard:
    """Builds and manages the Farm target-window card hosted in Settings."""

    def __init__(self, view: Any) -> None:
        self.view = view

    def build_target_card(self, parent: tk.Misc) -> ctk.CTkFrame | None:
        """Build the Farm target window card inside the Settings view."""
        if not self.view.controller.available:
            return None

        self.view._ensure_safety_vars()

        card = ctk.CTkFrame(
            parent,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )

        # Header matching Settings cards
        hdr = ctk.CTkFrame(card, fg_color="transparent")
        hdr.pack(fill="x", padx=16, pady=(14, 10))
        left = ctk.CTkFrame(hdr, fg_color="transparent")
        left.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            left,
            text="Farm target window",
            font=(self.view.font, 13, "bold"),
            text_color=theme.TEXT,
        ).pack(anchor="w")
        self.view._target_desc_lbl = ctk.CTkLabel(
            left,
            text=self._format_target_desc(),
            font=(self.view.font, 12),
            text_color=theme.TEXT_DIM,
        )
        self.view._target_desc_lbl.pack(anchor="w")

        ctk.CTkFrame(card, height=1, fg_color=theme.BORDER).pack(fill="x", padx=16)

        target_inner = ctk.CTkFrame(card, fg_color="transparent")
        target_inner.pack(fill="x", padx=16, pady=(12, 14))

        # Row A: Target dropdown + right-aligned window status
        row_a = ctk.CTkFrame(target_inner, fg_color="transparent")
        row_a.pack(fill="x", pady=(0, 10))

        ctk.CTkLabel(
            row_a,
            text="Target client:",
            font=(self.view.font, 12, "bold"),
            text_color=theme.TEXT,
        ).pack(side="left", padx=(0, 8))

        self.view.target_var = tk.StringVar(value=_FOCUSED_TARGET_LABEL)
        self.view.target_menu = ctk.CTkOptionMenu(
            row_a,
            values=[_FOCUSED_TARGET_LABEL],
            variable=self.view.target_var,
            command=self._on_target_changed,
            width=230,
            height=30,
            corner_radius=8,
            fg_color=theme.CARD_2,
            button_color=theme.HOVER,
            button_hover_color=theme.BORDER,
            dropdown_fg_color=theme.CARD,
            dropdown_hover_color=theme.HOVER,
            dropdown_text_color=theme.TEXT,
            text_color=theme.TEXT,
            font=(self.view.font, 12),
        )
        self.view.target_menu.pack(side="left")

        self.view.win_info_lbl = ctk.CTkLabel(
            row_a,
            text="No Roblox window detected",
            font=(self.view.font, 12),
            text_color=theme.CHIP_ERR_FG,
            anchor="e",
        )
        self.view.win_info_lbl.pack(side="right", padx=(10, 0))

        # Row B: Detect + Focus window + Focus checkboxes
        row_b = ctk.CTkFrame(target_inner, fg_color="transparent")
        row_b.pack(fill="x", pady=(0, 8))

        ctk.CTkButton(
            row_b,
            text="⟳ Detect",
            width=86,
            height=30,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.view.font, 12),
            command=self._on_detect_window,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            row_b,
            text="Focus window",
            width=110,
            height=30,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.view.font, 12),
            command=self._on_focus_window,
        ).pack(side="left", padx=(0, 16))

        self.view.only_focused_var = tk.BooleanVar(
            value=bool(self.view.controller.settings.only_when_roblox_focused)
        )
        self.view.only_focused_cb = ctk.CTkCheckBox(
            row_b,
            text="Only run when Roblox is focused",
            variable=self.view.only_focused_var,
            command=self.view._on_only_focused_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.view.font, 12),
        )
        self.view.only_focused_cb.pack(side="left")

        # Row C: Auto-focus on Start checkbox (synced with Safety card)
        row_c = ctk.CTkFrame(target_inner, fg_color="transparent")
        row_c.pack(fill="x", pady=(0, 8))

        self.view._auto_focus_cb = ctk.CTkCheckBox(
            row_c,
            text=self._format_auto_focus_label(),
            variable=self.view._safety_auto_focus_var,
            command=self.view._safety_on_auto_focus_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.view.font, 12),
        )
        self.view._auto_focus_cb.pack(side="left")

        # Row D: Info line
        ctk.CTkLabel(
            target_inner,
            text="ⓘ Input goes to the focused window. Only one client can be farmed at a time.",
            height=16,
            font=(self.view.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(anchor="w")

        self.refresh_targets()
        return card

    def refresh_targets(self) -> None:
        if not self.view.controller.available or self.view.target_menu is None or self.view.target_var is None:
            return

        with self.view.app._pids_lock:
            pids_snapshot = dict(self.view.app.pids)

        values: list[str] = [_FOCUSED_TARGET_LABEL]
        pid_map: dict[str, int | None] = {_FOCUSED_TARGET_LABEL: None}

        for acc in self.view.app.storage.accounts:
            pid = pids_snapshot.get(acc.id)
            if pid:
                label = f"{acc.label} (pid {pid})"
                if label in pid_map:
                    continue
                values.append(label)
                pid_map[label] = int(pid)

        self.view._target_pid_map = pid_map
        self.view.target_menu.configure(values=values)

        current_pid = self.view.controller.get_target_pid()
        matched_label: str | None = None
        if current_pid is not None:
            for lbl, mapped_pid in pid_map.items():
                if mapped_pid == current_pid:
                    matched_label = lbl
                    break

        if matched_label is not None:
            self.view.target_var.set(matched_label)
        else:
            self.view.target_var.set(_FOCUSED_TARGET_LABEL)
            if current_pid is not None:
                self.view.controller.set_target_pid(None)

        self._update_window_info()

    def _update_window_info(self) -> None:
        if not self.view.controller.available or self.view.win_info_lbl is None:
            return
        win = self.view.controller.detect_window()
        if win is not None:
            w = win.client_rect.width
            h = win.client_rect.height
            proc = win.process_name or "Roblox"
            self.view.win_info_lbl.configure(
                text=f"Window: {proc}  {w}×{h}",
                text_color=theme.TEXT_DIM,
            )
        else:
            self.view.win_info_lbl.configure(
                text="No Roblox window detected",
                text_color=theme.CHIP_ERR_FG,
            )

    def _on_target_changed(self, choice: str) -> None:
        if not self.view.controller.available:
            return
        pid = self.view._target_pid_map.get(choice)
        self.view.controller.set_target_pid(pid)
        self._update_window_info()

    def _on_detect_window(self) -> None:
        if not self.view.controller.available:
            return
        self._update_window_info()

    def _on_focus_window(self) -> None:
        if not self.view.controller.available:
            return
        if not self.view.controller.focus_target_window():
            self.view.app.show_toast("No matching Roblox window detected.", kind="warn")
        else:
            self._update_window_info()

    def _format_target_desc(self) -> str:
        lbl = self.view.controller.get_hotkey_display("farm_toggle")
        suffix = f" ({lbl})" if lbl and lbl != "—" else ""
        return f"Choose which Roblox window Farm targets and how focus behaves on Start{suffix}."

    def _format_auto_focus_label(self) -> str:
        lbl = self.view.controller.get_hotkey_display("farm_toggle")
        suffix = f" ({lbl})" if lbl and lbl != "—" else ""
        return f"Auto focus Roblox window on Start{suffix}"
