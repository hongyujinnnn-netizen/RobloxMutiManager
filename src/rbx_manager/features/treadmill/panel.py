"""Treadmill config panel and Live Status group for FarmView."""

from __future__ import annotations

import tkinter as tk
from typing import Any

import customtkinter as ctk

from rbx_manager.farm.base import PanelContext
from rbx_manager.ui.themes import base as theme
from .config import (
    TREADMILL_MAX_INTERVAL_SEC,
    TREADMILL_MIN_INTERVAL_SEC,
    TREADMILL_PRESETS,
    clamp_interval_sec,
)
from .task import format_countdown


class TreadmillPanel:
    """Builds and manages the Treadmill (TAB-only Anti-AFK) configuration cards."""

    INTERVAL_STEP_SEC: int = 30

    def __init__(self, parent: Any, ctx: PanelContext) -> None:
        self.ctx = ctx
        self.app = ctx.app
        self.controller = ctx.controller
        self.font = ctx.font
        self.frame = ctk.CTkFrame(parent, fg_color="transparent")
        self.frame.grid_columnconfigure(0, weight=1)

        self._tm_syncing = False
        self._tm_built = True

        make_card = ctx.make_card or self._make_card_fallback
        make_entry = ctx.make_entry or self._make_entry_fallback

        # Card 1: Anti-AFK (TAB Only)
        _, c1 = make_card(self.frame)
        ctk.CTkLabel(
            c1,
            text="Anti-AFK (TAB Only)",
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        ).pack(anchor="w", pady=(0, 2))

        desc_lbl = ctk.CTkLabel(
            c1,
            text=(
                "Keeps your character online in games without server refresh by "
                "pressing TAB instead of Space (won't jump off the treadmill)."
            ),
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
            justify="left",
        )
        desc_lbl.pack(fill="x", anchor="w", pady=(0, 10))
        c1.bind(
            "<Configure>",
            lambda e, lbl=desc_lbl: lbl.configure(wraplength=max(220, int(e.width) - 4)),
            add="+",
        )

        preset_values = list(TREADMILL_PRESETS.keys()) + ["Custom"]
        self._tm_preset_var = tk.StringVar(value="5m")
        self._tm_preset_seg = ctk.CTkSegmentedButton(
            c1,
            values=preset_values,
            variable=self._tm_preset_var,
            command=self._tm_on_preset_selected,
            height=30,
            corner_radius=8,
            fg_color=theme.CARD_2,
            selected_color=theme.accent("primary"),
            selected_hover_color=theme.accent_hover("primary"),
            unselected_color=theme.CARD_2,
            unselected_hover_color=theme.HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12, "bold"),
        )
        self._tm_preset_seg.pack(anchor="w", pady=(0, 10))

        ctrl_grid = ctk.CTkFrame(c1, fg_color="transparent")
        ctrl_grid.pack(fill="x", pady=(0, 10))
        ctrl_grid.grid_columnconfigure(0, weight=1)
        ctrl_grid.grid_columnconfigure(1, weight=1)

        # Interval (s) stepper
        int_col = ctk.CTkFrame(ctrl_grid, fg_color="transparent")
        int_col.grid(row=0, column=0, sticky="w", padx=(0, 12))
        ctk.CTkLabel(
            int_col,
            text="Interval (s)",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))

        int_spin = ctk.CTkFrame(int_col, fg_color="transparent")
        int_spin.pack(anchor="w")
        ctk.CTkButton(
            int_spin,
            text="−",
            width=28,
            height=28,
            corner_radius=6,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.font, 13, "bold"),
            command=lambda: self._tm_step_interval(-self.INTERVAL_STEP_SEC),
        ).pack(side="left")

        self._tm_interval_var = tk.StringVar(value="300")
        self._tm_interval_entry = make_entry(
            int_spin, self._tm_interval_var, width=64, justify="center"
        )
        self._tm_interval_entry.pack(side="left", padx=4)
        self._tm_interval_entry.bind("<FocusOut>", self._tm_commit_interval, add="+")
        self._tm_interval_entry.bind("<Return>", self._tm_commit_interval, add="+")
        self._tm_interval_entry.bind("<KP_Enter>", self._tm_commit_interval, add="+")

        ctk.CTkButton(
            int_spin,
            text="+",
            width=28,
            height=28,
            corner_radius=6,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.font, 13, "bold"),
            command=lambda: self._tm_step_interval(self.INTERVAL_STEP_SEC),
        ).pack(side="left")

        # Read-only Key pill (TAB fixed)
        key_col = ctk.CTkFrame(ctrl_grid, fg_color="transparent")
        key_col.grid(row=0, column=1, sticky="w")
        ctk.CTkLabel(
            key_col,
            text="Key",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))

        key_badge = ctk.CTkFrame(
            key_col,
            fg_color=theme.CARD_2,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=8,
            height=28,
        )
        key_badge.pack(anchor="w")
        ctk.CTkLabel(
            key_badge,
            text="TAB  (fixed)",
            font=(self.font, 12, "bold"),
            text_color=theme.TEXT,
        ).pack(padx=12, pady=3)

        # Double-tap TAB checkbox
        self._tm_double_tap_var = tk.BooleanVar(value=True)
        self._tm_double_tap_cb = ctk.CTkCheckBox(
            c1,
            text="Double-tap TAB (keep player list state)",
            variable=self._tm_double_tap_var,
            command=self._tm_on_double_tap_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        )
        self._tm_double_tap_cb.pack(anchor="w", pady=(0, 8))

        # Press TAB immediately on start checkbox
        self._tm_tap_on_start_var = tk.BooleanVar(value=False)
        self._tm_tap_on_start_cb = ctk.CTkCheckBox(
            c1,
            text="Press TAB immediately on start",
            variable=self._tm_tap_on_start_var,
            command=self._tm_on_tap_on_start_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        )
        self._tm_tap_on_start_cb.pack(anchor="w")

        # Card 2: Window Focus (replaces shared Safety & Anti-AFK card so Space is never shown/used)
        _, c2 = make_card(self.frame)
        ctk.CTkLabel(
            c2,
            text="Window Focus",
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        ).pack(anchor="w", pady=(0, 8))

        self._tm_auto_focus_var = tk.BooleanVar(value=True)
        self._tm_auto_focus_cb = ctk.CTkCheckBox(
            c2,
            text="Auto focus Roblox on start",
            variable=self._tm_auto_focus_var,
            command=self._tm_on_auto_focus_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        )
        self._tm_auto_focus_cb.pack(anchor="w", pady=(0, 6))

        focus_note = ctk.CTkLabel(
            c2,
            text="Global Space Anti-AFK is automatically disabled in Treadmill mode.",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
            justify="left",
        )
        focus_note.pack(fill="x", anchor="w")
        c2.bind(
            "<Configure>",
            lambda e, lbl=focus_note: lbl.configure(wraplength=max(220, int(e.width) - 4)),
            add="+",
        )

        self.sync_from_config()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _make_card_fallback(self, parent: tk.Misc) -> tuple[ctk.CTkFrame, ctk.CTkFrame]:
        card = ctk.CTkFrame(
            parent,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        card.pack(fill="x", pady=(0, 10))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=14, pady=12)
        return card, inner

    def _make_entry_fallback(
        self,
        parent: tk.Misc,
        textvariable: tk.StringVar,
        *,
        width: int = 76,
        justify: str = "left",
    ) -> ctk.CTkEntry:
        return ctk.CTkEntry(
            parent,
            textvariable=textvariable,
            width=width,
            height=28,
            corner_radius=8,
            fg_color=theme.CARD_2,
            border_color=theme.BORDER,
            border_width=1,
            text_color=theme.TEXT,
            font=(self.font, 12),
            justify=justify,
        )

    def _cfg(self) -> Any:
        return self.controller.get_feature_config("treadmill")

    def _tm_notify_change(self) -> None:
        if self._tm_syncing:
            return
        self.ctx.on_config_changed()

    def _tm_on_preset_selected(self, choice: str) -> None:
        if self._tm_syncing or not self.controller.available:
            return
        sec = TREADMILL_PRESETS.get(choice)
        if sec is None:
            return
        cfg = self._cfg()
        cfg.interval_sec = int(sec)
        self._tm_interval_var.set(str(cfg.interval_sec))
        self._tm_notify_change()

    def _tm_step_interval(self, delta: int) -> None:
        if not self.controller.available:
            return
        cfg = self._cfg()
        prev = clamp_interval_sec(cfg.interval_sec)
        new_val = max(
            TREADMILL_MIN_INTERVAL_SEC,
            min(TREADMILL_MAX_INTERVAL_SEC, prev + int(delta)),
        )
        cfg.interval_sec = new_val
        self._tm_interval_var.set(str(new_val))
        self._tm_preset_seg.set(cfg.preset_name())
        if new_val != prev:
            self._tm_notify_change()

    def _tm_commit_interval(self, _event: Any = None) -> None:
        if self._tm_syncing or not self.controller.available:
            return
        cfg = self._cfg()
        prev = clamp_interval_sec(cfg.interval_sec)
        raw = self._tm_interval_var.get().strip()
        try:
            val = int(raw)
        except ValueError:
            self._tm_interval_var.set(str(prev))
            return
        val = clamp_interval_sec(val, default=prev)
        self._tm_interval_var.set(str(val))
        if val != prev:
            cfg.interval_sec = val
            self._tm_preset_seg.set(cfg.preset_name())
            self._tm_notify_change()

    def _tm_on_double_tap_changed(self) -> None:
        if self._tm_syncing or not self.controller.available:
            return
        self._cfg().double_tap_tab = bool(self._tm_double_tap_var.get())
        self._tm_notify_change()

    def _tm_on_tap_on_start_changed(self) -> None:
        if self._tm_syncing or not self.controller.available:
            return
        self._cfg().tap_on_start = bool(self._tm_tap_on_start_var.get())
        self._tm_notify_change()

    def _tm_on_auto_focus_changed(self) -> None:
        if self._tm_syncing or not self.controller.available:
            return
        self.controller.settings.auto_focus_roblox_on_start = bool(
            self._tm_auto_focus_var.get()
        )
        self._tm_notify_change()

    def sync_from_config(self) -> None:
        """Sync all Treadmill panel widgets from persisted config and settings."""
        if not self.controller.available or not getattr(self, "_tm_built", False):
            return
        cfg = self._cfg()
        self._tm_syncing = True
        try:
            interval = clamp_interval_sec(cfg.interval_sec)
            self._tm_interval_var.set(str(interval))
            self._tm_preset_seg.set(cfg.preset_name())
            self._tm_double_tap_var.set(bool(cfg.double_tap_tab))
            self._tm_tap_on_start_var.set(bool(cfg.tap_on_start))
            self._tm_auto_focus_var.set(
                bool(self.controller.settings.auto_focus_roblox_on_start)
            )
        finally:
            self._tm_syncing = False


