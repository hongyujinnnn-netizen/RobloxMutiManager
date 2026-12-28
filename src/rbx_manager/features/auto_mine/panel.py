"""Auto Mine config panel and Live Status group for FarmView."""

from __future__ import annotations

import tkinter as tk
from typing import Any

import customtkinter as ctk

from rbx_manager.ui.themes import base as theme
from rbx_manager.farm.base import PanelContext
from .config import AUTO_MINE_WAIT_PRESETS
from .task import run_elevator_detection_test, run_ore_detection_test


class AutoMinePanel:
    """Builds and manages the Auto Mine configuration cards."""

    def __init__(self, parent: Any, ctx: PanelContext) -> None:
        self.ctx = ctx
        self.app = ctx.app
        self.controller = ctx.controller
        self.font = ctx.font
        self.frame = ctk.CTkFrame(parent, fg_color="transparent")
        self.frame.grid_columnconfigure(0, weight=1)

        self._AUTO_MINE_WAIT_PRESETS = AUTO_MINE_WAIT_PRESETS
        self._am_syncing = False
        self._am_built = True

        make_card = ctx.make_card
        make_entry = ctx.make_entry

        # Card 1: Ore Wait
        _, c1 = make_card(self.frame)
        ctk.CTkLabel(
            c1,
            text="Ore wait",
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        ).pack(anchor="w", pady=(0, 2))

        am_desc = ctk.CTkLabel(
            c1,
            text="Moves closer to the nearest ore and waits while your character auto-mines it.",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
            justify="left",
        )
        am_desc.pack(fill="x", anchor="w", pady=(0, 10))
        c1.bind(
            "<Configure>",
            lambda e, lbl=am_desc: lbl.configure(wraplength=max(220, int(e.width) - 4)),
            add="+",
        )

        preset_values = list(AUTO_MINE_WAIT_PRESETS.keys()) + ["Custom"]
        self._am_wait_preset_var = tk.StringVar(value="2.5s")
        self._am_wait_preset_seg = ctk.CTkSegmentedButton(
            c1,
            values=preset_values,
            variable=self._am_wait_preset_var,
            command=self._am_on_wait_preset,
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
        self._am_wait_preset_seg.pack(anchor="w", pady=(0, 10))

        wait_row = ctk.CTkFrame(c1, fg_color="transparent")
        wait_row.pack(fill="x", pady=(0, 8))
        ctk.CTkLabel(
            wait_row,
            text="Wait near ore (s)",
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
        ).pack(side="left", padx=(0, 10))

        spin_row = ctk.CTkFrame(wait_row, fg_color="transparent")
        spin_row.pack(side="left")
        ctk.CTkButton(
            spin_row,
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
            command=lambda: self._am_step_wait(-0.5),
        ).pack(side="left")

        self._am_wait_var = tk.StringVar(value="2.5")
        self._am_wait_entry = make_entry(
            spin_row, self._am_wait_var, width=58, justify="center"
        )
        self._am_wait_entry.pack(side="left", padx=4)
        self._am_bind_float_entry(
            self._am_wait_entry,
            self._am_wait_var,
            "mine_wait_sec",
            min_val=0.0,
            max_val=15.0,
            decimals=1,
            affects_preset=True,
        )

        ctk.CTkButton(
            spin_row,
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
            command=lambda: self._am_step_wait(0.5),
        ).pack(side="left")

        self._am_early_leave_var = tk.BooleanVar(value=False)
        self._am_early_leave_cb = ctk.CTkCheckBox(
            c1,
            text="Move on early if ore disappears",
            variable=self._am_early_leave_var,
            command=self._am_on_early_leave_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        )
        self._am_early_leave_cb.pack(anchor="w")

        # Card 2: Auto Elevator & Depths Ladders
        _, c_elv = make_card(self.frame)
        ctk.CTkLabel(
            c_elv,
            text="Auto Elevator & Ladders",
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        ).pack(anchor="w", pady=(0, 2))

        elv_desc = ctk.CTkLabel(
            c_elv,
            text=(
                "Watches the 30-min Elevator countdown. When remaining time drops below lead time, "
                "finds the Elevator, waits until open, rides down, and presses E on hidden Depths ladders."
            ),
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
            justify="left",
        )
        elv_desc.pack(fill="x", anchor="w", pady=(0, 8))
        c_elv.bind(
            "<Configure>",
            lambda e, lbl=elv_desc: lbl.configure(wraplength=max(220, int(e.width) - 4)),
            add="+",
        )

        self._am_auto_elv_var = tk.BooleanVar(value=True)
        self._am_auto_elv_cb = ctk.CTkCheckBox(
            c_elv,
            text="Enable Auto Elevator",
            variable=self._am_auto_elv_var,
            command=self._am_on_auto_elevator_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        )
        self._am_auto_elv_cb.pack(anchor="w", pady=(0, 8))

        self._am_skip_surf_var = tk.BooleanVar(value=False)
        self._am_skip_surf_cb = ctk.CTkCheckBox(
            c_elv,
            text="Skip surface mining (wait until under lead time)",
            variable=self._am_skip_surf_var,
            command=self._am_on_skip_surface_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        )
        self._am_skip_surf_cb.pack(anchor="w", pady=(0, 8))

        lead_row = ctk.CTkFrame(c_elv, fg_color="transparent")
        lead_row.pack(fill="x", pady=(0, 8))
        ctk.CTkLabel(
            lead_row,
            text="Find elevator under (min)",
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
        ).pack(side="left", padx=(0, 10))

        lead_spin = ctk.CTkFrame(lead_row, fg_color="transparent")
        lead_spin.pack(side="left")
        ctk.CTkButton(
            lead_spin,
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
            command=lambda: self._am_step_lead_min(-0.5),
        ).pack(side="left")

        self._am_lead_min_var = tk.StringVar(value="5.0")
        self._am_lead_min_entry = make_entry(
            lead_spin, self._am_lead_min_var, width=58, justify="center"
        )
        self._am_lead_min_entry.pack(side="left", padx=4)
        self._am_bind_float_entry(
            self._am_lead_min_entry,
            self._am_lead_min_var,
            "elevator_lead_min",
            min_val=0.5,
            max_val=15.0,
            decimals=1,
            affects_preset=False,
        )

        ctk.CTkButton(
            lead_spin,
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
            command=lambda: self._am_step_lead_min(0.5),
        ).pack(side="left")

        self._am_auto_ladder_var = tk.BooleanVar(value=True)
        self._am_auto_ladder_cb = ctk.CTkCheckBox(
            c_elv,
            text="Auto climb hidden ladders (press E)",
            variable=self._am_auto_ladder_var,
            command=self._am_on_auto_ladder_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        )
        self._am_auto_ladder_cb.pack(anchor="w")

        # Card 3: Smart Camera & Movement
        _, c2 = make_card(self.frame)
        ctk.CTkLabel(
            c2,
            text="Movement & Smart Camera",
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        ).pack(anchor="w", pady=(0, 8))

        self._am_smart_cam_var = tk.BooleanVar(value=True)
        self._am_smart_cam_cb = ctk.CTkCheckBox(
            c2,
            text="Smart camera",
            variable=self._am_smart_cam_var,
            command=self._am_on_smart_camera_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        )
        self._am_smart_cam_cb.pack(anchor="w", pady=(0, 2))

        cam_hint = ctk.CTkLabel(
            c2,
            text="Sets bird's-eye overview on start, centers distant ores, and sweeps camera when searching.",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
            justify="left",
        )
        cam_hint.pack(fill="x", anchor="w", pady=(0, 10))
        c2.bind(
            "<Configure>",
            lambda e, lbl=cam_hint: lbl.configure(wraplength=max(220, int(e.width) - 4)),
            add="+",
        )

        mv_grid = ctk.CTkFrame(c2, fg_color="transparent")
        mv_grid.pack(fill="x")
        mv_grid.grid_columnconfigure(0, weight=1)
        mv_grid.grid_columnconfigure(1, weight=1)
        mv_grid.grid_columnconfigure(2, weight=1)

        # Row 0: Step (ms), Pause (ms), Near distance
        step_col = ctk.CTkFrame(mv_grid, fg_color="transparent")
        step_col.grid(row=0, column=0, sticky="w", padx=(0, 8), pady=(0, 8))
        ctk.CTkLabel(
            step_col,
            text="Step (ms)",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        self._am_step_var = tk.StringVar(value="320")
        self._am_step_entry = make_entry(step_col, self._am_step_var, width=82)
        self._am_step_entry.pack(anchor="w")
        self._am_bind_int_entry(
            self._am_step_entry, self._am_step_var, "move_step_ms", min_val=120, max_val=2000
        )

        pause_col = ctk.CTkFrame(mv_grid, fg_color="transparent")
        pause_col.grid(row=0, column=1, sticky="w", padx=(0, 8), pady=(0, 8))
        ctk.CTkLabel(
            pause_col,
            text="Pause (ms)",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        self._am_pause_var = tk.StringVar(value="250")
        self._am_pause_entry = make_entry(pause_col, self._am_pause_var, width=82)
        self._am_pause_entry.pack(anchor="w")
        self._am_bind_int_entry(
            self._am_pause_entry, self._am_pause_var, "move_pause_ms", min_val=0, max_val=5000
        )

        rad_col = ctk.CTkFrame(mv_grid, fg_color="transparent")
        rad_col.grid(row=0, column=2, sticky="w", pady=(0, 8))
        ctk.CTkLabel(
            rad_col,
            text="Near distance",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        self._am_radius_var = tk.StringVar(value="0.09")
        self._am_radius_entry = make_entry(rad_col, self._am_radius_var, width=82)
        self._am_radius_entry.pack(anchor="w")
        self._am_bind_float_entry(
            self._am_radius_entry,
            self._am_radius_var,
            "mine_radius",
            min_val=0.05,
            max_val=0.25,
            decimals=2,
            affects_preset=False,
        )

        # Row 1: Wall stuck timeout (s), Wall escape hold (ms)
        stuck_col = ctk.CTkFrame(mv_grid, fg_color="transparent")
        stuck_col.grid(row=1, column=0, sticky="w", padx=(0, 8))
        ctk.CTkLabel(
            stuck_col,
            text="Wall stuck (s)",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        self._am_stuck_var = tk.StringVar(value="4.0")
        self._am_stuck_entry = make_entry(stuck_col, self._am_stuck_var, width=82)
        self._am_stuck_entry.pack(anchor="w")
        self._am_bind_float_entry(
            self._am_stuck_entry,
            self._am_stuck_var,
            "wall_stuck_timeout_sec",
            min_val=1.0,
            max_val=30.0,
            decimals=1,
            affects_preset=False,
        )

        esc_col = ctk.CTkFrame(mv_grid, fg_color="transparent")
        esc_col.grid(row=1, column=1, sticky="w", padx=(0, 8))
        ctk.CTkLabel(
            esc_col,
            text="Wall escape (ms)",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        self._am_escape_var = tk.StringVar(value="900")
        self._am_escape_entry = make_entry(esc_col, self._am_escape_var, width=82)
        self._am_escape_entry.pack(anchor="w")
        self._am_bind_int_entry(
            self._am_escape_entry, self._am_escape_var, "wall_escape_hold_ms", min_val=500, max_val=5000
        )

        # Card 3: Test detection
        _, c3 = make_card(self.frame)
        ctk.CTkLabel(
            c3,
            text="Test detection",
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        ).pack(anchor="w", pady=(0, 2))

        am_test_desc = ctk.CTkLabel(
            c3,
            text="Take one screenshot and check visible ores, Elevator HUD/sign, hidden ladders, and [E] prompt.",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
            justify="left",
        )
        am_test_desc.pack(fill="x", anchor="w", pady=(0, 8))
        c3.bind(
            "<Configure>",
            lambda e, lbl=am_test_desc: lbl.configure(wraplength=max(220, int(e.width) - 4)),
            add="+",
        )

        test_btn_row = ctk.CTkFrame(c3, fg_color="transparent")
        test_btn_row.pack(fill="x", anchor="w")

        self._am_test_btn = ctk.CTkButton(
            test_btn_row,
            text="Test ore detection now",
            width=180,
            height=32,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.font, 12, "bold"),
            command=self._am_on_test_ores,
        )
        self._am_test_btn.pack(side="left", padx=(0, 8))

        self._am_test_elv_btn = ctk.CTkButton(
            test_btn_row,
            text="Test find Elevator",
            width=155,
            height=32,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.font, 12, "bold"),
            command=self._am_on_test_elevator,
        )
        self._am_test_elv_btn.pack(side="left")

        # Card 4: Shared collapsible Safety & Anti-AFK card
        if ctx.build_safety_card is not None:
            self._am_safety_card = ctx.build_safety_card(self.frame)

        self.sync_from_config()

    def _cfg(self) -> Any:
        return self.controller.get_feature_config("auto_mine")

    def _am_notify_change(self) -> None:
        if self._am_syncing:
            return
        self.ctx.on_config_changed()

    def _am_wait_preset_label(self, wait_sec: float) -> str:
        for name, val in self._AUTO_MINE_WAIT_PRESETS.items():
            if abs(float(wait_sec) - float(val)) < 0.05:
                return name
        return "Custom"

    def _am_on_wait_preset(self, choice: str) -> None:
        if self._am_syncing or not self.controller.available:
            return
        val = self._AUTO_MINE_WAIT_PRESETS.get(choice)
        if val is None:
            return
        cfg = self._cfg()
        cfg.mine_wait_sec = float(val)
        self._am_wait_var.set(f"{cfg.mine_wait_sec:.1f}")
        self._am_notify_change()

    def _am_step_wait(self, delta: float) -> None:
        if not self.controller.available:
            return
        cfg = self._cfg()
        prev = round(float(cfg.mine_wait_sec), 1)
        new_val = round(max(0.0, min(15.0, prev + delta)), 1)
        cfg.mine_wait_sec = new_val
        self._am_wait_var.set(f"{new_val:.1f}")
        self._am_wait_preset_seg.set(self._am_wait_preset_label(new_val))
        if new_val != prev:
            self._am_notify_change()

    def _am_on_early_leave_changed(self) -> None:
        if self._am_syncing or not self.controller.available:
            return
        self._cfg().early_leave_on_break = bool(self._am_early_leave_var.get())
        self._am_notify_change()

    def _am_on_smart_camera_changed(self) -> None:
        if self._am_syncing or not self.controller.available:
            return
        self._cfg().smart_camera = bool(self._am_smart_cam_var.get())
        self._am_notify_change()

    def _am_on_auto_elevator_changed(self) -> None:
        if self._am_syncing or not self.controller.available:
            return
        self._cfg().auto_elevator = bool(self._am_auto_elv_var.get())
        self._am_notify_change()

    def _am_on_skip_surface_changed(self) -> None:
        if self._am_syncing or not self.controller.available:
            return
        self._cfg().elevator_skip_surface_mining = bool(self._am_skip_surf_var.get())
        self._am_notify_change()

    def _am_step_lead_min(self, delta: float) -> None:
        if not self.controller.available:
            return
        cfg = self._cfg()
        prev = round(float(cfg.elevator_lead_min), 1)
        new_val = round(max(0.5, min(15.0, prev + delta)), 1)
        cfg.elevator_lead_min = new_val
        self._am_lead_min_var.set(f"{new_val:.1f}")
        if new_val != prev:
            self._am_notify_change()

    def _am_on_auto_ladder_changed(self) -> None:
        if self._am_syncing or not self.controller.available:
            return
        self._cfg().auto_ladder = bool(self._am_auto_ladder_var.get())
        self._am_notify_change()

    def _am_on_test_ores(self) -> None:
        if not self.controller.available:
            return
        self._am_test_btn.configure(state="disabled", text="Testing…")
        run_ore_detection_test(self.controller.settings.scan_target, self.ctx.post_event)

    def _am_on_test_elevator(self) -> None:
        if not self.controller.available:
            return
        self._am_test_elv_btn.configure(state="disabled", text="Testing…")
        run_elevator_detection_test(self.controller.settings.scan_target, self.ctx.post_event)

    def _am_bind_int_entry(
        self,
        entry: ctk.CTkEntry,
        var: tk.StringVar,
        attr: str,
        *,
        min_val: int,
        max_val: int,
    ) -> None:
        def _commit(_event: Any = None) -> None:
            if self._am_syncing or not self.controller.available:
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
                self._am_notify_change()

        entry.bind("<FocusOut>", _commit, add="+")
        entry.bind("<Return>", _commit, add="+")
        entry.bind("<KP_Enter>", _commit, add="+")

    def _am_bind_float_entry(
        self,
        entry: ctk.CTkEntry,
        var: tk.StringVar,
        attr: str,
        *,
        min_val: float,
        max_val: float,
        decimals: int = 1,
        affects_preset: bool = False,
    ) -> None:
        def _commit(_event: Any = None) -> None:
            if self._am_syncing or not self.controller.available:
                return
            cfg = self._cfg()
            prev = round(float(getattr(cfg, attr)), decimals)
            raw = var.get().strip()
            try:
                val = float(raw)
            except ValueError:
                var.set(f"{prev:.{decimals}f}")
                return
            if val != val or val in (float("inf"), float("-inf")):
                var.set(f"{prev:.{decimals}f}")
                return
            val = round(max(min_val, min(max_val, val)), decimals)
            var.set(f"{val:.{decimals}f}")
            if val != prev:
                setattr(cfg, attr, val)
                if affects_preset:
                    self._am_wait_preset_seg.set(self._am_wait_preset_label(val))
                self._am_notify_change()

        entry.bind("<FocusOut>", _commit, add="+")
        entry.bind("<Return>", _commit, add="+")
        entry.bind("<KP_Enter>", _commit, add="+")

    def sync_from_config(self) -> None:
        """Sync all Auto Mine panel widgets from config."""
        if not self.controller.available or not getattr(self, "_am_built", False):
            return
        cfg = self._cfg()
        self._am_syncing = True
        try:
            self._am_wait_var.set(f"{float(cfg.mine_wait_sec):.1f}")
            self._am_wait_preset_seg.set(self._am_wait_preset_label(cfg.mine_wait_sec))
            self._am_early_leave_var.set(bool(cfg.early_leave_on_break))
            self._am_auto_elv_var.set(bool(cfg.auto_elevator))
            self._am_skip_surf_var.set(bool(cfg.elevator_skip_surface_mining))
            self._am_lead_min_var.set(f"{float(cfg.elevator_lead_min):.1f}")
            self._am_auto_ladder_var.set(bool(cfg.auto_ladder))
            self._am_smart_cam_var.set(bool(cfg.smart_camera))
            self._am_step_var.set(str(int(cfg.move_step_ms)))
            self._am_pause_var.set(str(int(cfg.move_pause_ms)))
            self._am_radius_var.set(f"{float(cfg.mine_radius):.2f}")
            self._am_stuck_var.set(f"{float(cfg.wall_stuck_timeout_sec):.1f}")
            self._am_escape_var.set(str(int(cfg.wall_escape_hold_ms)))
        finally:
            self._am_syncing = False

    def on_event(self, event: str, payload: Any) -> None:
        if not self.controller.available:
            return
        if event == "test_result":
            found, metrics = payload
            test_btn = getattr(self, "_am_test_btn", None)
            if test_btn is not None:
                try:
                    if test_btn.winfo_exists():
                        test_btn.configure(state="normal", text="Test ore detection now")
                except Exception:
                    pass
            if found:
                self.app.show_toast(f"Ores detected ✓ ({metrics})", kind="ok")
            else:
                self.app.show_toast(f"No ores detected ({metrics})", kind="warn")
            return
        if event == "elevator_test_result":
            found, metrics = payload
            elv_btn = getattr(self, "_am_test_elv_btn", None)
            if elv_btn is not None:
                try:
                    if elv_btn.winfo_exists():
                        elv_btn.configure(state="normal", text="Test find Elevator")
                except Exception:
                    pass
            if found:
                self.app.show_toast(f"Elevator found ✓ ({metrics})", kind="ok")
            else:
                self.app.show_toast(f"Elevator not found ({metrics})", kind="warn")


class AutoMineStatusGroup:
    """Live Status stats rows for Auto Mine."""

    def __init__(self, parent: Any, ctx: PanelContext) -> None:
        self.frame = ctk.CTkFrame(parent, fg_color="transparent")
        make_stat_row = ctx.make_stat_row
        self.ores_mined_lbl = make_stat_row(self.frame, "Ores mined", "0")
        self.ores_vis_lbl = make_stat_row(self.frame, "Ores visible", "0")
        self.elevator_hud_lbl = make_stat_row(self.frame, "Elevator", "—")
        self.rides_ladders_lbl = make_stat_row(self.frame, "Rides / Ladders", "0 / 0")
        am_act_row = ctk.CTkFrame(self.frame, fg_color="transparent")
        am_act_row.pack(fill="x", pady=(1, 0))
        ctk.CTkLabel(
            am_act_row,
            text="Action",
            height=17,
            font=(ctx.font, 12),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(side="left", anchor="n")
        self.action_lbl = ctk.CTkLabel(
            am_act_row,
            text="—",
            height=17,
            font=(ctx.font, 12, "bold"),
            text_color=theme.TEXT_DIM,
            wraplength=175,
            justify="right",
            anchor="e",
        )
        self.action_lbl.pack(side="right", fill="x", expand=True, padx=(8, 0))

    def update_from_saved(self, saved_section: dict[str, Any]) -> None:
        ores_mined = int(saved_section.get("ores_mined", 0) or 0)
        rides = int(saved_section.get("elevators_ridden", 0) or 0)
        ladders = int(saved_section.get("ladders_climbed", 0) or 0)
        theme.set_cfg(self.ores_mined_lbl, text=f"{ores_mined:,}")
        theme.set_cfg(self.ores_vis_lbl, text="0")
        theme.set_cfg(self.elevator_hud_lbl, text="—")
        theme.set_cfg(self.rides_ladders_lbl, text=f"{rides:,} / {ladders:,}")

    def update_from_status(
        self, st: Any, saved_section: dict[str, Any], *, running: bool
    ) -> None:
        fstats = getattr(st, "feature_stats", None) or {}
        if saved_section:
            ores_mined = int(saved_section.get("ores_mined", 0) or 0)
            rides = int(saved_section.get("elevators_ridden", 0) or 0)
            ladders = int(saved_section.get("ladders_climbed", 0) or 0)
        else:
            ores_mined = int(fstats.get("ores_mined", 0) or 0)
            rides = int(fstats.get("elevators_ridden", 0) or 0)
            ladders = int(fstats.get("ladders_climbed", 0) or 0)
        flive = getattr(st, "feature_live", None) or {}
        ores_vis = int(flive.get("ores_detected", 0) or 0) if running else 0
        hud_txt = str(flive.get("elevator_hud") or "—") if running else "—"
        theme.set_cfg(self.ores_mined_lbl, text=f"{ores_mined:,}")
        theme.set_cfg(self.ores_vis_lbl, text=f"{ores_vis:,}")
        theme.set_cfg(self.elevator_hud_lbl, text=hud_txt)
        theme.set_cfg(self.rides_ladders_lbl, text=f"{rides:,} / {ladders:,}")

    def set_move_status(self, text: str) -> None:
        clean = (text or "").strip()
        if clean:
            theme.set_cfg(self.action_lbl, text=clean, text_color=theme.TEXT)
        else:
            theme.set_cfg(self.action_lbl, text="—", text_color=theme.TEXT_DIM)
