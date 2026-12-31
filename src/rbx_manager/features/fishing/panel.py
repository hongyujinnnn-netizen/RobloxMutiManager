"""Fishing config panel and Live Status group for FarmView."""

from __future__ import annotations

import tkinter as tk
from typing import Any

import customtkinter as ctk

from rbx_manager.ui.themes import base as theme
from rbx_manager.farm.base import PanelContext
from .config import FISHING_PRESETS
from .stats import CatchRecord
from .task import run_click_fast_test

_FISHING_RECENT_RENDER_LIMIT = 50


class FishingPanel:
    """Builds and manages the Fishing configuration cards."""

    def __init__(self, parent: Any, ctx: PanelContext) -> None:
        self.ctx = ctx
        self.app = ctx.app
        self.controller = ctx.controller
        self.font = ctx.font
        self.frame = ctk.CTkFrame(parent, fg_color="transparent")
        self.frame.grid_columnconfigure(0, weight=1)

        self._FISHING_PRESETS = FISHING_PRESETS
        self._fi_syncing = False
        self._fi_built = True
        self._fi_pick_after_id: str | None = None
        self._fi_pick_active: bool = False

        # Cancel any active Pick countdown cleanly if panel is destroyed
        def _on_panel_destroy(event: Any) -> None:
            if event.widget is self.frame:
                self._fi_cancel_pick()

        tk.Frame.bind(self.frame, "<Destroy>", _on_panel_destroy, add="+")

        # Card 1: Preset
        _, c1 = self._fi_make_card(self.frame)
        ctk.CTkLabel(
            c1,
            text="Preset",
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        ).pack(anchor="w", pady=(0, 8))

        preset_values = list(FISHING_PRESETS.keys()) + ["Custom"]
        self._fi_preset_var = tk.StringVar(value="Balanced")
        self._fi_preset_seg = ctk.CTkSegmentedButton(
            c1,
            values=preset_values,
            variable=self._fi_preset_var,
            command=self._fi_on_preset_selected,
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
        self._fi_preset_seg.pack(anchor="w")

        # Card 2: Timing
        _, c2 = self._fi_make_card(self.frame)
        ctk.CTkLabel(
            c2,
            text="Timing",
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        ).pack(anchor="w", pady=(0, 8))

        timing_grid = ctk.CTkFrame(c2, fg_color="transparent")
        timing_grid.pack(fill="x")
        timing_grid.grid_columnconfigure(0, weight=1)
        timing_grid.grid_columnconfigure(1, weight=1)

        # Hold to cast (s) 0.1..30.0 (step 0.1)
        hold_col = ctk.CTkFrame(timing_grid, fg_color="transparent")
        hold_col.grid(row=0, column=0, sticky="w", padx=(0, 10), pady=(0, 8))
        ctk.CTkLabel(
            hold_col,
            text="Hold to cast (s)",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))

        hold_spin = ctk.CTkFrame(hold_col, fg_color="transparent")
        hold_spin.pack(anchor="w")
        ctk.CTkButton(
            hold_spin,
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
            command=lambda: self._fi_step_hold(-0.1),
        ).pack(side="left")

        self._fi_hold_var = tk.StringVar(value="1.2")
        self._fi_hold_entry = self._fi_make_entry(
            hold_spin, self._fi_hold_var, width=52, justify="center"
        )
        self._fi_hold_entry.pack(side="left", padx=4)
        self._fi_bind_float_entry(
            self._fi_hold_entry,
            self._fi_hold_var,
            "hold_seconds",
            min_val=0.1,
            max_val=30.0,
            decimals=2,
            affects_preset=True,
        )

        ctk.CTkButton(
            hold_spin,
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
            command=lambda: self._fi_step_hold(0.1),
        ).pack(side="left")

        # Wait for "Click Fast!" (s) 1.0..120.0
        wait_col = ctk.CTkFrame(timing_grid, fg_color="transparent")
        wait_col.grid(row=0, column=1, sticky="w", pady=(0, 8))
        ctk.CTkLabel(
            wait_col,
            text='Wait for "Click Fast!" (s)',
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        self._fi_wait_var = tk.StringVar(value="15.0")
        self._fi_wait_entry = self._fi_make_entry(
            wait_col, self._fi_wait_var, width=90
        )
        self._fi_wait_entry.pack(anchor="w")
        self._fi_bind_float_entry(
            self._fi_wait_entry,
            self._fi_wait_var,
            "wait_timeout_seconds",
            min_val=1.0,
            max_val=120.0,
            decimals=1,
            affects_preset=True,
        )

        # Cooldown (s) 0.0..60.0
        cool_col = ctk.CTkFrame(timing_grid, fg_color="transparent")
        cool_col.grid(row=1, column=0, sticky="w", padx=(0, 10))
        ctk.CTkLabel(
            cool_col,
            text="Cooldown (s)",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        self._fi_cooldown_var = tk.StringVar(value="3.0")
        self._fi_cooldown_entry = self._fi_make_entry(
            cool_col, self._fi_cooldown_var, width=90
        )
        self._fi_cooldown_entry.pack(anchor="w")
        self._fi_bind_float_entry(
            self._fi_cooldown_entry,
            self._fi_cooldown_var,
            "cooldown_seconds",
            min_val=0.0,
            max_val=60.0,
            decimals=1,
            affects_preset=True,
        )

        # Card 3: Reel burst
        _, c3 = self._fi_make_card(self.frame)
        ctk.CTkLabel(
            c3,
            text="Reel burst",
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        ).pack(anchor="w", pady=(0, 8))

        reel_grid = ctk.CTkFrame(c3, fg_color="transparent")
        reel_grid.pack(fill="x")
        reel_grid.grid_columnconfigure(0, weight=1)
        reel_grid.grid_columnconfigure(1, weight=1)

        # Clicks per burst 1..100
        burst_col = ctk.CTkFrame(reel_grid, fg_color="transparent")
        burst_col.grid(row=0, column=0, sticky="w", padx=(0, 10))
        ctk.CTkLabel(
            burst_col,
            text="Clicks per burst",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))

        burst_spin = ctk.CTkFrame(burst_col, fg_color="transparent")
        burst_spin.pack(anchor="w")
        ctk.CTkButton(
            burst_spin,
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
            command=lambda: self._fi_step_clicks(-1),
        ).pack(side="left")

        self._fi_clicks_var = tk.StringVar(value="15")
        self._fi_clicks_entry = self._fi_make_entry(
            burst_spin, self._fi_clicks_var, width=48, justify="center"
        )
        self._fi_clicks_entry.pack(side="left", padx=4)
        self._fi_bind_int_entry(
            self._fi_clicks_entry,
            self._fi_clicks_var,
            "click_count",
            min_val=1,
            max_val=100,
            affects_preset=True,
        )

        ctk.CTkButton(
            burst_spin,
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
            command=lambda: self._fi_step_clicks(1),
        ).pack(side="left")

        # Click interval (ms) 15..1000
        interval_col = ctk.CTkFrame(reel_grid, fg_color="transparent")
        interval_col.grid(row=0, column=1, sticky="w")
        ctk.CTkLabel(
            interval_col,
            text="Click interval (ms)",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        self._fi_interval_var = tk.StringVar(value="80")
        self._fi_interval_entry = self._fi_make_entry(
            interval_col, self._fi_interval_var, width=90
        )
        self._fi_interval_entry.pack(anchor="w")
        self._fi_bind_int_entry(
            self._fi_interval_entry,
            self._fi_interval_var,
            "click_interval_ms",
            min_val=15,
            max_val=1000,
            affects_preset=True,
        )

        # Keep clicking while bar is visible
        self._fi_keep_clicking_var = tk.BooleanVar(value=True)
        self._fi_keep_clicking_cb = ctk.CTkCheckBox(
            c3,
            text="Keep clicking while bar is visible",
            variable=self._fi_keep_clicking_var,
            command=self._fi_on_keep_clicking_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        )
        self._fi_keep_clicking_cb.pack(anchor="w", pady=(10, 2))

        self._fi_keep_caption_lbl = ctk.CTkLabel(
            c3,
            text="Up to 4 bursts while the 'Click Fast!' bar stays visible",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
            justify="left",
        )
        self._fi_keep_caption_lbl.pack(fill="x", anchor="w", padx=(24, 0))
        c3.bind(
            "<Configure>",
            lambda e: self._fi_keep_caption_lbl.configure(
                wraplength=max(200, int(e.width) - 28)
            ),
            add="+",
        )

        # Card 4: Cast position
        _, c4 = self._fi_make_card(self.frame)
        ctk.CTkLabel(
            c4,
            text="Cast position",
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        ).pack(anchor="w", pady=(0, 2))

        self._fi_cast_note_lbl = ctk.CTkLabel(
            c4,
            text="Coordinates relative to the Roblox window client area.",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
            justify="left",
        )
        self._fi_cast_note_lbl.pack(fill="x", anchor="w", pady=(0, 8))
        c4.bind(
            "<Configure>",
            lambda e: self._fi_cast_note_lbl.configure(
                wraplength=max(220, int(e.width) - 4)
            ),
            add="+",
        )

        pos_grid = ctk.CTkFrame(c4, fg_color="transparent")
        pos_grid.pack(fill="x")
        pos_grid.grid_columnconfigure(0, weight=1)
        pos_grid.grid_columnconfigure(1, weight=1)

        x_col = ctk.CTkFrame(pos_grid, fg_color="transparent")
        x_col.grid(row=0, column=0, sticky="w", padx=(0, 10))
        ctk.CTkLabel(
            x_col,
            text="X",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        self._fi_cast_x_var = tk.StringVar(value="800")
        self._fi_cast_x_entry = self._fi_make_entry(
            x_col, self._fi_cast_x_var, width=96
        )
        self._fi_cast_x_entry.pack(anchor="w")
        self._fi_bind_int_entry(
            self._fi_cast_x_entry,
            self._fi_cast_x_var,
            "cast_x",
            min_val=0,
            max_val=10000,
            affects_preset=False,
        )

        y_col = ctk.CTkFrame(pos_grid, fg_color="transparent")
        y_col.grid(row=0, column=1, sticky="w")
        ctk.CTkLabel(
            y_col,
            text="Y",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        self._fi_cast_y_var = tk.StringVar(value="450")
        self._fi_cast_y_entry = self._fi_make_entry(
            y_col, self._fi_cast_y_var, width=96
        )
        self._fi_cast_y_entry.pack(anchor="w")
        self._fi_bind_int_entry(
            self._fi_cast_y_entry,
            self._fi_cast_y_var,
            "cast_y",
            min_val=0,
            max_val=10000,
            affects_preset=False,
        )

        pos_btns = ctk.CTkFrame(c4, fg_color="transparent")
        pos_btns.pack(fill="x", pady=(10, 0))

        self._fi_center_btn = ctk.CTkButton(
            pos_btns,
            text="Use window center",
            width=142,
            height=30,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.font, 12),
            command=self._fi_use_window_center,
        )
        self._fi_center_btn.pack(side="left", padx=(0, 8))

        self._fi_pick_btn = ctk.CTkButton(
            pos_btns,
            text="Pick (3s)",
            width=96,
            height=30,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.font, 12),
            command=self._fi_start_pick,
        )
        self._fi_pick_btn.pack(side="left")

        # Card 5: Test detection
        _, c5 = self._fi_make_card(self.frame)
        ctk.CTkLabel(
            c5,
            text="Test detection",
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        ).pack(anchor="w", pady=(0, 2))

        self._fi_test_desc_lbl = ctk.CTkLabel(
            c5,
            text="Take one screenshot and check whether the 'Click Fast!' bar is visible.",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
            justify="left",
        )
        self._fi_test_desc_lbl.pack(fill="x", anchor="w", pady=(0, 8))
        c5.bind(
            "<Configure>",
            lambda e: self._fi_test_desc_lbl.configure(
                wraplength=max(220, int(e.width) - 4)
            ),
            add="+",
        )

        self._fi_test_btn = ctk.CTkButton(
            c5,
            text='Test "Click Fast!" now',
            width=180,
            height=32,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.font, 12, "bold"),
            command=self._fi_on_test_click_fast,
        )
        self._fi_test_btn.pack(anchor="w")

        # Card 6: Shared collapsible Safety & Anti-AFK card
        self._fi_safety_card = self.ctx.build_safety_card(self.frame)

        self.sync_from_config()

    # ------------------------------------------------------------------
    # Fishing helpers (_fi_*)
    # ------------------------------------------------------------------

    def _fi_make_card(self, parent: tk.Misc) -> tuple[ctk.CTkFrame, ctk.CTkFrame]:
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

    def _fi_make_entry(
        self,
        parent: tk.Misc,
        textvariable: tk.StringVar,
        *,
        width: int = 90,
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

    @staticmethod
    def _fi_fmt_float(value: float, decimals: int = 1) -> str:
        rounded = round(float(value), decimals)
        if decimals == 2 and abs(rounded - round(rounded, 1)) < 1e-6:
            return f"{rounded:.1f}"
        return f"{rounded:.{decimals}f}"

    def _fi_notify_change(self) -> None:
        if self._fi_syncing:
            return
        self.ctx.on_config_changed()

    def _fi_preset_label(self, cfg: Any) -> str:
        for name, vals in self._FISHING_PRESETS.items():
            if (
                abs(float(cfg.hold_seconds) - float(vals["hold_seconds"])) < 0.005
                and abs(
                    float(cfg.wait_timeout_seconds)
                    - float(vals["wait_timeout_seconds"])
                )
                < 0.05
                and int(cfg.click_count) == int(vals["click_count"])
                and int(cfg.click_interval_ms) == int(vals["click_interval_ms"])
                and abs(float(cfg.cooldown_seconds) - float(vals["cooldown_seconds"]))
                < 0.05
            ):
                return name
        return "Custom"

    def _fi_sync_preset_seg(self) -> None:
        if not self.controller.available:
            return
        self._fi_preset_seg.set(self._fi_preset_label(self._cfg()))

    def _fi_on_preset_selected(self, choice: str) -> None:
        if self._fi_syncing or not self.controller.available:
            return
        preset = self._FISHING_PRESETS.get(choice)
        if preset is None:
            return
        cfg = self._cfg()
        cfg.hold_seconds = float(preset["hold_seconds"])
        cfg.wait_timeout_seconds = float(preset["wait_timeout_seconds"])
        cfg.click_count = int(preset["click_count"])
        cfg.click_interval_ms = int(preset["click_interval_ms"])
        cfg.cooldown_seconds = float(preset["cooldown_seconds"])

        self._fi_hold_var.set(self._fi_fmt_float(cfg.hold_seconds, 2))
        self._fi_wait_var.set(self._fi_fmt_float(cfg.wait_timeout_seconds, 1))
        self._fi_clicks_var.set(str(cfg.click_count))
        self._fi_interval_var.set(str(cfg.click_interval_ms))
        self._fi_cooldown_var.set(self._fi_fmt_float(cfg.cooldown_seconds, 1))
        self._fi_notify_change()

    def _fi_bind_int_entry(
        self,
        entry: ctk.CTkEntry,
        var: tk.StringVar,
        attr: str,
        *,
        min_val: int,
        max_val: int,
        affects_preset: bool,
    ) -> None:
        def _commit(_event: Any = None) -> None:
            if self._fi_syncing or not self.controller.available:
                return
            cfg = self._cfg()
            prev = int(getattr(cfg, attr))
            raw = var.get().strip()
            try:
                val = int(raw)
            except ValueError:
                var.set(str(prev))
                return
            val = max(min_val, min(max_val, val))
            var.set(str(val))
            if val != prev:
                setattr(cfg, attr, val)
                if attr in ("cast_x", "cast_y"):
                    win = self.controller.detect_window()
                    rect = getattr(win, "client_rect", None) if win is not None else None
                    if (
                        rect is not None
                        and rect.is_valid()
                        and int(cfg.cast_x) < int(rect.width)
                        and int(cfg.cast_y) < int(rect.height)
                    ):
                        cfg.cast_rx = round(int(cfg.cast_x) / max(1, int(rect.width) - 1), 4)
                        cfg.cast_ry = round(int(cfg.cast_y) / max(1, int(rect.height) - 1), 4)
                    else:
                        cfg.cast_rx = None
                        cfg.cast_ry = None
                if affects_preset:
                    self._fi_sync_preset_seg()
                self._fi_notify_change()

        entry.bind("<FocusOut>", _commit, add="+")
        entry.bind("<Return>", _commit, add="+")
        entry.bind("<KP_Enter>", _commit, add="+")

    def _fi_bind_float_entry(
        self,
        entry: ctk.CTkEntry,
        var: tk.StringVar,
        attr: str,
        *,
        min_val: float,
        max_val: float,
        decimals: int = 1,
        affects_preset: bool,
    ) -> None:
        def _commit(_event: Any = None) -> None:
            if self._fi_syncing or not self.controller.available:
                return
            cfg = self._cfg()
            prev = round(float(getattr(cfg, attr)), decimals)
            raw = var.get().strip()
            try:
                val = float(raw)
            except ValueError:
                var.set(self._fi_fmt_float(prev, decimals))
                return
            if val != val or val in (float("inf"), float("-inf")):
                var.set(self._fi_fmt_float(prev, decimals))
                return
            val = round(max(min_val, min(max_val, val)), decimals)
            var.set(self._fi_fmt_float(val, decimals))
            if val != prev:
                setattr(cfg, attr, val)
                if affects_preset:
                    self._fi_sync_preset_seg()
                self._fi_notify_change()

        entry.bind("<FocusOut>", _commit, add="+")
        entry.bind("<Return>", _commit, add="+")
        entry.bind("<KP_Enter>", _commit, add="+")

    def _fi_step_hold(self, delta: float) -> None:
        if not self.controller.available:
            return
        cfg = self._cfg()
        prev = round(float(cfg.hold_seconds), 2)
        new_val = round(max(0.1, min(30.0, prev + delta)), 2)
        cfg.hold_seconds = new_val
        self._fi_hold_var.set(self._fi_fmt_float(new_val, 2))
        if new_val != prev:
            self._fi_sync_preset_seg()
            self._fi_notify_change()

    def _fi_step_clicks(self, delta: int) -> None:
        if not self.controller.available:
            return
        cfg = self._cfg()
        prev = int(cfg.click_count)
        new_val = max(1, min(100, prev + delta))
        cfg.click_count = new_val
        self._fi_clicks_var.set(str(new_val))
        if new_val != prev:
            self._fi_sync_preset_seg()
            self._fi_notify_change()

    def _fi_on_keep_clicking_changed(self) -> None:
        if self._fi_syncing or not self.controller.available:
            return
        self._cfg().keep_clicking_while_visible = bool(
            self._fi_keep_clicking_var.get()
        )
        self._fi_notify_change()

    @staticmethod
    def _fi_compute_relative_pos(px: int, py: int, rect: Any) -> tuple[int, int]:
        max_x = max(0, int(rect.width) - 1)
        max_y = max(0, int(rect.height) - 1)
        rx = max(0, min(max_x, int(px) - int(rect.x)))
        ry = max(0, min(max_y, int(py) - int(rect.y)))
        return max(0, min(10000, rx)), max(0, min(10000, ry))

    @staticmethod
    def _fi_get_cursor_pos() -> tuple[int, int]:
        try:
            import win32api

            px, py = win32api.GetCursorPos()
            return int(px), int(py)
        except Exception:
            import ctypes

            class _POINT(ctypes.Structure):
                _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

            pt = _POINT()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
            return int(pt.x), int(pt.y)

    def _fi_use_window_center(self) -> None:
        if not self.controller.available:
            return
        win = self.controller.detect_window()
        rect = getattr(win, "client_rect", None) if win is not None else None
        if rect is None or not rect.is_valid():
            self.app.show_toast("No Roblox window detected.", kind="warn")
            return
        cx = max(0, min(10000, int(rect.width) // 2))
        cy = max(0, min(10000, int(rect.height) // 2))
        cfg = self._cfg()
        cfg.cast_x = cx
        cfg.cast_y = cy
        cfg.cast_rx = 0.5
        cfg.cast_ry = 0.5
        self._fi_cast_x_var.set(str(cx))
        self._fi_cast_y_var.set(str(cy))
        self._fi_notify_change()
        self.app.show_toast(f"Cast position set to window center ({cx}, {cy})", kind="ok")

    def _fi_cancel_pick(self) -> None:
        after_id = getattr(self, "_fi_pick_after_id", None)
        if after_id is not None:
            try:
                self.frame.after_cancel(after_id)
            except Exception:
                pass
            self._fi_pick_after_id = None
        self._fi_pick_active = False

    def _fi_start_pick(self) -> None:
        if not self.controller.available or self._fi_pick_active:
            return
        self._fi_pick_active = True
        self._fi_pick_btn.configure(state="disabled", text="Pick (3s)…")
        self._fi_pick_tick(3)

    def _fi_pick_tick(self, remaining: int) -> None:
        if not self._fi_pick_active:
            return
        try:
            if not self.frame.winfo_exists():
                self._fi_cancel_pick()
                return
        except Exception:
            self._fi_cancel_pick()
            return

        if remaining > 0:
            self._fi_pick_btn.configure(text=f"Pick ({remaining}s)…")
            self.app.show_toast(
                f"Move mouse to the cast spot… {remaining}", kind="info"
            )
            self._fi_pick_after_id = self.frame.after(
                1000, lambda r=remaining - 1: self._fi_pick_tick(r)
            )
        else:
            self._fi_pick_after_id = None
            self._fi_finish_pick()

    def _fi_finish_pick(self) -> None:
        self._fi_pick_active = False
        try:
            if self._fi_pick_btn.winfo_exists():
                self._fi_pick_btn.configure(state="normal", text="Pick (3s)")
        except Exception:
            pass

        if not self.controller.available:
            return

        try:
            px, py = self._fi_get_cursor_pos()
        except Exception:
            self.app.show_toast("Could not read cursor position.", kind="warn")
            return

        win = self.controller.detect_window()
        rect = getattr(win, "client_rect", None) if win is not None else None
        if rect is None or not rect.is_valid():
            self.app.show_toast(
                "No Roblox window detected — could not capture position.",
                kind="warn",
            )
            return

        rx, ry = self._fi_compute_relative_pos(px, py, rect)
        cfg = self._cfg()
        cfg.cast_x = rx
        cfg.cast_y = ry
        cfg.cast_rx = round(rx / max(1, int(rect.width) - 1), 4)
        cfg.cast_ry = round(ry / max(1, int(rect.height) - 1), 4)
        self._fi_cast_x_var.set(str(rx))
        self._fi_cast_y_var.set(str(ry))
        self._fi_notify_change()
        self.app.show_toast(f"Cast position set to ({rx}, {ry})", kind="ok")

    def _fi_on_test_click_fast(self) -> None:
        if not self.controller.available:
            return
        self._fi_test_btn.configure(state="disabled", text="Testing…")
        run_click_fast_test(self.controller.settings.scan_target, self.ctx.post_event)

    def sync_from_config(self) -> None:
        """Sync all Fishing panel widgets from `self._cfg()`."""
        if not self.controller.available or not getattr(self, "_fi_built", False):
            return
        cfg = self._cfg()
        self._fi_syncing = True
        try:
            self._fi_hold_var.set(self._fi_fmt_float(cfg.hold_seconds, 2))
            self._fi_wait_var.set(self._fi_fmt_float(cfg.wait_timeout_seconds, 1))
            self._fi_cooldown_var.set(self._fi_fmt_float(cfg.cooldown_seconds, 1))
            self._fi_clicks_var.set(str(int(cfg.click_count)))
            self._fi_interval_var.set(str(int(cfg.click_interval_ms)))
            self._fi_keep_clicking_var.set(bool(cfg.keep_clicking_while_visible))
            self._fi_cast_x_var.set(str(int(cfg.cast_x)))
            self._fi_cast_y_var.set(str(int(cfg.cast_y)))
            self._fi_preset_seg.set(self._fi_preset_label(cfg))
        finally:
            self._fi_syncing = False


    def _cfg(self) -> Any:
        return self.controller.get_feature_config("fishing")

    def on_event(self, event: str, payload: Any) -> None:
        if event != "test_result" or not self.controller.available:
            return
        found, metrics = payload
        test_btn = getattr(self, "_fi_test_btn", None)
        if test_btn is not None:
            try:
                if test_btn.winfo_exists():
                    test_btn.configure(state="normal", text='Test "Click Fast!" now')
            except Exception:
                pass
        if found:
            self.app.show_toast(f"Click Fast! detected ✓ ({metrics})", kind="ok")
        else:
            self.app.show_toast(f"Click Fast! not detected ({metrics})", kind="warn")


class FishingStatusGroup:
    """Live Status stats rows and caught-items history for Fishing."""

    def __init__(self, parent: Any, ctx: PanelContext) -> None:
        self.ctx = ctx
        self.app = ctx.app
        self.font = ctx.font
        self.frame = ctk.CTkFrame(parent, fg_color="transparent")
        make_stat_row = ctx.make_stat_row

        self.casts_lbl = make_stat_row(self.frame, "Casts", "0")
        self.catches_lbl = make_stat_row(self.frame, "Catches", "0", pady=(1, 0))

        ctk.CTkFrame(
            self.frame,
            height=1,
            fg_color=theme.BORDER,
            corner_radius=0,
        ).pack(fill="x", pady=(8, 6))

        fi_items_hdr = ctk.CTkFrame(self.frame, fg_color="transparent")
        fi_items_hdr.pack(fill="x", pady=(0, 4))
        ctk.CTkLabel(
            fi_items_hdr,
            text="CAUGHT ITEMS",
            height=14,
            font=(self.font, 10, "bold"),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(side="left")
        self.items_total_lbl = ctk.CTkLabel(
            fi_items_hdr,
            text="0 catches",
            height=14,
            font=(self.font, 10, "bold"),
            text_color=theme.TEXT_DIM,
            anchor="e",
        )
        self.items_total_lbl.pack(side="right")

        self.view_var = tk.StringVar(value="Recent")
        self.view_seg = ctk.CTkSegmentedButton(
            self.frame,
            values=["Recent", "Summary"],
            variable=self.view_var,
            command=self.on_view_changed,
            height=24,
            corner_radius=6,
            fg_color=theme.CARD_2,
            selected_color=theme.accent("primary"),
            selected_hover_color=theme.accent_hover("primary"),
            unselected_color=theme.CARD_2,
            unselected_hover_color=theme.HOVER,
            text_color=theme.TEXT,
            font=(self.font, 11, "bold"),
        )
        self.view_seg.pack(fill="x", pady=(0, 4))

        self.items_wrap = ctk.CTkFrame(
            self.frame,
            fg_color=theme.CARD_2,
            corner_radius=8,
            border_width=1,
            border_color=theme.BORDER,
        )
        self.items_wrap.pack(fill="x", pady=(2, 0))
        self.items_scroll = ctk.CTkScrollableFrame(
            self.items_wrap,
            height=200,
            fg_color="transparent",
            corner_radius=6,
            scrollbar_button_color=theme.BORDER,
            scrollbar_button_hover_color=theme.TEXT_DIM,
        )
        self.items_scroll.pack(fill="both", expand=True, padx=2, pady=2)
        theme.enable_smooth_scroll(self.items_scroll, px_per_detent=44)

        self._history_snapshot: Any = None
        self._last_history: list[tuple[str, str, int]] = []
        self._last_items: dict[str, int] = {}
        self._last_total_catches: int = 0
        self._last_stop_reason: str = ""
        self.render_items([], {}, total_catches=0)

    def reset_view_cache(self) -> None:
        self._history_snapshot = None

    def set_move_status(self, text: str) -> None:
        del text
        return None

    def on_view_changed(self, _value: str) -> None:
        self.render_items(
            self._last_history,
            self._last_items,
            total_catches=self._last_total_catches,
            force=True,
        )

    @staticmethod
    def _normalize_history(raw_history: Any) -> list[tuple[str, str, int]]:
        entries: list[tuple[str, str, int]] = []
        if isinstance(raw_history, (list, tuple)):
            for entry in raw_history:
                rec = CatchRecord.from_raw(entry)
                if rec is not None:
                    entries.append(rec.to_tuple())
        return entries

    def _apply_counts(self, casts: int, catches: int) -> None:
        theme.set_cfg(self.casts_lbl, text=f"{casts:,}")
        if casts > 0:
            pct = round((catches / casts) * 100)
            catches_txt = f"{catches:,}  ({pct}%)"
        else:
            catches_txt = f"{catches:,}"
        theme.set_cfg(self.catches_lbl, text=catches_txt)

    def update_from_saved(self, saved_section: dict[str, Any]) -> None:
        casts = int(saved_section.get("casts", 0) or 0)
        catches = int(saved_section.get("catches", 0) or 0)
        self._apply_counts(casts, catches)
        self.render_items(
            self._normalize_history(saved_section.get("history")),
            saved_section.get("items_total"),
            total_catches=catches,
        )

    def update_from_status(
        self, st: Any, saved_section: dict[str, Any], *, running: bool
    ) -> None:
        fstats = getattr(st, "feature_stats", None) or {}
        if saved_section:
            casts = int(saved_section.get("casts", 0) or 0)
            catches = int(saved_section.get("catches", 0) or 0)
            hist = self._normalize_history(saved_section.get("history"))
            items = saved_section.get("items_total")
        else:
            casts = int(fstats.get("casts", 0) or 0)
            catches = int(fstats.get("catches", 0) or 0)
            hist = self._normalize_history(fstats.get("history"))
            items = fstats.get("items_total")

        self._apply_counts(casts, catches)
        self.render_items(hist, items, total_catches=catches)

        stop_reason = str(
            fstats.get("last_stop_reason") or saved_section.get("last_stop_reason") or ""
        ).strip()
        if running:
            self._last_stop_reason = ""
        elif stop_reason and stop_reason != self._last_stop_reason:
            self._last_stop_reason = stop_reason
            if hasattr(self.app, "show_toast"):
                self.app.show_toast(
                    f"Fishing stopped: {stop_reason}", kind="warn", duration_ms=6000
                )

    def render_items(
        self,
        history: list[tuple[str, str, int]] | None,
        items_total: dict[str, int] | None = None,
        *,
        total_catches: int | None = None,
        force: bool = False,
    ) -> None:
        """Render Caught Items in `Recent` (capped to latest 50 rows) or `Summary` (totals per item)."""
        entries = self._normalize_history(history)
        clean_items: dict[str, int] = {}
        if isinstance(items_total, dict):
            for k, v in items_total.items():
                name = str(k or "").strip()
                if not name:
                    continue
                try:
                    clean_items[name] = max(0, int(v))
                except (TypeError, ValueError):
                    pass

        self._last_history = entries
        self._last_items = clean_items
        eff_catches = (
            max(0, int(total_catches))
            if total_catches is not None
            else len(entries)
        )
        self._last_total_catches = eff_catches

        mode = self.view_var.get()
        if mode == "Summary":
            sorted_items = sorted(clean_items.items(), key=lambda kv: (-kv[1], kv[0].lower()))
            snapshot: Any = ("Summary", tuple(sorted_items))
        else:
            visible_entries = entries[-_FISHING_RECENT_RENDER_LIMIT:]
            snapshot = ("Recent", eff_catches, len(entries), tuple(visible_entries))

        if not force and snapshot == self._history_snapshot:
            return
        self._history_snapshot = snapshot

        box = self.items_scroll
        for child in box.winfo_children():
            child.destroy()

        if mode == "Summary":
            item_types = len(clean_items)
            theme.set_cfg(
                self.items_total_lbl,
                text=f"{item_types:,} {'item' if item_types == 1 else 'items'}",
                text_color=theme.TEXT if item_types > 0 else theme.TEXT_DIM,
            )
            if not clean_items:
                ctk.CTkLabel(
                    box,
                    text="No items recorded yet",
                    height=18,
                    font=(self.font, 11),
                    text_color=theme.TEXT_DIM,
                    anchor="w",
                ).pack(fill="x", padx=8, pady=6)
                return

            sorted_items = sorted(clean_items.items(), key=lambda kv: (-kv[1], kv[0].lower()))
            for idx, (name, qty) in enumerate(sorted_items):
                row = ctk.CTkFrame(
                    box,
                    height=22,
                    fg_color=theme.HOVER if idx == 0 else "transparent",
                    corner_radius=5,
                )
                row.pack(fill="x", padx=2, pady=1)

                display_name = name if len(name) <= 22 else (name[:21] + "…")
                ctk.CTkLabel(
                    row,
                    text=display_name,
                    height=18,
                    font=(self.font, 11, "bold" if idx == 0 else "normal"),
                    text_color=theme.TEXT,
                    anchor="w",
                ).pack(side="left", fill="x", expand=True, padx=(6, 4))

                ctk.CTkLabel(
                    row,
                    text=f"{qty:,}x",
                    height=18,
                    font=("Consolas", 11, "bold"),
                    text_color=theme.CHIP_RUN_FG if idx == 0 else theme.BLUE_FG,
                    anchor="e",
                ).pack(side="right", padx=(4, 6))
        else:
            count = max(eff_catches, len(entries))
            theme.set_cfg(
                self.items_total_lbl,
                text=f"{count:,} {'catch' if count == 1 else 'catches'}",
                text_color=theme.TEXT if count > 0 else theme.TEXT_DIM,
            )
            if not entries:
                ctk.CTkLabel(
                    box,
                    text="No catches yet",
                    height=18,
                    font=(self.font, 11),
                    text_color=theme.TEXT_DIM,
                    anchor="w",
                ).pack(fill="x", padx=8, pady=6)
                return

            visible = entries[-_FISHING_RECENT_RENDER_LIMIT:]
            total_n = max(eff_catches, len(entries))
            for rev_idx, (ts_txt, name, qty) in enumerate(reversed(visible)):
                catch_num = max(1, total_n - rev_idx)
                is_newest = rev_idx == 0
                row = ctk.CTkFrame(
                    box,
                    height=20,
                    fg_color=theme.HOVER if is_newest else "transparent",
                    corner_radius=5,
                )
                row.pack(fill="x", padx=2, pady=1)

                ctk.CTkLabel(
                    row,
                    text=f"#{catch_num}",
                    width=30,
                    height=18,
                    font=("Consolas", 10, "bold"),
                    text_color=theme.CHIP_RUN_FG if is_newest else theme.TEXT_DIM,
                    anchor="w",
                ).pack(side="left", padx=(4, 2))

                label_txt = f"{qty}x {name}" if qty > 0 else name
                if len(label_txt) > 19:
                    label_txt = label_txt[:18] + "…"
                ctk.CTkLabel(
                    row,
                    text=label_txt,
                    height=18,
                    font=(self.font, 11, "bold" if is_newest else "normal"),
                    text_color=theme.TEXT if qty > 0 else theme.TEXT_DIM,
                    anchor="w",
                ).pack(side="left", fill="x", expand=True)

                if ts_txt:
                    ctk.CTkLabel(
                        row,
                        text=ts_txt,
                        height=18,
                        font=("Consolas", 10),
                        text_color=theme.TEXT_DIM,
                        anchor="e",
                    ).pack(side="right", padx=(4, 4))

            if len(entries) > _FISHING_RECENT_RENDER_LIMIT:
                ctk.CTkLabel(
                    box,
                    text=f"Showing latest {_FISHING_RECENT_RENDER_LIMIT} of {len(entries):,} saved",
                    height=18,
                    font=(self.font, 10),
                    text_color=theme.TEXT_DIM,
                    anchor="center",
                ).pack(fill="x", padx=6, pady=(4, 2))

        try:
            canvas = getattr(box, "_parent_canvas", None)
            if canvas is not None:
                canvas.yview_moveto(0.0)
        except Exception:
            pass