class TreadmillStatusGroup:
    """Live Status stats rows for Treadmill."""

    def __init__(self, parent: Any, ctx: PanelContext) -> None:
        self.ctx = ctx
        self.controller = ctx.controller
        self.frame = ctk.CTkFrame(parent, fg_color="transparent")
        make_stat_row = ctx.make_stat_row
        self.key_lbl = make_stat_row(self.frame, "Key", "TAB ×2")
        self.pulses_lbl = make_stat_row(self.frame, "TAB pulses", "0")
        self.next_pulse_lbl = make_stat_row(self.frame, "Next pulse", "—")
        self.last_pulse_lbl = make_stat_row(self.frame, "Last pulse", "—")

    def _key_text(self, double_tap_override: bool | None = None) -> str:
        if double_tap_override is not None:
            return "TAB ×2" if double_tap_override else "TAB"
        if self.controller.available:
            cfg = self.controller.get_feature_config("treadmill")
            if cfg is not None:
                return "TAB ×2" if bool(cfg.double_tap_tab) else "TAB"
        return "TAB ×2"

    def update_from_saved(self, saved_section: dict[str, Any]) -> None:
        pulses = int(saved_section.get("pulses", 0) or 0)
        last_pulse = str(saved_section.get("last_pulse_at") or "").strip() or "—"
        theme.set_cfg(self.key_lbl, text=self._key_text())
        theme.set_cfg(self.pulses_lbl, text=f"{pulses:,}")
        theme.set_cfg(self.next_pulse_lbl, text="—")
        theme.set_cfg(self.last_pulse_lbl, text=last_pulse)

    def update_from_status(
        self, st: Any, saved_section: dict[str, Any], *, running: bool
    ) -> None:
        if saved_section:
            pulses = int(saved_section.get("pulses", 0) or 0)
            last_pulse = str(saved_section.get("last_pulse_at") or "").strip()
        else:
            fstats = getattr(st, "feature_stats", None) or {}
            pulses = int(fstats.get("pulses", 0) or 0)
            last_pulse = str(fstats.get("last_pulse_at") or "").strip()

        flive = getattr(st, "feature_live", None) or {}
        dt_override = (
            bool(flive["double_tap_tab"])
            if running and "double_tap_tab" in flive
            else None
        )
        theme.set_cfg(self.key_lbl, text=self._key_text(dt_override))
        theme.set_cfg(self.pulses_lbl, text=f"{pulses:,}")
        theme.set_cfg(self.last_pulse_lbl, text=last_pulse or "—")

        if running and "next_in_sec" in flive:
            rem = max(0, int(flive["next_in_sec"] or 0))
            theme.set_cfg(
                self.next_pulse_lbl,
                text="Now" if rem == 0 else format_countdown(rem),
            )
        else:
            theme.set_cfg(self.next_pulse_lbl, text="—")

    def set_move_status(self, text: str) -> None:
        del text
