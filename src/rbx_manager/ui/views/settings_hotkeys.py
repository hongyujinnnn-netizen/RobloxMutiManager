"""SettingsHotkeysSection extracted from App shell."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import datetime
import math
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox
from typing import Any
import webbrowser

import customtkinter as ctk

from rbx_manager.app.version import APP_VERSION, RELEASES_PAGE_URL, get_runtime_version
from rbx_manager.farm.controller import FarmController
from rbx_manager.farm.respawn import RespawnService
from rbx_manager.platform.hotkey_registry import HOTKEY_ACTION_MAP, HOTKEY_ACTIONS, HotkeyConfig
from rbx_manager.platform.keybinds import (
    KeyConflict,
    MODIFIER_KEYS,
    display_binding,
    format_binding,
    normalize_binding,
    tk_event_modifiers,
    tk_keysym_to_name,
)
from rbx_manager.platform.window_manager import get_client_rect_screen, get_foreground_roblox_pid
from rbx_manager.roblox import api as roblox_api
from rbx_manager.roblox import launcher
from rbx_manager.storage.app_storage import Account, SavedGame, SavedServer, Storage
from rbx_manager.updater import updater as app_updater
from rbx_manager.ui.themes import base as theme
from ..widgets import *


class SettingsHotkeysSection:
    def __init__(self, app: Any) -> None:
        self.app = app

    def _build_hotkey_config_card(self, parent: tk.Misc) -> ctk.CTkFrame:
        card = ctk.CTkFrame(
            parent,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        self.app._hotkey_card = card
        self.app._hotkey_rows = {}

        # Header
        hdr = ctk.CTkFrame(card, fg_color="transparent")
        hdr.pack(fill="x", padx=16, pady=(14, 10))
        hdr_left = ctk.CTkFrame(hdr, fg_color="transparent")
        hdr_left.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            hdr_left,
            text="⌨  Hotkey Config",
            font=(self.app.font, 14, "bold"),
            text_color=theme.TEXT,
        ).pack(anchor="w")
        ctk.CTkLabel(
            hdr_left,
            text="Global keyboard shortcuts. Click a key to rebind; Esc cancels, Backspace unbinds.",
            font=(self.app.font, 12),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w")

        ctk.CTkButton(
            hdr,
            text="Reset all",
            height=32,
            width=90,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.app.font, 12, "bold"),
            command=self._reset_all_hotkeys,
        ).pack(side="right")

        ctk.CTkFrame(card, height=1, fg_color=theme.BORDER).pack(fill="x", padx=16)

        # Table header
        col_hdr = ctk.CTkFrame(card, fg_color="transparent")
        col_hdr.pack(fill="x", padx=16, pady=(8, 4))
        self._configure_hotkey_row_grid(col_hdr)
        for col_idx, title in enumerate(("ACTION", "KEY", "TRIGGER", "SCOPE", "ON", "")):
            if not title:
                continue
            ctk.CTkLabel(
                col_hdr,
                text=title,
                font=(self.app.font, 10, "bold"),
                text_color=theme.TEXT_DIM,
                anchor="w",
            ).grid(row=0, column=col_idx, sticky="w", padx=(0, 8))

        ctk.CTkFrame(card, height=1, fg_color=theme.BORDER).pack(fill="x", padx=16)

        # Action rows
        rows_container = ctk.CTkFrame(card, fg_color="transparent")
        rows_container.pack(fill="x", padx=16, pady=(4, 8))

        for idx, adef in enumerate(HOTKEY_ACTIONS):
            if idx > 0:
                ctk.CTkFrame(rows_container, height=1, fg_color=theme.BORDER).pack(fill="x")
            self._build_hotkey_action_row(rows_container, adef)

        # Consolidated conflict warning banner (packed dynamically when conflicts exist)
        self.app._hotkey_conflict_banner = ctk.CTkFrame(
            card,
            fg_color=theme.CHIP_ERR_BG,
            border_color=theme.RED,
            border_width=1,
            corner_radius=8,
        )
        self.app._hotkey_conflict_lbl = ctk.CTkLabel(
            self.app._hotkey_conflict_banner,
            text="",
            font=(self.app.font, 12, "bold"),
            text_color=theme.CHIP_ERR_FG,
            anchor="w",
            justify="left",
            wraplength=760,
        )
        self.app._hotkey_conflict_lbl.pack(fill="x", padx=12, pady=8)

        self._refresh_hotkey_card_ui()
        return card

    @staticmethod
    def _configure_hotkey_row_grid(frame: ctk.CTkFrame) -> None:
        frame.grid_columnconfigure(0, weight=1, minsize=170)
        frame.grid_columnconfigure(1, minsize=186)
        frame.grid_columnconfigure(2, minsize=136)
        frame.grid_columnconfigure(3, minsize=112)
        frame.grid_columnconfigure(4, minsize=62)
        frame.grid_columnconfigure(5, minsize=30)

    def _build_hotkey_action_row(self, parent: tk.Misc, adef) -> None:
        aid = adef.id
        binding = self.app.storage.hotkeys.get(aid)
        has_options = aid in ("respawn", "hop_server", "rejoin")

        outer = ctk.CTkFrame(parent, fg_color="transparent")
        outer.pack(fill="x", pady=4)

        row = ctk.CTkFrame(outer, fg_color="transparent")
        row.pack(fill="x", pady=4)
        self._configure_hotkey_row_grid(row)

        # Col 0: Icon + Action label
        act_lbl = ctk.CTkLabel(
            row,
            text=f"{adef.icon}  {adef.label}",
            font=(self.app.font, 13, "bold" if aid == "hop_server" else "normal"),
            text_color=theme.TEXT,
            anchor="w",
        )
        act_lbl.grid(row=0, column=0, sticky="w", padx=(0, 8))

        # Col 1: Key chip button + edit icon cue
        key_wrap = ctk.CTkFrame(row, fg_color="transparent")
        key_wrap.grid(row=0, column=1, sticky="w", padx=(0, 8))
        key_btn = ctk.CTkButton(
            key_wrap,
            text=display_binding(binding.key),
            height=30,
            width=128,
            corner_radius=8,
            fg_color=theme.CHIP_BLUE_BG,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BLUE,
            text_color=theme.BLUE_FG,
            font=(self.app.font, 12, "bold"),
            command=lambda a=aid: self._toggle_hotkey_capture(a),
        )
        key_btn.pack(side="left", padx=(0, 4))

        edit_btn = ctk.CTkButton(
            key_wrap,
            text="✎",
            height=30,
            width=30,
            corner_radius=8,
            fg_color="transparent",
            hover_color=theme.HOVER,
            text_color=theme.TEXT_DIM,
            font=(self.app.font, 13),
            command=lambda a=aid: self._toggle_hotkey_capture(a),
        )
        edit_btn.pack(side="left")

        # Col 2: Trigger (Press / Tap alone / Double-press checkbox)
        double_var: tk.BooleanVar | None = None
        if adef.supports_double_press:
            double_var = tk.BooleanVar(value=bool(binding.double_press))
            ctk.CTkCheckBox(
                row,
                text="Double-press",
                variable=double_var,
                command=lambda a=aid: self._on_hotkey_double_press_toggled(a),
                checkbox_width=16,
                checkbox_height=16,
                corner_radius=4,
                fg_color=theme.BLUE,
                hover_color=theme.BLUE_HOVER,
                text_color=theme.TEXT,
                font=(self.app.font, 12),
            ).grid(row=0, column=2, sticky="w", padx=(0, 8))
        else:
            trig_txt = "Tap alone" if adef.trigger == "tap" else "Press"
            ctk.CTkLabel(
                row,
                text=trig_txt,
                font=(self.app.font, 12),
                text_color=theme.TEXT_DIM,
                anchor="w",
            ).grid(row=0, column=2, sticky="w", padx=(0, 8))

        # Col 3: Scope pill
        is_global = adef.scope == "global"
        scope_pill = ctk.CTkFrame(
            row,
            fg_color=theme.CHIP_IDL_BG if is_global else theme.CHIP_PURPLE_BG,
            corner_radius=999,
        )
        scope_pill.grid(row=0, column=3, sticky="w", padx=(0, 8))
        ctk.CTkLabel(
            scope_pill,
            text="Global" if is_global else "Roblox focused",
            font=(self.app.font, 11, "bold"),
            text_color=theme.CHIP_IDL_FG if is_global else theme.PURPLE_FG,
            padx=9,
            pady=2,
        ).pack()

        # Col 4: Enable switch (or lock icon for Emergency Stop)
        enabled_var: tk.BooleanVar | None = None
        switch: ctk.CTkSwitch | None = None
        if adef.can_disable:
            enabled_var = tk.BooleanVar(value=bool(binding.enabled))
            switch = ctk.CTkSwitch(
                row,
                text="",
                width=42,
                variable=enabled_var,
                command=lambda a=aid: self._on_hotkey_enabled_toggled(a),
                progress_color=theme.BLUE,
                button_color="#FFFFFF",
                button_hover_color="#F3F4F6",
                fg_color=theme.BORDER,
            )
            switch.grid(row=0, column=4, sticky="w", padx=(0, 4))
        else:
            lock_lbl = ctk.CTkLabel(
                row,
                text="🔒",
                font=(self.app.font, 13),
                text_color=theme.TEXT_DIM,
                width=42,
                anchor="center",
            )
            lock_lbl.grid(row=0, column=4, sticky="w", padx=(0, 4))
            _Tooltip(lock_lbl, "Emergency Stop is always enabled for safety.", self.app.font)

        # Col 5: Optional expandable options button (contents lazy-built on first expand)
        exp_btn: ctk.CTkButton | None = None
        opts_frame: ctk.CTkFrame | None = None
        if has_options:
            exp_btn = ctk.CTkButton(
                row,
                text="▸",
                width=26,
                height=26,
                corner_radius=6,
                fg_color="transparent",
                hover_color=theme.HOVER,
                text_color=theme.TEXT_DIM,
                font=(self.app.font, 13, "bold"),
                command=lambda a=aid: self._toggle_hotkey_options(a),
            )
            exp_btn.grid(row=0, column=5, sticky="e")

            opts_frame = ctk.CTkFrame(
                outer,
                fg_color=theme.CARD_2,
                corner_radius=8,
            )

        self.app._hotkey_rows[aid] = {
            "def": adef,
            "key_btn": key_btn,
            "edit_btn": edit_btn,
            "double_var": double_var,
            "enabled_var": enabled_var,
            "switch": switch,
            "exp_btn": exp_btn,
            "opts_frame": opts_frame,
            "extra": {},
        }

    def _populate_hotkey_options_panel(
        self,
        panel: ctk.CTkFrame,
        action_id: str,
        binding,
    ) -> dict[str, object]:
        extra: dict[str, object] = {}
        inner = ctk.CTkFrame(panel, fg_color="transparent")
        inner.pack(fill="x", padx=12, pady=8)

        def _add_num_input(
            parent_f: tk.Misc,
            label: str,
            var: tk.StringVar,
            unit: str,
            commit_cb,
            width: int = 58,
        ) -> None:
            blk = ctk.CTkFrame(parent_f, fg_color="transparent")
            blk.pack(side="left", padx=(0, 16))
            ctk.CTkLabel(
                blk, text=label, font=(self.app.font, 12), text_color=theme.TEXT_DIM
            ).pack(side="left", padx=(0, 6))
            ent = ctk.CTkEntry(
                blk,
                textvariable=var,
                width=width,
                height=28,
                corner_radius=6,
                fg_color=theme.CARD,
                border_color=theme.BORDER,
                text_color=theme.TEXT,
                font=(self.app.font, 12),
                justify="center",
            )
            ent.pack(side="left")
            ent.bind("<Return>", commit_cb)
            ent.bind("<FocusOut>", commit_cb)
            ctk.CTkLabel(
                blk, text=unit, font=(self.app.font, 12), text_color=theme.TEXT_DIM
            ).pack(side="left", padx=(4, 0))

        if action_id == "respawn":
            opts = binding.options
            menu_var = tk.StringVar(value=str(int(opts.get("menu_delay_ms", 120))))
            confirm_var = tk.StringVar(value=str(int(opts.get("confirm_delay_ms", 80))))
            cd_var = tk.StringVar(value=f"{float(opts.get('cooldown_sec', 1.0)):.1f}")
            cb = lambda _e=None: self._commit_hotkey_options("respawn")
            _add_num_input(inner, "Menu delay", menu_var, "ms", cb)
            _add_num_input(inner, "Confirm delay", confirm_var, "ms", cb)
            _add_num_input(inner, "Cooldown", cd_var, "s", cb)
            extra.update({"menu_var": menu_var, "confirm_var": confirm_var, "cd_var": cd_var})

            shift_tip = ctk.CTkLabel(
                panel,
                text="Tip: disable Shift Lock in Roblox settings or pick another key. If Esc menu is open, Esc closes it instead.",
                font=(self.app.font, 11),
                text_color=theme.TEXT_DIM,
                anchor="w",
            )
            shift_tip.pack(fill="x", padx=12, pady=(0, 8))
            extra["shift_tip"] = shift_tip

        elif action_id in ("hop_server", "rejoin"):
            opts = binding.options
            target_lbl_map = {"focused": "Focused window", "selected": "Selected / running"}
            cur_target = str(opts.get("target", "focused"))
            target_var = tk.StringVar(value=target_lbl_map.get(cur_target, "Focused window"))

            ctk.CTkLabel(
                inner,
                text="Hop target" if action_id == "hop_server" else "Rejoin target",
                font=(self.app.font, 12),
                text_color=theme.TEXT_DIM,
            ).pack(side="left", padx=(0, 6))
            ctk.CTkOptionMenu(
                inner,
                values=["Focused window", "Selected / running"],
                variable=target_var,
                command=lambda _choice, a=action_id: self._commit_hotkey_options(a),
                width=165,
                height=28,
                corner_radius=6,
                fg_color=theme.CARD,
                button_color=theme.HOVER,
                button_hover_color=theme.BORDER,
                dropdown_fg_color=theme.CARD,
                dropdown_hover_color=theme.HOVER,
                dropdown_text_color=theme.TEXT,
                text_color=theme.TEXT,
                font=(self.app.font, 12),
            ).pack(side="left", padx=(0, 18))

            cd_var = tk.StringVar(value=f"{float(opts.get('cooldown_sec', 4.0)):.0f}")
            _add_num_input(
                inner,
                "Cooldown",
                cd_var,
                "s",
                lambda _e=None, a=action_id: self._commit_hotkey_options(a),
            )
            extra.update({"target_var": target_var, "cd_var": cd_var})

        return extra

    def _toggle_hotkey_options(self, action_id: str) -> None:
        row_info = self.app._hotkey_rows.get(action_id)
        if not row_info or row_info["opts_frame"] is None:
            return
        if action_id in self.app._hotkey_expanded:
            self.app._hotkey_expanded.discard(action_id)
            row_info["opts_frame"].pack_forget()
            row_info["exp_btn"].configure(text="▸")
        else:
            if not row_info["extra"]:
                binding = self.app.storage.hotkeys.get(action_id)
                row_info["extra"] = self._populate_hotkey_options_panel(
                    row_info["opts_frame"], action_id, binding
                )
            self.app._hotkey_expanded.add(action_id)
            row_info["opts_frame"].pack(fill="x", padx=(16, 4), pady=(2, 6))
            row_info["exp_btn"].configure(text="▾")

    def _commit_hotkey_options(self, action_id: str) -> None:
        row_info = self.app._hotkey_rows.get(action_id)
        if not row_info:
            return
        b = self.app.storage.hotkeys.get(action_id)
        extra = row_info["extra"]
        changed = False

        if action_id == "respawn":
            opts = b.options
            try:
                menu_ms = max(30, min(1000, int(extra["menu_var"].get().strip())))
            except ValueError:
                menu_ms = int(opts.get("menu_delay_ms", 120))
            try:
                confirm_ms = max(30, min(1000, int(extra["confirm_var"].get().strip())))
            except ValueError:
                confirm_ms = int(opts.get("confirm_delay_ms", 80))
            try:
                cd = round(max(0.3, min(10.0, float(extra["cd_var"].get().strip()))), 2)
            except ValueError:
                cd = float(opts.get("cooldown_sec", 1.0))
            extra["menu_var"].set(str(menu_ms))
            extra["confirm_var"].set(str(confirm_ms))
            extra["cd_var"].set(f"{cd:.1f}")
            if (
                menu_ms != opts.get("menu_delay_ms")
                or confirm_ms != opts.get("confirm_delay_ms")
                or cd != opts.get("cooldown_sec")
            ):
                opts["menu_delay_ms"] = menu_ms
                opts["confirm_delay_ms"] = confirm_ms
                opts["cooldown_sec"] = cd
                changed = True

        elif action_id in ("hop_server", "rejoin"):
            opts = b.options
            raw_t = extra["target_var"].get()
            target_val = "selected" if "Selected" in raw_t else "focused"
            try:
                cd = round(max(2.0, min(60.0, float(extra["cd_var"].get().strip()))), 1)
            except ValueError:
                cd = float(opts.get("cooldown_sec", 4.0))
            extra["cd_var"].set(f"{cd:.0f}" if cd == int(cd) else f"{cd:.1f}")
            if target_val != opts.get("target") or cd != opts.get("cooldown_sec"):
                opts["target"] = target_val
                opts["cooldown_sec"] = cd
                changed = True

        if changed:
            try:
                self.app.storage.save()
            except Exception as exc:
                self.app._append_log(f"[Hotkey] Could not save options: {exc}")
            self._sync_hotkeys_to_controller(emit_conflicts=False)

    def _sync_hotkeys_to_controller(self, *, emit_conflicts: bool = False) -> None:
        conflicts = self.app.farm.update_hotkeys(self.app.storage.hotkeys, emit_conflicts=emit_conflicts)
        self.app._hotkey_conflicts = conflicts
        # Re-apply temporary disarms for any unresolved candidate errors still shown on screen
        for cand_aid in list(self.app._hotkey_conflict_candidates.keys()):
            self.app.farm.disable_hotkey_for_conflict(cand_aid)
        self._refresh_hotkey_card_ui()
        self._refresh_dynamic_hotkey_labels()

    def _refresh_hotkey_card_ui(self) -> None:
        if not hasattr(self.app, "_hotkey_card") or not self.app._hotkey_rows:
            return

        banner_lines: list[str] = []
        any_conflict = False

        for adef in HOTKEY_ACTIONS:
            aid = adef.id
            row_info = self.app._hotkey_rows.get(aid)
            if not row_info:
                continue
            b = self.app.storage.hotkeys.get(aid)
            key_btn = row_info["key_btn"]
            enabled_var = row_info["enabled_var"]
            switch = row_info["switch"]
            double_var = row_info["double_var"]

            if double_var is not None:
                double_var.set(bool(b.double_press))

            # Determine active conflict (either from unsaved candidate or saved conflict)
            cand_entry = self.app._hotkey_conflict_candidates.get(aid)
            saved_conflicts = self.app._hotkey_conflicts.get(aid, [])
            if cand_entry is not None:
                shown_key, row_conflicts = cand_entry
            else:
                shown_key, row_conflicts = b.key, saved_conflicts

            is_capturing = self.app._hotkey_capture_action == aid
            if is_capturing:
                if self.app._hotkey_capture_pending_mod:
                    preview = f"{display_binding(self.app._hotkey_capture_pending_mod)} + …"
                else:
                    preview = "Press keys… (Esc)"
                theme.set_cfg(
                    key_btn,
                    text=preview,
                    width=148,
                    fg_color=theme.BLUE,
                    hover_color=theme.BLUE_HOVER,
                    border_color=theme.BLUE,
                    text_color="#FFFFFF",
                )
            elif row_conflicts:
                any_conflict = True
                theme.set_cfg(
                    key_btn,
                    text=display_binding(shown_key),
                    width=128,
                    fg_color=theme.CHIP_ERR_BG,
                    hover_color=theme.CHIP_ERR_BG,
                    border_color=theme.RED,
                    text_color=theme.CHIP_ERR_FG,
                )
                sources = "; ".join(c.source_label for c in row_conflicts)
                banner_lines.append(
                    f'⚠ {adef.label} ("{display_binding(shown_key)}"): {sources}.'
                )
            elif not b.key or (adef.can_disable and not b.enabled):
                idle_txt = f"{display_binding(b.key)} (OFF)" if b.key else "—"
                theme.set_cfg(
                    key_btn,
                    text=idle_txt,
                    width=128,
                    fg_color=theme.CHIP_IDL_BG,
                    hover_color=theme.HOVER,
                    border_color=theme.BORDER,
                    text_color=theme.CHIP_IDL_FG,
                )
            else:
                theme.set_cfg(
                    key_btn,
                    text=display_binding(b.key),
                    width=128,
                    fg_color=theme.CHIP_BLUE_BG,
                    hover_color=theme.HOVER,
                    border_color=theme.BLUE,
                    text_color=theme.BLUE_FG,
                )

            if enabled_var is not None and switch is not None:
                if row_conflicts:
                    enabled_var.set(False)
                    theme.set_cfg(switch, state="disabled")
                else:
                    enabled_var.set(bool(b.enabled))
                    theme.set_cfg(switch, state="normal")

        if any_conflict and banner_lines:
            banner_lines.append("Conflicting hotkey(s) are DISABLED until changed.")
            self.app._hotkey_conflict_lbl.configure(text="\n".join(banner_lines))
            if not self.app._hotkey_conflict_banner.winfo_manager():
                self.app._hotkey_conflict_banner.pack(fill="x", padx=16, pady=(4, 12))
            if not self.app._hotkey_capture_action:
                theme.set_cfg(self.app._hotkey_card, border_color=theme.RED)
        else:
            if self.app._hotkey_conflict_banner.winfo_manager():
                self.app._hotkey_conflict_banner.pack_forget()
            if self.app._hotkey_capture_action:
                theme.set_cfg(self.app._hotkey_card, border_color=theme.BLUE)
            else:
                theme.set_cfg(self.app._hotkey_card, border_color=theme.BORDER)

    def _refresh_dynamic_hotkey_labels(self) -> None:
        if "farm" in self.app._views and hasattr(self.app._views["farm"], "refresh_hotkey_labels"):
            self.app._views["farm"].refresh_hotkey_labels()
        if hasattr(self.app, "_hop_tooltip"):
            b = self.app.storage.hotkeys.get("hop_server")
            if b.enabled and b.key and "hop_server" not in self.app._hotkey_conflicts:
                self.app._hop_tooltip.set_text(f"Hop selected ({display_binding(b.key)} in game)")
            else:
                self.app._hop_tooltip.set_text("Hop selected")
        if hasattr(self.app, "_rejoin_tooltip"):
            b = self.app.storage.hotkeys.get("rejoin")
            if b.enabled and b.key and "rejoin" not in self.app._hotkey_conflicts:
                self.app._rejoin_tooltip.set_text(f"Rejoin ({display_binding(b.key)} in game)")
            else:
                self.app._rejoin_tooltip.set_text("Rejoin last server")

    def _on_hotkey_enabled_toggled(self, action_id: str) -> None:
        adef = HOTKEY_ACTION_MAP[action_id]
        row_info = self.app._hotkey_rows.get(action_id)
        if not row_info or row_info["enabled_var"] is None:
            return
        if action_id in self.app._hotkey_conflict_candidates or action_id in self.app._hotkey_conflicts:
            row_info["enabled_var"].set(False)
            return
        b = self.app.storage.hotkeys.get(action_id)
        new_en = bool(row_info["enabled_var"].get())
        if new_en and not b.key:
            row_info["enabled_var"].set(False)
            self.app.show_toast(f"Assign a key for {adef.label} first.", kind="info")
            return
        b.enabled = new_en
        try:
            self.app.storage.save()
        except Exception as exc:
            self.app._append_log(f"[Hotkey] Could not save hotkey toggle: {exc}")
        self._sync_hotkeys_to_controller(emit_conflicts=False)
        state_txt = f"enabled ({display_binding(b.key)})" if b.enabled else "disabled"
        self.app.show_toast(f"{adef.label} {state_txt}", kind="ok" if b.enabled else "info")

    def _on_hotkey_double_press_toggled(self, action_id: str) -> None:
        row_info = self.app._hotkey_rows.get(action_id)
        if not row_info or row_info["double_var"] is None:
            return
        b = self.app.storage.hotkeys.get(action_id)
        b.double_press = bool(row_info["double_var"].get())
        try:
            self.app.storage.save()
        except Exception as exc:
            self.app._append_log(f"[Hotkey] Could not save double-press setting: {exc}")
        self._sync_hotkeys_to_controller(emit_conflicts=False)

    def _toggle_hotkey_capture(self, action_id: str) -> None:
        if self.app._hotkey_capture_action == action_id:
            self._cancel_hotkey_capture()
        else:
            self._start_hotkey_capture(action_id)

    def _start_hotkey_capture(self, action_id: str) -> None:
        if self.app._hotkey_capture_action is not None:
            self._end_hotkey_capture(restore_suppressed=False)
        self.app._hotkey_capture_action = action_id
        self.app._hotkey_capture_pending_mod = None
        self.app.farm.set_hotkey_capture_suppressed(True)
        try:
            self.app.root.focus_set()
        except Exception:
            pass
        self.app._hotkey_capture_press_id = self.app.root.bind(
            "<KeyPress>", self._on_hotkey_capture_keypress, add="+"
        )
        self.app._hotkey_capture_release_id = self.app.root.bind(
            "<KeyRelease>", self._on_hotkey_capture_keyrelease, add="+"
        )
        self.app._hotkey_capture_focus_id = self.app.root.bind(
            "<FocusOut>", self._on_hotkey_capture_focus_out, add="+"
        )
        self.app._hotkey_capture_after_id = self.app.root.after(10_000, self._cancel_hotkey_capture)
        self._refresh_hotkey_card_ui()

    def _on_hotkey_capture_focus_out(self, event) -> None:
        """Cancel capture if the entire Manager window loses focus (e.g. user Alt+Tabs away)."""
        if self.app._hotkey_capture_action is None:
            return
        if getattr(event, "widget", None) is self.app.root:
            self._cancel_hotkey_capture()

    def _end_hotkey_capture(self, *, restore_suppressed: bool = True) -> None:
        self.app._hotkey_capture_action = None
        self.app._hotkey_capture_pending_mod = None
        if self.app._hotkey_capture_after_id is not None:
            try:
                self.app.root.after_cancel(self.app._hotkey_capture_after_id)
            except Exception:
                pass
            self.app._hotkey_capture_after_id = None
        if self.app._hotkey_capture_press_id is not None:
            try:
                self.app.root.unbind("<KeyPress>", self.app._hotkey_capture_press_id)
            except Exception:
                pass
            self.app._hotkey_capture_press_id = None
        if self.app._hotkey_capture_release_id is not None:
            try:
                self.app.root.unbind("<KeyRelease>", self.app._hotkey_capture_release_id)
            except Exception:
                pass
            self.app._hotkey_capture_release_id = None
        if self.app._hotkey_capture_focus_id is not None:
            try:
                self.app.root.unbind("<FocusOut>", self.app._hotkey_capture_focus_id)
            except Exception:
                pass
            self.app._hotkey_capture_focus_id = None
        if restore_suppressed:
            self.app.root.after(150, lambda: self.app.farm.set_hotkey_capture_suppressed(False))
        self._refresh_hotkey_card_ui()

    def _cancel_hotkey_capture(self) -> None:
        if self.app._hotkey_capture_action is None:
            return
        self._end_hotkey_capture(restore_suppressed=True)

    def _on_hotkey_capture_keypress(self, event) -> str:
        aid = self.app._hotkey_capture_action
        if aid is None:
            return ""
        adef = HOTKEY_ACTION_MAP[aid]
        key_name = tk_keysym_to_name(event)
        mods = set(tk_event_modifiers(event))
        if self.app._hotkey_capture_pending_mod and self.app._hotkey_capture_pending_mod != key_name:
            mods.add(self.app._hotkey_capture_pending_mod)
        if key_name:
            mods.discard(key_name)

        if not key_name:
            return "break"

        # Esc (without modifiers) cancels capture
        if key_name == "esc" and not mods:
            self._cancel_hotkey_capture()
            return "break"

        # Backspace / Delete (without modifiers) unbinds the action
        if key_name in ("backspace", "delete") and not mods:
            self._end_hotkey_capture(restore_suppressed=True)
            self._apply_hotkey_candidate(aid, "")
            return "break"

        # For chord-capable actions, holding a modifier starts a chord preview;
        # releasing it without another key binds the bare modifier.
        if key_name in MODIFIER_KEYS and adef.allow_chord and not mods:
            self.app._hotkey_capture_pending_mod = key_name
            self._refresh_hotkey_card_ui()
            return "break"

        candidate = format_binding(mods, key_name)
        self._end_hotkey_capture(restore_suppressed=True)
        self._apply_hotkey_candidate(aid, candidate)
        return "break"

    def _on_hotkey_capture_keyrelease(self, event) -> str:
        aid = self.app._hotkey_capture_action
        if aid is None or self.app._hotkey_capture_pending_mod is None:
            return ""
        key_name = tk_keysym_to_name(event)
        if key_name == self.app._hotkey_capture_pending_mod:
            candidate = key_name
            self._end_hotkey_capture(restore_suppressed=True)
            self._apply_hotkey_candidate(aid, candidate)
            return "break"
        return ""

    def _apply_hotkey_candidate(self, action_id: str, candidate: str) -> None:
        adef = HOTKEY_ACTION_MAP[action_id]
        norm = normalize_binding(candidate)

        # Unbind request
        if not norm:
            if not adef.can_disable:
                conflicts = self.app.farm.check_hotkey_conflict(action_id, "")
                self.app._hotkey_conflict_candidates[action_id] = ("", conflicts)
                self._refresh_hotkey_card_ui()
                self.app.show_toast(f"{adef.label} cannot be unbound.", kind="warn")
                return
            self.app._hotkey_conflict_candidates.pop(action_id, None)
            b = self.app.storage.hotkeys.get(action_id)
            b.key = ""
            b.enabled = False
            try:
                self.app.storage.save()
            except Exception as exc:
                self.app._append_log(f"[Hotkey] Could not save unbound hotkey: {exc}")
            self._sync_hotkeys_to_controller(emit_conflicts=False)
            self.app.show_toast(f"{adef.label} unbound", kind="info")
            return

        conflicts = self.app.farm.check_hotkey_conflict(action_id, norm)
        if conflicts:
            # Show red chip + banner, do NOT persist, disarm conflicting action(s)
            self.app._hotkey_conflict_candidates[action_id] = (norm, conflicts)
            self.app.farm.disable_hotkey_for_conflict(action_id)
            self._refresh_hotkey_card_ui()
            sources = "; ".join(c.source_label for c in conflicts)
            self.app.show_toast(
                f'"{display_binding(norm)}" conflicts with {conflicts[0].source_label}. Choose another key.',
                kind="warn",
                duration_ms=5000,
            )
            self.app._append_log(
                f"[Hotkey] Blocked '{display_binding(norm)}' for {adef.label}: {sources}"
            )
            return

        # Valid binding: clear candidate error, auto-enable, save, and re-arm live
        self.app._hotkey_conflict_candidates.pop(action_id, None)
        b = self.app.storage.hotkeys.get(action_id)
        b.key = norm
        b.enabled = True
        try:
            self.app.storage.save()
        except Exception as exc:
            self.app._append_log(f"[Hotkey] Could not save hotkey: {exc}")
        self._sync_hotkeys_to_controller(emit_conflicts=False)
        self.app.show_toast(f"{adef.label} set to {display_binding(norm)}", kind="ok")
        self.app._append_log(f"[Hotkey] {adef.label} bound to {display_binding(norm)} (enabled).")

    def _reset_all_hotkeys(self, *, confirm: bool = True) -> None:
        if self.app._hotkey_capture_action is not None:
            self._cancel_hotkey_capture()
        if confirm and not messagebox.askyesno(
            "Reset Hotkeys",
            "Reset all hotkeys and timing options to their default values?",
            parent=self.app.root,
        ):
            return
        self.app._hotkey_conflict_candidates.clear()
        self.app.storage.hotkeys = HotkeyConfig.defaults()
        try:
            self.app.storage.save()
        except Exception as exc:
            self.app._append_log(f"[Hotkey] Could not save default hotkeys: {exc}")
        self._sync_hotkeys_to_controller(emit_conflicts=False)
        # Sync option panel inputs back to defaults
        for aid, row_info in self.app._hotkey_rows.items():
            extra = row_info["extra"]
            b = self.app.storage.hotkeys.get(aid)
            if aid == "respawn" and extra:
                extra["menu_var"].set(str(b.options.get("menu_delay_ms", 120)))
                extra["confirm_var"].set(str(b.options.get("confirm_delay_ms", 80)))
                extra["cd_var"].set(f"{float(b.options.get('cooldown_sec', 1.0)):.1f}")
            elif aid in ("hop_server", "rejoin") and extra:
                extra["target_var"].set("Focused window")
                extra["cd_var"].set(f"{float(b.options.get('cooldown_sec', 4.0)):.0f}")
        self.app.show_toast("All hotkeys reset to defaults", kind="ok")
        self.app._append_log("[Hotkey] Reset all hotkeys to defaults.")

    def _check_hotkeys_on_startup(self) -> None:
        if self.app._hotkey_capture_action is not None or self.app._hotkey_conflict_candidates:
            return
        conflicts = self.app.farm.update_hotkeys(self.app.storage.hotkeys, emit_conflicts=False)
        self.app._hotkey_conflicts = conflicts
        self._refresh_hotkey_card_ui()
        self._refresh_dynamic_hotkey_labels()
        if conflicts:
            first_aid = next(iter(conflicts))
            adef = HOTKEY_ACTION_MAP.get(first_aid)
            lbl = adef.label if adef else first_aid
            key_txt = display_binding(self.app.storage.hotkeys.get(first_aid).key)
            first_src = conflicts[first_aid][0].source_label
            self.app.show_toast(
                f"{lbl} hotkey disabled: {key_txt} overlaps with {first_src}",
                kind="warn",
                duration_ms=6000,
            )
            for aid, cs in conflicts.items():
                a_lbl = HOTKEY_ACTION_MAP[aid].label if aid in HOTKEY_ACTION_MAP else aid
                sources = "; ".join(c.source_label for c in cs)
                self.app._append_log(
                    f"[Hotkey] Warning: {a_lbl} disabled on startup due to overlap: {sources}"
                )
