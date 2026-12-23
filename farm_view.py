"""Farm sidebar view (Switch Hit & Fishing) powered by `FarmController`.

Provides the page shell, header, task tabs, target-client selector, and layout
containers for Switch Hit (T5), Fishing (T6), and Live Status (T7).
"""

from __future__ import annotations

import time
import tkinter as tk
from typing import TYPE_CHECKING, Any

import customtkinter as ctk

import theme

if TYPE_CHECKING:
    from farm_controller import FarmController


_FOCUSED_TARGET_LABEL = "Focused Roblox window"
_TASK_SWITCH_HIT_LABEL = "Switch Hit"
_TASK_FISHING_LABEL = "Fishing"
_TASK_AUTO_MINE_LABEL = "Auto Mine"
_MINI_LOG_MAX_LINES = 60
_SAVE_DEBOUNCE_MS = 600
_FISHING_RECENT_RENDER_LIMIT = 50


class FarmView(ctk.CTkFrame):
    """Main Farm page hosted inside `App.views_container`."""

    def __init__(self, parent: tk.Misc, app: Any, controller: FarmController) -> None:
        super().__init__(parent, fg_color="transparent")
        self.app = app
        self.controller = controller
        self.font: str = app.font

        # Shared UI state across T4-T8
        self._running: bool = False
        self._target_pid_map: dict[str, int | None] = {_FOCUSED_TARGET_LABEL: None}
        self._save_after_id: str | None = None
        self._populating: bool = False
        self._start_blocked_reason: str | None = None
        self.target_var: tk.StringVar | None = None
        self.target_menu: ctk.CTkOptionMenu | None = None
        self.win_info_lbl: ctk.CTkLabel | None = None
        self.only_focused_var: tk.BooleanVar | None = None
        self.only_focused_cb: ctk.CTkCheckBox | None = None

        if not self.controller.available:
            self._build_unavailable_view()
            return

        self._build_shell()
        self._build_switch_hit_panel()
        self._build_fishing_panel()
        self._build_auto_mine_panel()
        self._build_status_panel()
        self.populate_from_config()
        self.refresh_targets()
        tk.Frame.bind(self, "<Destroy>", self._on_view_destroy, add="+")

    # ------------------------------------------------------------------
    # Helpers for task mode labels (avoids top-level core.* imports)
    # ------------------------------------------------------------------

    def _active_task_value(self) -> str:
        mode = self.controller.active_task
        if mode is None:
            return "switch_hit"
        return str(getattr(mode, "value", str(mode))).strip().lower()

    def _is_switch_hit_active(self) -> bool:
        return self._active_task_value() == "switch_hit"

    def _task_label(self) -> str:
        val = self._active_task_value()
        if val == "fishing":
            return _TASK_FISHING_LABEL
        if val == "auto_mine":
            return _TASK_AUTO_MINE_LABEL
        return _TASK_SWITCH_HIT_LABEL

    def _task_mode_from_label(self, label: str) -> Any:
        task_enum = getattr(self.controller, "_TaskMode", None)
        if task_enum is None:
            return self.controller.active_task
        if label == _TASK_FISHING_LABEL:
            return task_enum.FISHING
        if label == _TASK_AUTO_MINE_LABEL:
            return task_enum.AUTO_MINE
        return task_enum.SWITCH_HIT

    # ------------------------------------------------------------------
    # Unavailable / missing-dependencies view (Section 2.5)
    # ------------------------------------------------------------------

    def _build_unavailable_view(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Header row (Start disabled + Idle pill)
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=20, pady=(0, 12))

        left = ctk.CTkFrame(hdr, fg_color="transparent")
        left.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            left,
            text="Farm",
            font=(self.font, 16, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        ).pack(anchor="w")
        ctk.CTkLabel(
            left,
            text="Auto Switch Hit, Fishing & Auto Mine for the focused Roblox client",
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(anchor="w")

        right = ctk.CTkFrame(hdr, fg_color="transparent")
        right.pack(side="right", anchor="center")

        self.start_btn = ctk.CTkButton(
            right,
            text=self._format_start_label(),
            width=124,
            height=34,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.CARD_2,
            text_color=theme.TEXT_DIM,
            font=(self.font, 13, "bold"),
            state="disabled",
        )
        self.start_btn.pack(side="right")

        self._status_pill_frame = ctk.CTkFrame(
            right, fg_color=theme.CHIP_IDL_BG, corner_radius=999
        )
        self._status_pill_frame.pack(side="right", padx=(0, 10))
        self._status_pill_lbl = ctk.CTkLabel(
            self._status_pill_frame,
            text="● Idle",
            font=(self.font, 12, "bold"),
            text_color=theme.CHIP_IDL_FG,
        )
        self._status_pill_lbl.pack(padx=10, pady=3)

        # Single clean error card
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", padx=20, pady=(0, 16))
        body.grid_columnconfigure(0, weight=1)

        card = ctk.CTkFrame(
            body,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        card.grid(row=0, column=0, sticky="ew")

        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=18, pady=16)

        ctk.CTkLabel(
            inner,
            text=(
                "Farm needs extra packages: mss, numpy, opencv-python, pynput.\n"
                "Run `pip install -r requirements.txt`."
            ),
            font=(self.font, 13),
            text_color=theme.TEXT,
            justify="left",
            anchor="w",
        ).pack(anchor="w", fill="x")

        if self.controller.import_error:
            ctk.CTkLabel(
                inner,
                text=str(self.controller.import_error),
                font=("Consolas", 11),
                text_color=theme.TEXT_DIM,
                justify="left",
                anchor="w",
                wraplength=640,
            ).pack(anchor="w", fill="x", pady=(8, 0))

    # ------------------------------------------------------------------
    # Main Farm layout shell (Section 2.2)
    # ------------------------------------------------------------------

    def _build_shell(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        # Row 0 — Header row
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=20, pady=(0, 6))

        hdr_left = ctk.CTkFrame(hdr, fg_color="transparent")
        hdr_left.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            hdr_left,
            text="Farm",
            height=22,
            font=(self.font, 16, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        ).pack(anchor="w")
        ctk.CTkLabel(
            hdr_left,
            text="Auto Switch Hit, Fishing & Auto Mine for the focused Roblox client",
            height=16,
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(anchor="w")

        hdr_right = ctk.CTkFrame(hdr, fg_color="transparent")
        hdr_right.pack(side="right", anchor="center")

        self.start_btn = ctk.CTkButton(
            hdr_right,
            text=self._format_start_label(),
            width=124,
            height=34,
            corner_radius=8,
            fg_color=theme.accent("primary"),
            hover_color=theme.accent_hover("primary"),
            text_color="#FFFFFF",
            font=(self.font, 13, "bold"),
            command=self._on_toggle_start,
        )
        self.start_btn.pack(side="right")

        self._status_pill_frame = ctk.CTkFrame(
            hdr_right, fg_color=theme.CHIP_IDL_BG, corner_radius=999
        )
        self._status_pill_frame.pack(side="right", padx=(0, 10))
        self._status_pill_lbl = ctk.CTkLabel(
            self._status_pill_frame,
            text="● Idle",
            font=(self.font, 12, "bold"),
            text_color=theme.CHIP_IDL_FG,
        )
        self._status_pill_lbl.pack(padx=10, pady=3)

        # Hidden until T5 blocks Start (e.g. no hotbar slots selected)
        self._start_hint_lbl = ctk.CTkLabel(
            hdr_right,
            text="",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        )

        # Row 1 — Task segmented bar
        task_row = ctk.CTkFrame(self, fg_color="transparent")
        task_row.grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 6))

        self.task_seg_var = tk.StringVar(value=self._task_label())
        self.task_seg = ctk.CTkSegmentedButton(
            task_row,
            values=[_TASK_SWITCH_HIT_LABEL, _TASK_FISHING_LABEL, _TASK_AUTO_MINE_LABEL],
            variable=self.task_seg_var,
            command=self._on_task_changed,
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
        self.task_seg.pack(side="left")

        # Row 2 — 2-column body
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=2, column=0, sticky="nsew", padx=20, pady=(0, 12))
        body.grid_columnconfigure(0, weight=3)
        body.grid_columnconfigure(1, weight=0, minsize=280)
        body.grid_rowconfigure(0, weight=1)

        # Left column: scrollable config area
        self.config_area = ctk.CTkScrollableFrame(
            body, fg_color="transparent", corner_radius=0
        )
        self.config_area.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self.config_area.grid_columnconfigure(0, weight=1)
        theme.enable_smooth_scroll(self.config_area)

        self.switch_hit_panel = ctk.CTkFrame(self.config_area, fg_color="transparent")
        self.switch_hit_panel.grid_columnconfigure(0, weight=1)

        self.fishing_panel = ctk.CTkFrame(self.config_area, fg_color="transparent")
        self.fishing_panel.grid_columnconfigure(0, weight=1)

        self.auto_mine_panel = ctk.CTkFrame(self.config_area, fg_color="transparent")
        self.auto_mine_panel.grid_columnconfigure(0, weight=1)

        # Right column: fixed-width live status card (sized to content)
        self.status_panel = ctk.CTkFrame(
            body,
            width=280,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        self.status_panel.grid(row=0, column=1, sticky="new")
        if hasattr(self.app, "_add_frost_corners"):
            self.app._add_frost_corners(self.status_panel, size=20)

    # ------------------------------------------------------------------
    # Panel builder hooks (implemented by T5, T6, T7)
    # ------------------------------------------------------------------

    def _build_switch_hit_panel(self) -> None:
        """Build Switch Hit config cards inside `self.switch_hit_panel` (T5)."""
        from core.models import (
            HIT_MODE_LABELS,
            HOTBAR_KEYS,
            MOVE_MODE_DESCRIPTIONS,
            MOVE_MODE_LABELS,
            SPEED_PRESETS_MS,
            HitMode,
            MoveMode,
            SwitchMethod,
        )

        self._HOTBAR_KEYS = HOTBAR_KEYS
        self._SPEED_PRESETS_MS = SPEED_PRESETS_MS
        self._HIT_MODE_LABELS = HIT_MODE_LABELS
        self._MOVE_MODE_LABELS = MOVE_MODE_LABELS
        self._MOVE_MODE_DESCRIPTIONS = MOVE_MODE_DESCRIPTIONS
        self._HitMode = HitMode
        self._MoveMode = MoveMode
        self._SwitchMethod = SwitchMethod

        self._sh_hit_mode_by_label = {
            lbl: mode for mode, lbl in HIT_MODE_LABELS.items()
        }
        self._sh_move_mode_by_label = {
            lbl: mode for mode, lbl in MOVE_MODE_LABELS.items()
        }
        self._sh_switch_method_labels = {
            SwitchMethod.KEYBOARD: "Keyboard",
            SwitchMethod.CLICK_HOTBAR: "Click hotbar",
        }
        self._sh_switch_method_by_label = {
            lbl: m for m, lbl in self._sh_switch_method_labels.items()
        }

        self._sh_syncing = False
        self._sh_built = True

        # Card 1: Hotbar slots
        _, c1 = self._sh_make_card(self.switch_hit_panel)
        c1_hdr = ctk.CTkFrame(c1, fg_color="transparent")
        c1_hdr.pack(fill="x", pady=(0, 8))
        ctk.CTkLabel(
            c1_hdr,
            text="Hotbar slots",
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
        ).pack(side="left")

        ctk.CTkButton(
            c1_hdr,
            text="Clear",
            width=44,
            height=24,
            corner_radius=6,
            fg_color="transparent",
            hover_color=theme.HOVER,
            text_color=theme.TEXT_DIM,
            font=(self.font, 11, "bold"),
            command=self._sh_clear_slots,
        ).pack(side="right")

        ctk.CTkButton(
            c1_hdr,
            text="Select all",
            width=66,
            height=24,
            corner_radius=6,
            fg_color="transparent",
            hover_color=theme.HOVER,
            text_color=theme.BLUE_FG,
            font=(self.font, 11, "bold"),
            command=self._sh_select_all_slots,
        ).pack(side="right", padx=(0, 4))

        chips_row = ctk.CTkFrame(c1, fg_color="transparent")
        chips_row.pack(fill="x", pady=(0, 8))
        self._sh_slot_buttons: dict[str, ctk.CTkButton] = {}
        for idx, key in enumerate(HOTBAR_KEYS):
            chips_row.grid_columnconfigure(idx, weight=1, uniform="hotbar_chip")
            btn = ctk.CTkButton(
                chips_row,
                text=key,
                width=26,
                height=30,
                corner_radius=8,
                fg_color=theme.CARD_2,
                hover_color=theme.HOVER,
                text_color=theme.TEXT_DIM,
                font=(self.font, 12, "bold"),
                command=lambda k=key: self._sh_toggle_slot(k),
            )
            btn.grid(
                row=0,
                column=idx,
                sticky="ew",
                padx=(0, 2 if idx < len(HOTBAR_KEYS) - 1 else 0),
            )
            self._sh_slot_buttons[key] = btn

        self._sh_loop_preview_lbl = ctk.CTkLabel(
            c1,
            text="",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
            justify="left",
        )
        self._sh_loop_preview_lbl.pack(fill="x", anchor="w")

        # Card 2: Speed
        _, c2 = self._sh_make_card(self.switch_hit_panel)
        ctk.CTkLabel(
            c2,
            text="Speed",
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        ).pack(anchor="w", pady=(0, 8))

        speed_values = list(SPEED_PRESETS_MS.keys()) + ["Custom"]
        self._sh_speed_seg_var = tk.StringVar(value="Normal")
        self._sh_speed_seg = ctk.CTkSegmentedButton(
            c2,
            values=speed_values,
            variable=self._sh_speed_seg_var,
            command=self._sh_on_speed_preset,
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
        self._sh_speed_seg.pack(anchor="w", pady=(0, 10))

        # Switch delay slider row (5..1000 ms)
        sw_hdr = ctk.CTkFrame(c2, fg_color="transparent")
        sw_hdr.pack(fill="x")
        ctk.CTkLabel(
            sw_hdr,
            text="Switch delay (ms)",
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
        ).pack(side="left")
        self._sh_switch_delay_val_lbl = ctk.CTkLabel(
            sw_hdr,
            text="200 ms",
            font=(self.font, 12, "bold"),
            text_color=theme.TEXT,
            anchor="e",
        )
        self._sh_switch_delay_val_lbl.pack(side="right")

        self._sh_switch_delay_slider = ctk.CTkSlider(
            c2,
            from_=5,
            to=1000,
            number_of_steps=995,
            height=16,
            fg_color=theme.CARD_2,
            progress_color=theme.BLUE,
            button_color=theme.BLUE,
            button_hover_color=theme.BLUE_HOVER,
            command=self._sh_on_switch_delay_slide,
        )
        self._sh_switch_delay_slider.pack(fill="x", pady=(2, 8))

        # Equip delay slider row (10..500 ms)
        eq_hdr = ctk.CTkFrame(c2, fg_color="transparent")
        eq_hdr.pack(fill="x")
        ctk.CTkLabel(
            eq_hdr,
            text="Equip delay (ms)",
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
        ).pack(side="left")
        self._sh_equip_delay_val_lbl = ctk.CTkLabel(
            eq_hdr,
            text="45 ms",
            font=(self.font, 12, "bold"),
            text_color=theme.TEXT,
            anchor="e",
        )
        self._sh_equip_delay_val_lbl.pack(side="right")

        self._sh_equip_delay_slider = ctk.CTkSlider(
            c2,
            from_=10,
            to=500,
            number_of_steps=490,
            height=16,
            fg_color=theme.CARD_2,
            progress_color=theme.BLUE,
            button_color=theme.BLUE,
            button_hover_color=theme.BLUE_HOVER,
            command=self._sh_on_equip_delay_slide,
        )
        self._sh_equip_delay_slider.pack(fill="x", pady=(2, 0))

        # Card 3: Hit
        _, c3 = self._sh_make_card(self.switch_hit_panel)
        ctk.CTkLabel(
            c3,
            text="Hit",
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        ).pack(anchor="w", pady=(0, 8))

        hm_row = ctk.CTkFrame(c3, fg_color="transparent")
        hm_row.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(
            hm_row,
            text="Hit mode",
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
        ).pack(side="left", padx=(0, 8))

        self._sh_hit_mode_var = tk.StringVar(
            value=HIT_MODE_LABELS[HitMode.CLICK_AT_CURSOR]
        )
        self._sh_hit_mode_menu = ctk.CTkOptionMenu(
            hm_row,
            values=list(HIT_MODE_LABELS.values()),
            variable=self._sh_hit_mode_var,
            command=self._sh_on_hit_mode_changed,
            height=30,
            corner_radius=8,
            fg_color=theme.CARD_2,
            button_color=theme.HOVER,
            button_hover_color=theme.BORDER,
            dropdown_fg_color=theme.CARD,
            dropdown_hover_color=theme.HOVER,
            dropdown_text_color=theme.TEXT,
            text_color=theme.TEXT,
            font=(self.font, 12),
        )
        self._sh_hit_mode_menu.pack(side="left", fill="x", expand=True)

        hit_grid = ctk.CTkFrame(c3, fg_color="transparent")
        hit_grid.pack(fill="x")
        hit_grid.grid_columnconfigure(0, weight=1)
        hit_grid.grid_columnconfigure(1, weight=1)
        hit_grid.grid_columnconfigure(2, weight=1)

        # Clicks per slot (spinbox 1..10)
        clicks_col = ctk.CTkFrame(hit_grid, fg_color="transparent")
        clicks_col.grid(row=0, column=0, sticky="w", padx=(0, 8))
        ctk.CTkLabel(
            clicks_col,
            text="Clicks per slot",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))

        spin_row = ctk.CTkFrame(clicks_col, fg_color="transparent")
        spin_row.pack(anchor="w")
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
            command=lambda: self._sh_step_clicks(-1),
        ).pack(side="left")

        self._sh_clicks_var = tk.StringVar(value="1")
        self._sh_clicks_entry = self._sh_make_entry(
            spin_row, self._sh_clicks_var, width=42, justify="center"
        )
        self._sh_clicks_entry.pack(side="left", padx=4)
        self._sh_bind_int_entry(
            self._sh_clicks_entry,
            self._sh_clicks_var,
            "clicks_per_slot",
            min_val=1,
            max_val=10,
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
            command=lambda: self._sh_step_clicks(1),
        ).pack(side="left")

        # Click hold (ms) 15..500
        hold_col = ctk.CTkFrame(hit_grid, fg_color="transparent")
        hold_col.grid(row=0, column=1, sticky="w", padx=(0, 8))
        ctk.CTkLabel(
            hold_col,
            text="Click hold (ms)",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        self._sh_click_hold_var = tk.StringVar(value="30")
        self._sh_click_hold_entry = self._sh_make_entry(
            hold_col, self._sh_click_hold_var, width=76
        )
        self._sh_click_hold_entry.pack(anchor="w")
        self._sh_bind_int_entry(
            self._sh_click_hold_entry,
            self._sh_click_hold_var,
            "click_hold_ms",
            min_val=15,
            max_val=500,
        )

        # Loop pause (ms) 0..10000
        pause_col = ctk.CTkFrame(hit_grid, fg_color="transparent")
        pause_col.grid(row=0, column=2, sticky="w")
        ctk.CTkLabel(
            pause_col,
            text="Loop pause (ms)",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        self._sh_loop_pause_var = tk.StringVar(value="0")
        self._sh_loop_pause_entry = self._sh_make_entry(
            pause_col, self._sh_loop_pause_var, width=76
        )
        self._sh_loop_pause_entry.pack(anchor="w")
        self._sh_bind_int_entry(
            self._sh_loop_pause_entry,
            self._sh_loop_pause_var,
            "loop_pause_ms",
            min_val=0,
            max_val=10000,
        )

        # Card 4: Switch method
        _, c4 = self._sh_make_card(self.switch_hit_panel)
        ctk.CTkLabel(
            c4,
            text="Switch method",
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        ).pack(anchor="w", pady=(0, 8))

        self._sh_switch_method_var = tk.StringVar(value="Keyboard")
        self._sh_switch_method_seg = ctk.CTkSegmentedButton(
            c4,
            values=[
                self._sh_switch_method_labels[SwitchMethod.KEYBOARD],
                self._sh_switch_method_labels[SwitchMethod.CLICK_HOTBAR],
            ],
            variable=self._sh_switch_method_var,
            command=self._sh_on_switch_method_changed,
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
        self._sh_switch_method_seg.pack(anchor="w")

        self._sh_coords_frame = ctk.CTkFrame(c4, fg_color="transparent")
        self._sh_auto_detect_var = tk.BooleanVar(value=True)
        self._sh_auto_detect_cb = ctk.CTkCheckBox(
            self._sh_coords_frame,
            text="Auto-detect hotbar",
            variable=self._sh_auto_detect_var,
            command=self._sh_on_auto_detect_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        )
        self._sh_auto_detect_cb.pack(anchor="w", pady=(0, 8))

        coords_grid = ctk.CTkFrame(self._sh_coords_frame, fg_color="transparent")
        coords_grid.pack(fill="x")
        coords_grid.grid_columnconfigure(0, weight=1)
        coords_grid.grid_columnconfigure(1, weight=1)
        coords_grid.grid_columnconfigure(2, weight=1)

        self._sh_slot1_x_var = tk.StringVar(value="362")
        self._sh_slot0_x_var = tk.StringVar(value="1238")
        self._sh_hotbar_y_var = tk.StringVar(value="848")
        self._sh_coord_entries: list[ctk.CTkEntry] = []

        for col_idx, (lbl_txt, var, attr) in enumerate(
            (
                ("Slot 1 X", self._sh_slot1_x_var, "slot1_x"),
                ("Slot 0 X", self._sh_slot0_x_var, "slot0_x"),
                ("Hotbar Y", self._sh_hotbar_y_var, "hotbar_y"),
            )
        ):
            col = ctk.CTkFrame(coords_grid, fg_color="transparent")
            col.grid(row=0, column=col_idx, sticky="w", padx=(0, 8 if col_idx < 2 else 0))
            ctk.CTkLabel(
                col,
                text=lbl_txt,
                font=(self.font, 11),
                text_color=theme.TEXT_DIM,
            ).pack(anchor="w", pady=(0, 4))
            entry = self._sh_make_entry(col, var, width=76)
            entry.pack(anchor="w")
            self._sh_bind_int_entry(entry, var, attr, min_val=None, max_val=None)
            self._sh_coord_entries.append(entry)

        # Card 5: Auto move
        _, c5 = self._sh_make_card(self.switch_hit_panel)
        ctk.CTkLabel(
            c5,
            text="Auto move",
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        ).pack(anchor="w", pady=(0, 8))

        move_values = [
            MOVE_MODE_LABELS[MoveMode.OFF],
            MOVE_MODE_LABELS[MoveMode.AUTO_MONSTER],
            MOVE_MODE_LABELS[MoveMode.RANDOM],
        ]
        self._sh_move_mode_var = tk.StringVar(value=MOVE_MODE_LABELS[MoveMode.OFF])
        self._sh_move_mode_seg = ctk.CTkSegmentedButton(
            c5,
            values=move_values,
            variable=self._sh_move_mode_var,
            command=self._sh_on_move_mode_changed,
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
        self._sh_move_mode_seg.pack(anchor="w", pady=(0, 6))

        self._sh_move_desc_lbl = ctk.CTkLabel(
            c5,
            text=MOVE_MODE_DESCRIPTIONS[MoveMode.OFF],
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
            justify="left",
        )
        self._sh_move_desc_lbl.pack(fill="x", anchor="w")
        c5.bind(
            "<Configure>",
            lambda e: self._sh_move_desc_lbl.configure(
                wraplength=max(220, int(e.width) - 4)
            ),
            add="+",
        )

        self._sh_move_opts_frame = ctk.CTkFrame(c5, fg_color="transparent")
        mv_grid = ctk.CTkFrame(self._sh_move_opts_frame, fg_color="transparent")
        mv_grid.pack(fill="x")
        mv_grid.grid_columnconfigure(0, weight=1)
        mv_grid.grid_columnconfigure(1, weight=1)

        # Step (ms) 120..2000
        step_col = ctk.CTkFrame(mv_grid, fg_color="transparent")
        step_col.grid(row=0, column=0, sticky="w", padx=(0, 10), pady=(0, 8))
        ctk.CTkLabel(
            step_col,
            text="Step (ms)",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        self._sh_move_step_var = tk.StringVar(value="350")
        self._sh_move_step_entry = self._sh_make_entry(
            step_col, self._sh_move_step_var, width=90
        )
        self._sh_move_step_entry.pack(anchor="w")
        self._sh_bind_int_entry(
            self._sh_move_step_entry,
            self._sh_move_step_var,
            "move_step_ms",
            min_val=120,
            max_val=2000,
        )

        # Pause (ms) 0..60000
        mpause_col = ctk.CTkFrame(mv_grid, fg_color="transparent")
        mpause_col.grid(row=0, column=1, sticky="w", pady=(0, 8))
        ctk.CTkLabel(
            mpause_col,
            text="Pause (ms)",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        self._sh_move_pause_var = tk.StringVar(value="400")
        self._sh_move_pause_entry = self._sh_make_entry(
            mpause_col, self._sh_move_pause_var, width=90
        )
        self._sh_move_pause_entry.pack(anchor="w")
        self._sh_bind_int_entry(
            self._sh_move_pause_entry,
            self._sh_move_pause_var,
            "move_pause_ms",
            min_val=0,
            max_val=60000,
        )

        # Wall stuck timeout (s) 1.0..30.0
        stuck_col = ctk.CTkFrame(mv_grid, fg_color="transparent")
        stuck_col.grid(row=1, column=0, sticky="w", padx=(0, 10))
        ctk.CTkLabel(
            stuck_col,
            text="Wall stuck timeout (s)",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        self._sh_wall_stuck_var = tk.StringVar(value="5.0")
        self._sh_wall_stuck_entry = self._sh_make_entry(
            stuck_col, self._sh_wall_stuck_var, width=90
        )
        self._sh_wall_stuck_entry.pack(anchor="w")
        self._sh_bind_float_entry(
            self._sh_wall_stuck_entry,
            self._sh_wall_stuck_var,
            "wall_stuck_timeout_sec",
            min_val=1.0,
            max_val=30.0,
            decimals=1,
        )

        # Wall escape hold (ms) 600..5000
        esc_col = ctk.CTkFrame(mv_grid, fg_color="transparent")
        esc_col.grid(row=1, column=1, sticky="w")
        ctk.CTkLabel(
            esc_col,
            text="Wall escape hold (ms)",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        self._sh_wall_escape_var = tk.StringVar(value="1000")
        self._sh_wall_escape_entry = self._sh_make_entry(
            esc_col, self._sh_wall_escape_var, width=90
        )
        self._sh_wall_escape_entry.pack(anchor="w")
        self._sh_bind_int_entry(
            self._sh_wall_escape_entry,
            self._sh_wall_escape_var,
            "wall_escape_hold_ms",
            min_val=600,
            max_val=5000,
        )

        # Smart camera (only visible for Auto Monster)
        self._sh_smart_cam_var = tk.BooleanVar(value=True)
        self._sh_smart_cam_cb = ctk.CTkCheckBox(
            self._sh_move_opts_frame,
            text="Smart camera",
            variable=self._sh_smart_cam_var,
            command=self._sh_on_smart_camera_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        )

        # No-go landmark avoidance (only visible for Auto Monster)
        self._sh_avoid_lm_var = tk.BooleanVar(value=True)
        self._sh_avoid_lm_cb = ctk.CTkCheckBox(
            self._sh_move_opts_frame,
            text="Avoid stairs / braziers / portals",
            variable=self._sh_avoid_lm_var,
            command=self._sh_on_avoid_landmarks_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        )

        self._sh_lm_dist_row = ctk.CTkFrame(self._sh_move_opts_frame, fg_color="transparent")
        ctk.CTkLabel(
            self._sh_lm_dist_row,
            text="Landmark distance",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(side="left", padx=(0, 8))
        self._sh_lm_dist_var = tk.StringVar(value="40")
        self._sh_lm_dist_entry = self._sh_make_entry(
            self._sh_lm_dist_row, self._sh_lm_dist_var, width=70
        )
        self._sh_lm_dist_entry.pack(side="left")
        self._sh_bind_int_entry(
            self._sh_lm_dist_entry,
            self._sh_lm_dist_var,
            "landmark_safe_distance",
            min_val=15,
            max_val=70,
        )

        # Smart Hunt controls (only visible for Auto Monster)
        self._sh_hunt_mode_labels = {"engage": "Engage", "legacy": "Legacy"}
        self._sh_hunt_mode_by_label = {"Engage": "engage", "Legacy": "legacy"}
        self._sh_hunt_mode_row = ctk.CTkFrame(self._sh_move_opts_frame, fg_color="transparent")
        ctk.CTkLabel(
            self._sh_hunt_mode_row,
            text="Hunt mode",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(side="left", padx=(0, 8))
        self._sh_hunt_mode_var = tk.StringVar(value="Engage")
        self._sh_hunt_mode_menu = ctk.CTkOptionMenu(
            self._sh_hunt_mode_row,
            values=["Engage", "Legacy"],
            variable=self._sh_hunt_mode_var,
            command=self._sh_on_hunt_mode_changed,
            width=120,
            height=28,
            corner_radius=8,
            fg_color=theme.CARD_2,
            button_color=theme.HOVER,
            button_hover_color=theme.BORDER,
            dropdown_fg_color=theme.CARD,
            dropdown_hover_color=theme.HOVER,
            dropdown_text_color=theme.TEXT,
            text_color=theme.TEXT,
            font=(self.font, 12),
        )
        self._sh_hunt_mode_menu.pack(side="left")

        self._sh_aim_cursor_var = tk.BooleanVar(value=True)
        self._sh_aim_cursor_cb = ctk.CTkCheckBox(
            self._sh_move_opts_frame,
            text="Aim cursor at monster",
            variable=self._sh_aim_cursor_var,
            command=self._sh_on_aim_cursor_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        )

        self._sh_hunt_grid = ctk.CTkFrame(self._sh_move_opts_frame, fg_color="transparent")
        self._sh_hunt_grid.grid_columnconfigure(0, weight=1)
        self._sh_hunt_grid.grid_columnconfigure(1, weight=1)
        self._sh_hunt_grid.grid_columnconfigure(2, weight=1)

        eng_col = ctk.CTkFrame(self._sh_hunt_grid, fg_color="transparent")
        eng_col.grid(row=0, column=0, sticky="w", padx=(0, 8))
        ctk.CTkLabel(
            eng_col,
            text="Engage distance",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        self._sh_engage_rad_var = tk.StringVar(value="0.11")
        self._sh_engage_rad_entry = self._sh_make_entry(
            eng_col, self._sh_engage_rad_var, width=72
        )
        self._sh_engage_rad_entry.pack(anchor="w")
        self._sh_bind_float_entry(
            self._sh_engage_rad_entry,
            self._sh_engage_rad_var,
            "engage_radius",
            min_val=0.05,
            max_val=0.25,
            decimals=2,
        )

        maxf_col = ctk.CTkFrame(self._sh_hunt_grid, fg_color="transparent")
        maxf_col.grid(row=0, column=1, sticky="w", padx=(0, 8))
        ctk.CTkLabel(
            maxf_col,
            text="Max fight time (s)",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        self._sh_engage_max_var = tk.StringVar(value="10.0")
        self._sh_engage_max_entry = self._sh_make_entry(
            maxf_col, self._sh_engage_max_var, width=72
        )
        self._sh_engage_max_entry.pack(anchor="w")
        self._sh_bind_float_entry(
            self._sh_engage_max_entry,
            self._sh_engage_max_var,
            "engage_max_sec",
            min_val=3.0,
            max_val=30.0,
            decimals=1,
        )

        loot_col = ctk.CTkFrame(self._sh_hunt_grid, fg_color="transparent")
        loot_col.grid(row=0, column=2, sticky="w")
        ctk.CTkLabel(
            loot_col,
            text="Loot pause (ms)",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        self._sh_loot_pause_var = tk.StringVar(value="350")
        self._sh_loot_pause_entry = self._sh_make_entry(
            loot_col, self._sh_loot_pause_var, width=72
        )
        self._sh_loot_pause_entry.pack(anchor="w")
        self._sh_bind_int_entry(
            self._sh_loot_pause_entry,
            self._sh_loot_pause_var,
            "loot_pause_ms",
            min_val=0,
            max_val=2000,
        )

        # Card 6: Shared collapsible Safety & Anti-AFK card
        self._sh_safety_card = self._build_safety_card(self.switch_hit_panel)

        self._sh_populate()
        self._safety_populate()

    # ------------------------------------------------------------------
    # Switch Hit helpers (_sh_*)
    # ------------------------------------------------------------------

    def _sh_make_card(self, parent: tk.Misc) -> tuple[ctk.CTkFrame, ctk.CTkFrame]:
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

    def _sh_make_entry(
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

    def _sh_notify_change(self) -> None:
        if self._sh_syncing:
            return
        self._on_config_changed()

    def _sh_bind_int_entry(
        self,
        entry: ctk.CTkEntry,
        var: tk.StringVar,
        attr: str,
        *,
        min_val: int | None,
        max_val: int | None,
    ) -> None:
        def _commit(_event: Any = None) -> None:
            if self._sh_syncing or not self.controller.available:
                return
            cfg = self.controller.switch_hit
            prev = int(getattr(cfg, attr))
            raw = var.get().strip()
            try:
                val = int(raw)
            except ValueError:
                var.set(str(prev))
                return
            if min_val is not None:
                val = max(min_val, val)
            if max_val is not None:
                val = min(max_val, val)
            var.set(str(val))
            if val != prev:
                setattr(cfg, attr, val)
                self._sh_notify_change()

        entry.bind("<FocusOut>", _commit, add="+")
        entry.bind("<Return>", _commit, add="+")
        entry.bind("<KP_Enter>", _commit, add="+")

    def _sh_bind_float_entry(
        self,
        entry: ctk.CTkEntry,
        var: tk.StringVar,
        attr: str,
        *,
        min_val: float,
        max_val: float,
        decimals: int = 1,
    ) -> None:
        def _commit(_event: Any = None) -> None:
            if self._sh_syncing or not self.controller.available:
                return
            cfg = self.controller.switch_hit
            prev = round(float(getattr(cfg, attr)), decimals)
            raw = var.get().strip()
            try:
                val = float(raw)
            except ValueError:
                var.set(f"{prev:.{decimals}f}")
                return
            val = round(max(min_val, min(max_val, val)), decimals)
            var.set(f"{val:.{decimals}f}")
            if val != prev:
                setattr(cfg, attr, val)
                self._sh_notify_change()

        entry.bind("<FocusOut>", _commit, add="+")
        entry.bind("<Return>", _commit, add="+")
        entry.bind("<KP_Enter>", _commit, add="+")

    def _sh_sync_slots_ui(self) -> None:
        cfg = self.controller.switch_hit
        active = set(cfg.valid_slots())
        for key, btn in self._sh_slot_buttons.items():
            if key in active:
                btn.configure(
                    fg_color=theme.BLUE,
                    hover_color=theme.BLUE_HOVER,
                    text_color="#FFFFFF",
                )
            else:
                btn.configure(
                    fg_color=theme.CARD_2,
                    hover_color=theme.HOVER,
                    text_color=theme.TEXT_DIM,
                )
        self._sh_loop_preview_lbl.configure(text=cfg.loop_preview())
        if not active:
            self.set_start_blocked("Select at least one hotbar slot")
        else:
            self.set_start_blocked(None)

    def _sh_toggle_slot(self, key: str) -> None:
        if not self.controller.available:
            return
        cfg = self.controller.switch_hit
        active = set(cfg.valid_slots())
        if key in active:
            active.remove(key)
        else:
            active.add(key)
        cfg.slots = [k for k in self._HOTBAR_KEYS if k in active]
        self._sh_sync_slots_ui()
        self._sh_notify_change()

    def _sh_select_all_slots(self) -> None:
        if not self.controller.available:
            return
        self.controller.switch_hit.slots = list(self._HOTBAR_KEYS)
        self._sh_sync_slots_ui()
        self._sh_notify_change()

    def _sh_clear_slots(self) -> None:
        if not self.controller.available:
            return
        self.controller.switch_hit.slots = []
        self._sh_sync_slots_ui()
        self._sh_notify_change()

    def _sh_speed_preset_label(self, switch_ms: int, equip_ms: int) -> str:
        for name, (sw_ms, eq_ms) in self._SPEED_PRESETS_MS.items():
            if int(switch_ms) == sw_ms and int(equip_ms) == eq_ms:
                return name
        return "Custom"

    def _sh_on_speed_preset(self, choice: str) -> None:
        if self._sh_syncing or not self.controller.available:
            return
        preset = self._SPEED_PRESETS_MS.get(choice)
        if preset is None:
            return
        sw_ms, eq_ms = preset
        cfg = self.controller.switch_hit
        cfg.switch_delay_ms = sw_ms
        cfg.equip_delay_ms = eq_ms
        self._sh_switch_delay_slider.set(sw_ms)
        self._sh_equip_delay_slider.set(eq_ms)
        self._sh_switch_delay_val_lbl.configure(text=f"{sw_ms} ms")
        self._sh_equip_delay_val_lbl.configure(text=f"{eq_ms} ms")
        self._sh_notify_change()

    def _sh_on_switch_delay_slide(self, value: float) -> None:
        if self._sh_syncing or not self.controller.available:
            return
        ms = max(5, min(1000, int(round(value))))
        cfg = self.controller.switch_hit
        cfg.switch_delay_ms = ms
        self._sh_switch_delay_val_lbl.configure(text=f"{ms} ms")
        self._sh_speed_seg.set(
            self._sh_speed_preset_label(cfg.switch_delay_ms, cfg.equip_delay_ms)
        )
        self._sh_notify_change()

    def _sh_on_equip_delay_slide(self, value: float) -> None:
        if self._sh_syncing or not self.controller.available:
            return
        ms = max(10, min(500, int(round(value))))
        cfg = self.controller.switch_hit
        cfg.equip_delay_ms = ms
        self._sh_equip_delay_val_lbl.configure(text=f"{ms} ms")
        self._sh_speed_seg.set(
            self._sh_speed_preset_label(cfg.switch_delay_ms, cfg.equip_delay_ms)
        )
        self._sh_notify_change()

    def _sh_on_hit_mode_changed(self, label: str) -> None:
        if self._sh_syncing or not self.controller.available:
            return
        mode = self._sh_hit_mode_by_label.get(label)
        if mode is None:
            return
        self.controller.switch_hit.hit_mode = mode
        self._sh_notify_change()

    def _sh_step_clicks(self, delta: int) -> None:
        if not self.controller.available:
            return
        cfg = self.controller.switch_hit
        prev = int(cfg.clicks_per_slot)
        new_val = max(1, min(10, prev + delta))
        cfg.clicks_per_slot = new_val
        self._sh_clicks_var.set(str(new_val))
        if new_val != prev:
            self._sh_notify_change()

    def _sh_sync_coords_visibility(self) -> None:
        cfg = self.controller.switch_hit
        if cfg.switch_method == self._SwitchMethod.CLICK_HOTBAR:
            if not self._sh_coords_frame.winfo_manager():
                self._sh_coords_frame.pack(fill="x", pady=(10, 0))
        else:
            self._sh_coords_frame.pack_forget()

        state = "disabled" if cfg.auto_detect_hotbar else "normal"
        txt_col = theme.TEXT_DIM if cfg.auto_detect_hotbar else theme.TEXT
        for entry in self._sh_coord_entries:
            entry.configure(state=state, text_color=txt_col)

    def _sh_on_switch_method_changed(self, label: str) -> None:
        if self._sh_syncing or not self.controller.available:
            return
        method = self._sh_switch_method_by_label.get(label)
        if method is None:
            return
        self.controller.switch_hit.switch_method = method
        self._sh_sync_coords_visibility()
        self._sh_notify_change()

    def _sh_on_auto_detect_changed(self) -> None:
        if self._sh_syncing or not self.controller.available:
            return
        self.controller.switch_hit.auto_detect_hotbar = bool(
            self._sh_auto_detect_var.get()
        )
        self._sh_sync_coords_visibility()
        self._sh_notify_change()

    def _sh_sync_move_visibility(self) -> None:
        cfg = self.controller.switch_hit
        mode = cfg.move_mode
        self._sh_move_desc_lbl.configure(
            text=self._MOVE_MODE_DESCRIPTIONS.get(mode, "")
        )
        if mode != self._MoveMode.OFF:
            if not self._sh_move_opts_frame.winfo_manager():
                self._sh_move_opts_frame.pack(fill="x", pady=(10, 0))
            if mode == self._MoveMode.AUTO_MONSTER:
                if not self._sh_smart_cam_cb.winfo_manager():
                    self._sh_smart_cam_cb.pack(anchor="w", pady=(8, 0))
                if not self._sh_avoid_lm_cb.winfo_manager():
                    self._sh_avoid_lm_cb.pack(anchor="w", pady=(6, 0))
                if not self._sh_lm_dist_row.winfo_manager():
                    self._sh_lm_dist_row.pack(anchor="w", pady=(6, 0))
                if not self._sh_hunt_mode_row.winfo_manager():
                    self._sh_hunt_mode_row.pack(anchor="w", pady=(8, 0))
                if not self._sh_aim_cursor_cb.winfo_manager():
                    self._sh_aim_cursor_cb.pack(anchor="w", pady=(6, 0))
                if not self._sh_hunt_grid.winfo_manager():
                    self._sh_hunt_grid.pack(fill="x", pady=(6, 0))
                lm_state = "normal" if cfg.avoid_landmarks else "disabled"
                lm_col = theme.TEXT if cfg.avoid_landmarks else theme.TEXT_DIM
                self._sh_lm_dist_entry.configure(state=lm_state, text_color=lm_col)
                is_engage = getattr(cfg, "hunt_mode", "engage") != "legacy"
                h_state = "normal" if is_engage else "disabled"
                h_col = theme.TEXT if is_engage else theme.TEXT_DIM
                self._sh_aim_cursor_cb.configure(state=h_state)
                self._sh_engage_rad_entry.configure(state=h_state, text_color=h_col)
                self._sh_engage_max_entry.configure(state=h_state, text_color=h_col)
                self._sh_loot_pause_entry.configure(state=h_state, text_color=h_col)
            else:
                self._sh_smart_cam_cb.pack_forget()
                self._sh_avoid_lm_cb.pack_forget()
                self._sh_lm_dist_row.pack_forget()
                self._sh_hunt_mode_row.pack_forget()
                self._sh_aim_cursor_cb.pack_forget()
                self._sh_hunt_grid.pack_forget()
        else:
            self._sh_smart_cam_cb.pack_forget()
            self._sh_avoid_lm_cb.pack_forget()
            self._sh_lm_dist_row.pack_forget()
            self._sh_hunt_mode_row.pack_forget()
            self._sh_aim_cursor_cb.pack_forget()
            self._sh_hunt_grid.pack_forget()
            self._sh_move_opts_frame.pack_forget()

    def _sh_on_move_mode_changed(self, label: str) -> None:
        if self._sh_syncing or not self.controller.available:
            return
        mode = self._sh_move_mode_by_label.get(label)
        if mode is None:
            return
        self.controller.switch_hit.move_mode = mode
        self._sh_sync_move_visibility()
        self._sh_notify_change()

    def _sh_on_smart_camera_changed(self) -> None:
        if self._sh_syncing or not self.controller.available:
            return
        self.controller.switch_hit.smart_camera = bool(self._sh_smart_cam_var.get())
        self._sh_notify_change()

    def _sh_on_avoid_landmarks_changed(self) -> None:
        if self._sh_syncing or not self.controller.available:
            return
        self.controller.switch_hit.avoid_landmarks = bool(self._sh_avoid_lm_var.get())
        self._sh_sync_move_visibility()
        self._sh_notify_change()

    def _sh_on_hunt_mode_changed(self, label: str) -> None:
        if self._sh_syncing or not self.controller.available:
            return
        mode = self._sh_hunt_mode_by_label.get(label, "engage")
        self.controller.switch_hit.hunt_mode = mode
        self._sh_sync_move_visibility()
        self._sh_notify_change()

    def _sh_on_aim_cursor_changed(self) -> None:
        if self._sh_syncing or not self.controller.available:
            return
        self.controller.switch_hit.aim_cursor_at_target = bool(self._sh_aim_cursor_var.get())
        self._sh_notify_change()

    def _sh_populate(self) -> None:
        """Sync all Switch Hit panel widgets from `self.controller.switch_hit`."""
        if not self.controller.available or not getattr(self, "_sh_built", False):
            return
        cfg = self.controller.switch_hit
        self._sh_syncing = True
        try:
            # Hotbar slots
            self._sh_sync_slots_ui()

            # Speed
            sw_ms = int(cfg.switch_delay_ms)
            eq_ms = int(cfg.equip_delay_ms)
            self._sh_switch_delay_slider.set(max(5, min(1000, sw_ms)))
            self._sh_equip_delay_slider.set(max(10, min(500, eq_ms)))
            self._sh_switch_delay_val_lbl.configure(text=f"{sw_ms} ms")
            self._sh_equip_delay_val_lbl.configure(text=f"{eq_ms} ms")
            self._sh_speed_seg.set(self._sh_speed_preset_label(sw_ms, eq_ms))

            # Hit
            hm_lbl = self._HIT_MODE_LABELS.get(
                cfg.hit_mode,
                self._HIT_MODE_LABELS[self._HitMode.CLICK_AT_CURSOR],
            )
            self._sh_hit_mode_var.set(hm_lbl)
            self._sh_clicks_var.set(str(int(cfg.clicks_per_slot)))
            self._sh_click_hold_var.set(str(int(cfg.click_hold_ms)))
            self._sh_loop_pause_var.set(str(int(cfg.loop_pause_ms)))

            # Switch method
            sm_lbl = self._sh_switch_method_labels.get(
                cfg.switch_method,
                self._sh_switch_method_labels[self._SwitchMethod.KEYBOARD],
            )
            self._sh_switch_method_seg.set(sm_lbl)
            self._sh_auto_detect_var.set(bool(cfg.auto_detect_hotbar))
            self._sh_slot1_x_var.set(str(int(cfg.slot1_x)))
            self._sh_slot0_x_var.set(str(int(cfg.slot0_x)))
            self._sh_hotbar_y_var.set(str(int(cfg.hotbar_y)))
            self._sh_sync_coords_visibility()

            # Auto move
            mv_lbl = self._MOVE_MODE_LABELS.get(
                cfg.move_mode,
                self._MOVE_MODE_LABELS[self._MoveMode.OFF],
            )
            self._sh_move_mode_seg.set(mv_lbl)
            self._sh_move_step_var.set(str(int(cfg.move_step_ms)))
            self._sh_move_pause_var.set(str(int(cfg.move_pause_ms)))
            self._sh_wall_stuck_var.set(f"{float(cfg.wall_stuck_timeout_sec):.1f}")
            self._sh_wall_escape_var.set(str(int(cfg.wall_escape_hold_ms)))
            self._sh_smart_cam_var.set(bool(cfg.smart_camera))
            self._sh_avoid_lm_var.set(bool(cfg.avoid_landmarks))
            self._sh_lm_dist_var.set(str(int(cfg.landmark_safe_distance)))
            self._sh_hunt_mode_var.set(
                self._sh_hunt_mode_labels.get(getattr(cfg, "hunt_mode", "engage"), "Engage")
            )
            self._sh_aim_cursor_var.set(bool(getattr(cfg, "aim_cursor_at_target", True)))
            self._sh_engage_rad_var.set(f"{float(getattr(cfg, 'engage_radius', 0.11)):.2f}")
            self._sh_engage_max_var.set(f"{float(getattr(cfg, 'engage_max_sec', 10.0)):.1f}")
            self._sh_loot_pause_var.set(str(int(getattr(cfg, "loot_pause_ms", 350))))
            self._sh_sync_move_visibility()
        finally:
            self._sh_syncing = False

    # ------------------------------------------------------------------
    # Shared collapsible Safety & Anti-AFK card (used by Switch Hit & Fishing)
    # ------------------------------------------------------------------

    def _ensure_safety_vars(self) -> None:
        if hasattr(self, "_safety_anti_afk_var"):
            return
        s = self.controller.settings
        self._safety_syncing = False
        self._safety_anti_afk_var = tk.BooleanVar(value=bool(s.anti_afk_enabled))
        self._safety_afk_interval_var = tk.StringVar(
            value=str(max(30, int(s.anti_afk_interval_sec)))
        )
        self._safety_afk_key_var = tk.StringVar(
            value=str(s.anti_afk_key or "space")
        )
        self._safety_auto_focus_var = tk.BooleanVar(
            value=bool(s.auto_focus_roblox_on_start)
        )

    def _safety_notify_change(self) -> None:
        if getattr(self, "_safety_syncing", False):
            return
        self._on_config_changed()

    def _safety_on_anti_afk_changed(self) -> None:
        if getattr(self, "_safety_syncing", False) or not self.controller.available:
            return
        self.controller.settings.anti_afk_enabled = bool(
            self._safety_anti_afk_var.get()
        )
        self._safety_notify_change()

    def _safety_on_auto_focus_changed(self) -> None:
        if getattr(self, "_safety_syncing", False) or not self.controller.available:
            return
        self.controller.settings.auto_focus_roblox_on_start = bool(
            self._safety_auto_focus_var.get()
        )
        self._safety_notify_change()

    def _safety_commit_interval(self, _event: Any = None) -> None:
        if getattr(self, "_safety_syncing", False) or not self.controller.available:
            return
        s = self.controller.settings
        prev = max(30, int(s.anti_afk_interval_sec))
        raw = self._safety_afk_interval_var.get().strip()
        try:
            val = max(30, int(raw))
        except ValueError:
            self._safety_afk_interval_var.set(str(prev))
            return
        self._safety_afk_interval_var.set(str(val))
        if val != prev:
            s.anti_afk_interval_sec = val
            self._safety_notify_change()

    def _safety_commit_key(self, _event: Any = None) -> None:
        if getattr(self, "_safety_syncing", False) or not self.controller.available:
            return
        s = self.controller.settings
        prev = str(s.anti_afk_key or "space").strip() or "space"
        val = self._safety_afk_key_var.get().strip()
        if not val:
            self._safety_afk_key_var.set(prev)
            return
        self._safety_afk_key_var.set(val)
        if val != prev:
            s.anti_afk_key = val
            self._safety_notify_change()

    def _safety_populate(self) -> None:
        """Sync shared Safety & Anti-AFK vars from `self.controller.settings`."""
        if not self.controller.available or not hasattr(self, "_safety_anti_afk_var"):
            return
        s = self.controller.settings
        self._safety_syncing = True
        try:
            self._safety_anti_afk_var.set(bool(s.anti_afk_enabled))
            self._safety_afk_interval_var.set(
                str(max(30, int(s.anti_afk_interval_sec)))
            )
            self._safety_afk_key_var.set(str(s.anti_afk_key or "space"))
            self._safety_auto_focus_var.set(bool(s.auto_focus_roblox_on_start))
        finally:
            self._safety_syncing = False

    def _build_safety_card(self, parent: tk.Misc) -> ctk.CTkFrame:
        """Build a collapsible Safety & Anti-AFK card sharing state across tabs."""
        self._ensure_safety_vars()

        card = ctk.CTkFrame(
            parent,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        # Auto-place respecting parent's existing geometry manager (pack or grid)
        grid_slaves = parent.grid_slaves()
        if grid_slaves:
            next_row = (
                max((int(w.grid_info().get("row", 0)) for w in grid_slaves), default=-1)
                + 1
            )
            card.grid(row=next_row, column=0, sticky="ew", pady=(0, 10))
        else:
            card.pack(fill="x", pady=(0, 10))

        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=14, pady=8)

        expanded = [False]

        body = ctk.CTkFrame(inner, fg_color="transparent")

        def _toggle() -> None:
            expanded[0] = not expanded[0]
            if expanded[0]:
                toggle_btn.configure(text="▾  Safety & Anti-AFK")
                body.pack(fill="x", pady=(8, 4))
            else:
                toggle_btn.configure(text="▸  Safety & Anti-AFK")
                body.pack_forget()

        toggle_btn = ctk.CTkButton(
            inner,
            text="▸  Safety & Anti-AFK",
            height=30,
            corner_radius=8,
            fg_color="transparent",
            hover_color=theme.HOVER,
            text_color=theme.TEXT,
            font=(self.font, 13, "bold"),
            anchor="w",
            command=_toggle,
        )
        toggle_btn.pack(fill="x")

        # Body content (hidden by default)
        ctk.CTkCheckBox(
            body,
            text="Anti-AFK",
            variable=self._safety_anti_afk_var,
            command=self._safety_on_anti_afk_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        ).pack(anchor="w", pady=(0, 8))

        afk_grid = ctk.CTkFrame(body, fg_color="transparent")
        afk_grid.pack(fill="x", pady=(0, 8))
        afk_grid.grid_columnconfigure(0, weight=1)
        afk_grid.grid_columnconfigure(1, weight=1)

        int_col = ctk.CTkFrame(afk_grid, fg_color="transparent")
        int_col.grid(row=0, column=0, sticky="w", padx=(0, 10))
        ctk.CTkLabel(
            int_col,
            text="Interval (s)",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        int_entry = self._sh_make_entry(
            int_col, self._safety_afk_interval_var, width=90
        )
        int_entry.pack(anchor="w")
        int_entry.bind("<FocusOut>", self._safety_commit_interval, add="+")
        int_entry.bind("<Return>", self._safety_commit_interval, add="+")
        int_entry.bind("<KP_Enter>", self._safety_commit_interval, add="+")

        key_col = ctk.CTkFrame(afk_grid, fg_color="transparent")
        key_col.grid(row=0, column=1, sticky="w")
        ctk.CTkLabel(
            key_col,
            text="Key",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        key_entry = self._sh_make_entry(
            key_col, self._safety_afk_key_var, width=100
        )
        key_entry.pack(anchor="w")
        key_entry.bind("<FocusOut>", self._safety_commit_key, add="+")
        key_entry.bind("<Return>", self._safety_commit_key, add="+")
        key_entry.bind("<KP_Enter>", self._safety_commit_key, add="+")

        ctk.CTkCheckBox(
            body,
            text="Auto focus Roblox on start",
            variable=self._safety_auto_focus_var,
            command=self._safety_on_auto_focus_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        ).pack(anchor="w")

        # Expose helper attributes on card for programmatic inspection/toggling
        card._safety_toggle_btn = toggle_btn  # type: ignore[attr-defined]
        card._safety_body = body  # type: ignore[attr-defined]
        card._safety_toggle = _toggle  # type: ignore[attr-defined]
        return card

    def _build_fishing_panel(self) -> None:
        """Build Fishing config cards inside `self.fishing_panel` (T6)."""
        from core.models import FISHING_PRESETS

        self._FISHING_PRESETS = FISHING_PRESETS
        self._fi_syncing = False
        self._fi_built = True
        self._fi_pick_after_id: str | None = None
        self._fi_pick_active: bool = False

        # Cancel any active Pick countdown cleanly if panel is destroyed
        def _on_panel_destroy(event: Any) -> None:
            if event.widget is self.fishing_panel:
                self._fi_cancel_pick()

        tk.Frame.bind(self.fishing_panel, "<Destroy>", _on_panel_destroy, add="+")

        # Card 1: Preset
        _, c1 = self._fi_make_card(self.fishing_panel)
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
        _, c2 = self._fi_make_card(self.fishing_panel)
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
        _, c3 = self._fi_make_card(self.fishing_panel)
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
        _, c4 = self._fi_make_card(self.fishing_panel)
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
        _, c5 = self._fi_make_card(self.fishing_panel)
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
        self._fi_safety_card = self._build_safety_card(self.fishing_panel)

        self._fi_populate()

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
        self._on_config_changed()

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
        self._fi_preset_seg.set(self._fi_preset_label(self.controller.fishing))

    def _fi_on_preset_selected(self, choice: str) -> None:
        if self._fi_syncing or not self.controller.available:
            return
        preset = self._FISHING_PRESETS.get(choice)
        if preset is None:
            return
        cfg = self.controller.fishing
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
            cfg = self.controller.fishing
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
            cfg = self.controller.fishing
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
        cfg = self.controller.fishing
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
        cfg = self.controller.fishing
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
        self.controller.fishing.keep_clicking_while_visible = bool(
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
        cfg = self.controller.fishing
        cfg.cast_x = cx
        cfg.cast_y = cy
        self._fi_cast_x_var.set(str(cx))
        self._fi_cast_y_var.set(str(cy))
        self._fi_notify_change()
        self.app.show_toast(f"Cast position set to window center ({cx}, {cy})", kind="ok")

    def _fi_cancel_pick(self) -> None:
        after_id = getattr(self, "_fi_pick_after_id", None)
        if after_id is not None:
            try:
                self.after_cancel(after_id)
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
            if not self.winfo_exists():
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
            self._fi_pick_after_id = self.after(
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
        cfg = self.controller.fishing
        cfg.cast_x = rx
        cfg.cast_y = ry
        self._fi_cast_x_var.set(str(rx))
        self._fi_cast_y_var.set(str(ry))
        self._fi_notify_change()
        self.app.show_toast(f"Cast position set to ({rx}, {ry})", kind="ok")

    def _fi_on_test_click_fast(self) -> None:
        if not self.controller.available:
            return
        self._fi_test_btn.configure(state="disabled", text="Testing…")
        self.controller.test_click_fast()

    def _fi_populate(self) -> None:
        """Sync all Fishing panel widgets from `self.controller.fishing`."""
        if not self.controller.available or not getattr(self, "_fi_built", False):
            return
        cfg = self.controller.fishing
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

    # ------------------------------------------------------------------
    # Auto Mine panel (_am_*)
    # ------------------------------------------------------------------

    def _build_auto_mine_panel(self) -> None:
        """Build Auto Mine config cards inside `self.auto_mine_panel`."""
        from core.models import AUTO_MINE_WAIT_PRESETS

        self._AUTO_MINE_WAIT_PRESETS = AUTO_MINE_WAIT_PRESETS
        self._am_syncing = False
        self._am_built = True

        # Card 1: Ore Wait
        _, c1 = self._sh_make_card(self.auto_mine_panel)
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
        self._am_wait_entry = self._sh_make_entry(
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

        # Card 2: Smart Camera & Movement
        _, c2 = self._sh_make_card(self.auto_mine_panel)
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
        self._am_step_entry = self._sh_make_entry(step_col, self._am_step_var, width=82)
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
        self._am_pause_entry = self._sh_make_entry(pause_col, self._am_pause_var, width=82)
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
        self._am_radius_entry = self._sh_make_entry(rad_col, self._am_radius_var, width=82)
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
        self._am_stuck_entry = self._sh_make_entry(stuck_col, self._am_stuck_var, width=82)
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
        self._am_escape_entry = self._sh_make_entry(esc_col, self._am_escape_var, width=82)
        self._am_escape_entry.pack(anchor="w")
        self._am_bind_int_entry(
            self._am_escape_entry, self._am_escape_var, "wall_escape_hold_ms", min_val=500, max_val=5000
        )

        # Card 3: Test detection
        _, c3 = self._sh_make_card(self.auto_mine_panel)
        ctk.CTkLabel(
            c3,
            text="Test detection",
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        ).pack(anchor="w", pady=(0, 2))

        am_test_desc = ctk.CTkLabel(
            c3,
            text="Take one screenshot and check how many highlighted ores are visible.",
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

        self._am_test_btn = ctk.CTkButton(
            c3,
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
        self._am_test_btn.pack(anchor="w")

        # Card 4: Shared collapsible Safety & Anti-AFK card
        self._am_safety_card = self._build_safety_card(self.auto_mine_panel)

        self._am_populate()

    def _am_notify_change(self) -> None:
        if self._am_syncing:
            return
        self._on_config_changed()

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
        cfg = self.controller.auto_mine
        cfg.mine_wait_sec = float(val)
        self._am_wait_var.set(f"{cfg.mine_wait_sec:.1f}")
        self._am_notify_change()

    def _am_step_wait(self, delta: float) -> None:
        if not self.controller.available:
            return
        cfg = self.controller.auto_mine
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
        self.controller.auto_mine.early_leave_on_break = bool(self._am_early_leave_var.get())
        self._am_notify_change()

    def _am_on_smart_camera_changed(self) -> None:
        if self._am_syncing or not self.controller.available:
            return
        self.controller.auto_mine.smart_camera = bool(self._am_smart_cam_var.get())
        self._am_notify_change()

    def _am_on_test_ores(self) -> None:
        if not self.controller.available:
            return
        self._am_test_btn.configure(state="disabled", text="Testing…")
        self.controller.test_ore_detection()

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
            cfg = self.controller.auto_mine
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
            cfg = self.controller.auto_mine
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

    def _am_populate(self) -> None:
        """Sync all Auto Mine panel widgets from `self.controller.auto_mine`."""
        if not self.controller.available or not getattr(self, "_am_built", False):
            return
        cfg = self.controller.auto_mine
        self._am_syncing = True
        try:
            self._am_wait_var.set(f"{float(cfg.mine_wait_sec):.1f}")
            self._am_wait_preset_seg.set(self._am_wait_preset_label(cfg.mine_wait_sec))
            self._am_early_leave_var.set(bool(cfg.early_leave_on_break))
            self._am_smart_cam_var.set(bool(cfg.smart_camera))
            self._am_step_var.set(str(int(cfg.move_step_ms)))
            self._am_pause_var.set(str(int(cfg.move_pause_ms)))
            self._am_radius_var.set(f"{float(cfg.mine_radius):.2f}")
            self._am_stuck_var.set(f"{float(cfg.wall_stuck_timeout_sec):.1f}")
            self._am_escape_var.set(str(int(cfg.wall_escape_hold_ms)))
        finally:
            self._am_syncing = False

    def _build_status_panel(self) -> None:
        """Build Live Status & Stats inside `self.status_panel` (T7)."""
        self._st_built = True
        self._st_shown_group: str | None = None
        self._runtime_after_id: str | None = None
        self._runtime_fallback_start: float | None = None

        # Cancel any active runtime timer cleanly when widget is destroyed
        def _on_status_destroy(event: Any) -> None:
            if event.widget in (self, self.status_panel):
                self._stop_runtime_timer()

        tk.Frame.bind(self.status_panel, "<Destroy>", _on_status_destroy, add="+")
        tk.Frame.bind(self, "<Destroy>", _on_status_destroy, add="+")

        self.status_panel.grid_columnconfigure(0, weight=1)

        # Row 0: Header / State + Runtime
        hdr = ctk.CTkFrame(self.status_panel, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 0))

        hdr_top = ctk.CTkFrame(hdr, fg_color="transparent")
        hdr_top.pack(fill="x")
        ctk.CTkLabel(
            hdr_top,
            text="LIVE STATUS",
            height=14,
            font=(self.font, 11, "bold"),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(side="left")
        self._st_sync_badge_lbl = ctk.CTkLabel(
            hdr_top,
            text="● Saved",
            height=14,
            font=(self.font, 10, "bold"),
            text_color=theme.TEXT_DIM,
            anchor="e",
        )
        self._st_sync_badge_lbl.pack(side="right")

        self._st_state_lbl = ctk.CTkLabel(
            hdr,
            text="Idle",
            height=18,
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
            wraplength=248,
            justify="left",
            anchor="w",
        )
        self._st_state_lbl.pack(fill="x", anchor="w", pady=(1, 0))

        rt_row = ctk.CTkFrame(hdr, fg_color="transparent")
        rt_row.pack(fill="x", pady=(3, 0))
        ctk.CTkLabel(
            rt_row,
            text="Total runtime",
            height=17,
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(side="left")
        self._st_runtime_lbl = ctk.CTkLabel(
            rt_row,
            text="00:00:00",
            height=17,
            font=("Consolas", 12, "bold"),
            text_color=theme.TEXT,
            anchor="e",
        )
        self._st_runtime_lbl.pack(side="right")

        # Shown while running right beneath Total runtime
        self._st_session_row = ctk.CTkFrame(hdr, fg_color="transparent")
        ctk.CTkLabel(
            self._st_session_row,
            text="Session",
            height=16,
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(side="left")
        self._st_session_lbl = ctk.CTkLabel(
            self._st_session_row,
            text="00:00:00",
            height=16,
            font=("Consolas", 11, "bold"),
            text_color=theme.CHIP_RUN_FG,
            anchor="e",
        )
        self._st_session_lbl.pack(side="right")

        # Row 1: Divider
        ctk.CTkFrame(
            self.status_panel,
            height=1,
            fg_color=theme.BORDER,
            corner_radius=0,
        ).grid(row=1, column=0, sticky="ew", padx=14, pady=(8, 8))

        # Row 2: Task-specific stat groups container
        self._st_stats_container = ctk.CTkFrame(
            self.status_panel, fg_color="transparent"
        )
        self._st_stats_container.grid(row=2, column=0, sticky="ew", padx=14)
        self._st_stats_container.grid_columnconfigure(0, weight=1)

        # -- Switch Hit stat group --
        self._st_sh_group = ctk.CTkFrame(
            self._st_stats_container, fg_color="transparent"
        )

        slot_row = ctk.CTkFrame(self._st_sh_group, fg_color="transparent")
        slot_row.pack(fill="x", pady=(0, 2))
        ctk.CTkLabel(
            slot_row,
            text="Active slot",
            height=18,
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(side="left")
        self._st_active_slot_chip = ctk.CTkFrame(
            slot_row,
            fg_color=theme.CARD_2,
            corner_radius=6,
        )
        self._st_active_slot_chip.pack(side="right")
        self._st_active_slot_lbl = ctk.CTkLabel(
            self._st_active_slot_chip,
            text="—",
            height=16,
            font=("Consolas", 12, "bold"),
            text_color=theme.TEXT_DIM,
        )
        self._st_active_slot_lbl.pack(padx=8, pady=1)

        self._st_swings_lbl = self._st_make_stat_row(
            self._st_sh_group, "Swings", "0"
        )
        self._st_loops_lbl = self._st_make_stat_row(
            self._st_sh_group, "Loops", "0"
        )
        self._st_hps_lbl = self._st_make_stat_row(
            self._st_sh_group, "Hits / sec", "0.0"
        )
        self._st_kills_lbl = self._st_make_stat_row(
            self._st_sh_group, "Kills", "0"
        )

        move_row = ctk.CTkFrame(self._st_sh_group, fg_color="transparent")
        move_row.pack(fill="x", pady=(1, 0))
        ctk.CTkLabel(
            move_row,
            text="Move",
            height=17,
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(side="left", anchor="n")
        self._st_move_lbl = ctk.CTkLabel(
            move_row,
            text="—",
            height=17,
            font=(self.font, 12, "bold"),
            text_color=theme.TEXT_DIM,
            wraplength=175,
            justify="right",
            anchor="e",
        )
        self._st_move_lbl.pack(side="right", fill="x", expand=True, padx=(8, 0))

        # -- Fishing stat group --
        self._st_fi_group = ctk.CTkFrame(
            self._st_stats_container, fg_color="transparent"
        )
        self._st_casts_lbl = self._st_make_stat_row(
            self._st_fi_group, "Casts", "0"
        )
        self._st_catches_lbl = self._st_make_stat_row(
            self._st_fi_group, "Catches", "0", pady=(1, 0)
        )

        # Caught items history section under Fishing Live Status (10 rows visible + scroll)
        ctk.CTkFrame(
            self._st_fi_group,
            height=1,
            fg_color=theme.BORDER,
            corner_radius=0,
        ).pack(fill="x", pady=(8, 6))

        fi_items_hdr = ctk.CTkFrame(self._st_fi_group, fg_color="transparent")
        fi_items_hdr.pack(fill="x", pady=(0, 4))
        ctk.CTkLabel(
            fi_items_hdr,
            text="CAUGHT ITEMS",
            height=14,
            font=(self.font, 10, "bold"),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(side="left")
        self._st_fi_items_total_lbl = ctk.CTkLabel(
            fi_items_hdr,
            text="0 catches",
            height=14,
            font=(self.font, 10, "bold"),
            text_color=theme.TEXT_DIM,
            anchor="e",
        )
        self._st_fi_items_total_lbl.pack(side="right")

        self._st_fi_view_var = tk.StringVar(value="Recent")
        self._st_fi_view_seg = ctk.CTkSegmentedButton(
            self._st_fi_group,
            values=["Recent", "Summary"],
            variable=self._st_fi_view_var,
            command=self._st_on_fi_view_changed,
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
        self._st_fi_view_seg.pack(fill="x", pady=(0, 4))

        self._st_fi_items_wrap = ctk.CTkFrame(
            self._st_fi_group,
            fg_color=theme.CARD_2,
            corner_radius=8,
            border_width=1,
            border_color=theme.BORDER,
        )
        self._st_fi_items_wrap.pack(fill="x", pady=(2, 0))
        # Height tuned to show ~10 rows with smooth scroll
        self._st_fi_items_scroll = ctk.CTkScrollableFrame(
            self._st_fi_items_wrap,
            height=200,
            fg_color="transparent",
            corner_radius=6,
            scrollbar_button_color=theme.BORDER,
            scrollbar_button_hover_color=theme.TEXT_DIM,
        )
        self._st_fi_items_scroll.pack(fill="both", expand=True, padx=2, pady=2)
        theme.enable_smooth_scroll(self._st_fi_items_scroll, px_per_detent=44)
        self._st_fi_history_snapshot: Any = None
        self._st_fi_last_history: list[tuple[str, str, int]] = []
        self._st_fi_last_items: dict[str, int] = {}
        self._st_fi_last_total_catches: int = 0
        self._last_fishing_stop_reason: str = ""
        self._st_render_fishing_items([], {}, total_catches=0)

        # -- Auto Mine stat group --
        self._st_am_group = ctk.CTkFrame(
            self._st_stats_container, fg_color="transparent"
        )
        self._st_ores_mined_lbl = self._st_make_stat_row(
            self._st_am_group, "Ores mined", "0"
        )
        self._st_ores_vis_lbl = self._st_make_stat_row(
            self._st_am_group, "Ores visible", "0"
        )
        am_act_row = ctk.CTkFrame(self._st_am_group, fg_color="transparent")
        am_act_row.pack(fill="x", pady=(1, 0))
        ctk.CTkLabel(
            am_act_row,
            text="Action",
            height=17,
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(side="left", anchor="n")
        self._st_am_action_lbl = ctk.CTkLabel(
            am_act_row,
            text="—",
            height=17,
            font=(self.font, 12, "bold"),
            text_color=theme.TEXT_DIM,
            wraplength=175,
            justify="right",
            anchor="e",
        )
        self._st_am_action_lbl.pack(side="right", fill="x", expand=True, padx=(8, 0))

        # Row 3: Divider
        ctk.CTkFrame(
            self.status_panel,
            height=1,
            fg_color=theme.BORDER,
            corner_radius=0,
        ).grid(row=3, column=0, sticky="ew", padx=14, pady=(8, 8))

        # Row 4: Scoped Reset stats buttons (active task + reset all)
        reset_row = ctk.CTkFrame(self.status_panel, fg_color="transparent")
        reset_row.grid(row=4, column=0, sticky="ew", padx=14, pady=(0, 14))
        reset_row.grid_columnconfigure(0, weight=1)
        reset_row.grid_columnconfigure(1, weight=0)

        self._st_reset_btn = ctk.CTkButton(
            reset_row,
            text=f"Reset {self._task_label()}",
            height=30,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.font, 12, "bold"),
            command=self._on_reset_stats,
        )
        self._st_reset_btn.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        self._st_reset_all_btn = ctk.CTkButton(
            reset_row,
            text="All",
            width=54,
            height=30,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT_DIM,
            font=(self.font, 11, "bold"),
            command=self._on_reset_all_stats,
        )
        self._st_reset_all_btn.grid(row=0, column=1, sticky="e")

    def _st_make_stat_row(
        self,
        parent: tk.Misc,
        label: str,
        initial_value: str,
        pady: tuple[int, int] = (1, 0),
    ) -> ctk.CTkLabel:
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", pady=pady)
        ctk.CTkLabel(
            row,
            text=label,
            height=17,
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(side="left")
        val_lbl = ctk.CTkLabel(
            row,
            text=initial_value,
            height=17,
            font=(self.font, 12, "bold"),
            text_color=theme.TEXT,
            anchor="e",
        )
        val_lbl.pack(side="right")
        return val_lbl

    def _st_set_active_slot(self, slot: str) -> None:
        if not getattr(self, "_st_built", False):
            return
        clean = str(slot or "").strip()
        if clean:
            theme.set_cfg(self._st_active_slot_chip, fg_color=theme.CHIP_BLUE_BG)
            theme.set_cfg(self._st_active_slot_lbl, text=clean, text_color=theme.BLUE_FG)
        else:
            theme.set_cfg(self._st_active_slot_chip, fg_color=theme.CARD_2)
            theme.set_cfg(self._st_active_slot_lbl, text="—", text_color=theme.TEXT_DIM)

    def _st_set_move_status(self, status: str) -> None:
        if not getattr(self, "_st_built", False):
            return
        clean = str(status or "").strip()
        if clean:
            if len(clean) > 36:
                clean = clean[:35] + "…"
            theme.set_cfg(self._st_move_lbl, text=clean, text_color=theme.TEXT)
            theme.set_cfg(self._st_am_action_lbl, text=clean, text_color=theme.TEXT)
        else:
            theme.set_cfg(self._st_move_lbl, text="—", text_color=theme.TEXT_DIM)
            theme.set_cfg(self._st_am_action_lbl, text="—", text_color=theme.TEXT_DIM)

    @staticmethod
    def _st_format_duration(seconds: float) -> str:
        total = max(0, int(seconds))
        hrs, rem = divmod(total, 3600)
        mins, secs = divmod(rem, 60)
        return f"{hrs:02d}:{mins:02d}:{secs:02d}"

    def _st_update_runtime_labels(self) -> None:
        if not getattr(self, "_st_built", False):
            return
        task_val = self._active_task_value()
        total_sec = self.controller.get_total_runtime_sec(task_val)
        theme.set_cfg(
            self._st_runtime_lbl,
            text=self._st_format_duration(total_sec),
        )
        if self._running:
            sess_sec = self.controller.get_session_elapsed()
            if sess_sec <= 0.0 and self._runtime_fallback_start is not None:
                sess_sec = max(0.0, time.monotonic() - self._runtime_fallback_start)
            theme.set_cfg(
                self._st_session_lbl,
                text=self._st_format_duration(sess_sec),
            )
            if not self._st_session_row.winfo_manager():
                self._st_session_row.pack(fill="x", pady=(1, 0))
        else:
            if self._st_session_row.winfo_manager():
                self._st_session_row.pack_forget()

    def _start_runtime_timer(self) -> None:
        if not getattr(self, "_st_built", False):
            return
        self._stop_runtime_timer()
        self._runtime_fallback_start = time.monotonic()
        self._st_update_runtime_labels()
        try:
            self._runtime_after_id = self.after(1000, self._tick_runtime)
        except Exception:
            self._runtime_after_id = None

    def _stop_runtime_timer(self) -> None:
        after_id = getattr(self, "_runtime_after_id", None)
        if after_id is not None:
            try:
                self.after_cancel(after_id)
            except Exception:
                pass
            self._runtime_after_id = None
        self._runtime_fallback_start = None
        if getattr(self, "_st_built", False) and hasattr(self, "_st_session_row"):
            try:
                if self._st_session_row.winfo_exists() and self._st_session_row.winfo_manager():
                    self._st_session_row.pack_forget()
            except Exception:
                pass

    def _tick_runtime(self) -> None:
        prev_id = getattr(self, "_runtime_after_id", None)
        self._runtime_after_id = None
        if prev_id is not None:
            try:
                self.after_cancel(prev_id)
            except Exception:
                pass
        if not self._running or not getattr(self, "_st_built", False):
            return
        try:
            if not self.winfo_exists() or not self._st_runtime_lbl.winfo_exists():
                return
        except Exception:
            return

        self._st_update_runtime_labels()

        try:
            self._runtime_after_id = self.after(1000, self._tick_runtime)
        except Exception:
            self._runtime_after_id = None

    def _st_on_fi_view_changed(self, _value: str) -> None:
        self._st_render_fishing_items(
            self._st_fi_last_history,
            self._st_fi_last_items,
            total_catches=self._st_fi_last_total_catches,
            force=True,
        )

    def _st_update_fishing_history(
        self,
        history: list[tuple[str, str, int]] | None,
        items_total: dict[str, int] | None = None,
        *,
        total_catches: int | None = None,
    ) -> None:
        self._st_render_fishing_items(history, items_total, total_catches=total_catches)

    def _st_render_fishing_items(
        self,
        history: list[tuple[str, str, int]] | None,
        items_total: dict[str, int] | None = None,
        *,
        total_catches: int | None = None,
        force: bool = False,
    ) -> None:
        """Render Caught Items in `Recent` (capped to latest 50 rows) or `Summary` (totals per item)."""
        if not getattr(self, "_st_built", False) or not hasattr(self, "_st_fi_items_scroll"):
            return

        entries: list[tuple[str, str, int]] = []
        if isinstance(history, (list, tuple)):
            for entry in history:
                if not isinstance(entry, (list, tuple)) or len(entry) < 3:
                    continue
                ts_txt = str(entry[0] or "").strip()
                name = str(entry[1] or "").strip()
                try:
                    qty = int(entry[2])
                except (TypeError, ValueError):
                    qty = 0
                if name:
                    entries.append((ts_txt, name, max(0, qty)))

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

        self._st_fi_last_history = entries
        self._st_fi_last_items = clean_items
        eff_catches = (
            max(0, int(total_catches))
            if total_catches is not None
            else len(entries)
        )
        self._st_fi_last_total_catches = eff_catches

        mode = self._st_fi_view_var.get() if hasattr(self, "_st_fi_view_var") else "Recent"
        if mode == "Summary":
            sorted_items = sorted(clean_items.items(), key=lambda kv: (-kv[1], kv[0].lower()))
            snapshot: Any = ("Summary", tuple(sorted_items))
        else:
            visible_entries = entries[-_FISHING_RECENT_RENDER_LIMIT:]
            snapshot = ("Recent", eff_catches, len(entries), tuple(visible_entries))

        if not force and snapshot == self._st_fi_history_snapshot:
            return
        self._st_fi_history_snapshot = snapshot

        box = self._st_fi_items_scroll
        for child in box.winfo_children():
            child.destroy()

        if mode == "Summary":
            item_types = len(clean_items)
            theme.set_cfg(
                self._st_fi_items_total_lbl,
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
                self._st_fi_items_total_lbl,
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

            # Render newest first (capped to latest 50 rows so long sessions stay fast)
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

        # Keep viewport scrolled to top whenever the list updates
        try:
            canvas = getattr(box, "_parent_canvas", None)
            if canvas is not None:
                canvas.yview_moveto(0.0)
        except Exception:
            pass

    def refresh_live_status_from_json(self, *, reload_from_disk: bool = True) -> None:
        """Read saved stats from `data/farm_stats.json` and render them in Live Status."""
        if not self.controller.available or not getattr(self, "_st_built", False):
            return
        stats = self.controller.get_saved_stats(reload_from_disk=reload_from_disk)
        if stats is None:
            return

        # Switch Hit saved stats
        sh = stats.switch_hit
        theme.set_cfg(self._st_swings_lbl, text=f"{sh.swings:,}")
        theme.set_cfg(self._st_loops_lbl, text=f"{sh.loops:,}")
        if not self._running:
            theme.set_cfg(self._st_hps_lbl, text=f"{sh.last_hits_per_sec:.1f}")
        kills_txt = (
            f"{sh.kills:,}  ({sh.avg_ttk:.1f}s)"
            if (sh.kills > 0 and sh.avg_ttk > 0.0)
            else f"{sh.kills:,}"
        )
        theme.set_cfg(self._st_kills_lbl, text=kills_txt)

        # Fishing saved stats
        fi = stats.fishing
        theme.set_cfg(self._st_casts_lbl, text=f"{fi.casts:,}")
        if fi.casts > 0:
            pct = round((fi.catches / fi.casts) * 100)
            catches_txt = f"{fi.catches:,}  ({pct}%)"
        else:
            catches_txt = f"{fi.catches:,}"
        theme.set_cfg(self._st_catches_lbl, text=catches_txt)
        self._st_render_fishing_items(
            fi.history_tuples(),
            fi.items_total,
            total_catches=fi.catches,
        )

        # Auto Mine saved stats
        am = stats.auto_mine
        theme.set_cfg(self._st_ores_mined_lbl, text=f"{am.ores_mined:,}")
        if not self._running:
            theme.set_cfg(self._st_ores_vis_lbl, text="0")
            self._st_set_active_slot("")
            self._st_set_move_status("")
            saved_state = stats.last_state_for(self._active_task_value())
            theme.set_cfg(
                self._st_state_lbl,
                text=saved_state if saved_state and saved_state != "Stopped" else "Idle",
            )
            theme.set_cfg(
                self._st_sync_badge_lbl,
                text="● Saved",
                text_color=theme.TEXT_DIM,
            )

        self._st_update_runtime_labels()

    def _on_reset_stats(self) -> None:
        """Reset only the currently active Farm task in Engine + JSON."""
        if not self.controller.available:
            return
        task_val = self._active_task_value()
        task_name = self._task_label()
        self.controller.reset_stats(task_val)
        if not getattr(self, "_st_built", False):
            return
        self._st_fi_history_snapshot = None
        if self._running:
            self._runtime_fallback_start = time.monotonic()
        self.refresh_live_status_from_json(reload_from_disk=False)
        if hasattr(self.app, "show_toast"):
            self.app.show_toast(f"Reset {task_name} stats.", kind="ok")

    def _on_reset_all_stats(self) -> None:
        """Reset all Farm tasks (Switch Hit, Fishing, Auto Mine) in Engine + JSON."""
        if not self.controller.available:
            return
        self.controller.reset_stats(None)
        if not getattr(self, "_st_built", False):
            return
        self._st_fi_history_snapshot = None
        if self._running:
            self._runtime_fallback_start = time.monotonic()
        self.refresh_live_status_from_json(reload_from_disk=False)
        if hasattr(self.app, "show_toast"):
            self.app.show_toast("Reset all Farm stats.", kind="ok")

    def _sync_status_group(self) -> None:
        """Toggle Switch Hit / Fishing / Auto Mine stats group in `self.status_panel`."""
        if not getattr(self, "_st_built", False):
            return
        target_group = self._active_task_value()
        if target_group not in ("switch_hit", "fishing", "auto_mine"):
            target_group = "switch_hit"
        if hasattr(self, "_st_reset_btn"):
            theme.set_cfg(self._st_reset_btn, text=f"Reset {self._task_label()}")
        if self._st_shown_group != target_group:
            self._st_shown_group = target_group
            self._st_sh_group.grid_forget()
            self._st_fi_group.grid_forget()
            self._st_am_group.grid_forget()
            if target_group == "switch_hit":
                self._st_sh_group.grid(row=0, column=0, sticky="ew")
            elif target_group == "fishing":
                self._st_fi_group.grid(row=0, column=0, sticky="ew")
            else:
                self._st_am_group.grid(row=0, column=0, sticky="ew")
        self._st_update_runtime_labels()
        if not self._running:
            self.refresh_live_status_from_json(reload_from_disk=True)

    # ------------------------------------------------------------------
    # Task switching & config propagation
    # ------------------------------------------------------------------

    def _sync_task_panel(self) -> None:
        if not self.controller.available:
            return
        self.task_seg_var.set(self._task_label())
        val = self._active_task_value()
        self.switch_hit_panel.grid_forget()
        self.fishing_panel.grid_forget()
        self.auto_mine_panel.grid_forget()
        if val == "fishing":
            self.fishing_panel.grid(row=0, column=0, sticky="nsew")
        elif val == "auto_mine":
            self.auto_mine_panel.grid(row=0, column=0, sticky="nsew")
        else:
            self.switch_hit_panel.grid(row=0, column=0, sticky="nsew")
        self._sync_status_group()
        self._refresh_start_button_state()

    def _on_task_changed(self, value: str) -> None:
        if not self.controller.available:
            return
        if self._running:
            self.task_seg_var.set(self._task_label())
            return
        self.controller.active_task = self._task_mode_from_label(value)
        self._sync_task_panel()
        self._on_config_changed()

    def _on_toggle_start(self) -> None:
        if not self.controller.available:
            return
        if self._running or self.controller.is_running():
            self.controller.stop()
        else:
            self.controller.start()

    def _on_only_focused_changed(self) -> None:
        if not self.controller.available:
            return
        self.controller.settings.only_when_roblox_focused = bool(
            self.only_focused_var.get()
        )
        self._on_config_changed()

    def _on_view_destroy(self, event: Any) -> None:
        if event.widget is self:
            self._cancel_debounced_save()

    def _cancel_debounced_save(self) -> None:
        after_id = self._save_after_id
        if after_id is not None:
            self._save_after_id = None
            try:
                self.after_cancel(after_id)
            except Exception:
                pass

    def _flush_debounced_save(self) -> None:
        self._save_after_id = None
        if not self.controller.available:
            return
        self.controller.save()

    def _on_config_changed(self) -> None:
        """Push live config to engine and schedule a 600ms debounced profile save."""
        if not self.controller.available or self._populating:
            return
        self.controller.push_config()
        self._cancel_debounced_save()
        try:
            if self.winfo_exists():
                self._save_after_id = self.after(
                    _SAVE_DEBOUNCE_MS, self._flush_debounced_save
                )
        except Exception:
            self._save_after_id = None

    # ------------------------------------------------------------------
    # Target client selection & window detection (hosted in Settings view)
    # ------------------------------------------------------------------

    def build_target_card(self, parent: tk.Misc) -> ctk.CTkFrame | None:
        """Build the Farm target window card inside the Settings view."""
        if not self.controller.available:
            return None

        self._ensure_safety_vars()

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
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
        ).pack(anchor="w")
        self._target_desc_lbl = ctk.CTkLabel(
            left,
            text=self._format_target_desc(),
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
        )
        self._target_desc_lbl.pack(anchor="w")

        ctk.CTkFrame(card, height=1, fg_color=theme.BORDER).pack(fill="x", padx=16)

        target_inner = ctk.CTkFrame(card, fg_color="transparent")
        target_inner.pack(fill="x", padx=16, pady=(12, 14))

        # Row A: Target dropdown + right-aligned window status
        row_a = ctk.CTkFrame(target_inner, fg_color="transparent")
        row_a.pack(fill="x", pady=(0, 10))

        ctk.CTkLabel(
            row_a,
            text="Target client:",
            font=(self.font, 12, "bold"),
            text_color=theme.TEXT,
        ).pack(side="left", padx=(0, 8))

        self.target_var = tk.StringVar(value=_FOCUSED_TARGET_LABEL)
        self.target_menu = ctk.CTkOptionMenu(
            row_a,
            values=[_FOCUSED_TARGET_LABEL],
            variable=self.target_var,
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
            font=(self.font, 12),
        )
        self.target_menu.pack(side="left")

        self.win_info_lbl = ctk.CTkLabel(
            row_a,
            text="No Roblox window detected",
            font=(self.font, 12),
            text_color=theme.CHIP_ERR_FG,
            anchor="e",
        )
        self.win_info_lbl.pack(side="right", padx=(10, 0))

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
            font=(self.font, 12),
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
            font=(self.font, 12),
            command=self._on_focus_window,
        ).pack(side="left", padx=(0, 16))

        self.only_focused_var = tk.BooleanVar(
            value=bool(self.controller.settings.only_when_roblox_focused)
        )
        self.only_focused_cb = ctk.CTkCheckBox(
            row_b,
            text="Only run when Roblox is focused",
            variable=self.only_focused_var,
            command=self._on_only_focused_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        )
        self.only_focused_cb.pack(side="left")

        # Row C: Auto-focus on Start checkbox (synced with Safety card)
        row_c = ctk.CTkFrame(target_inner, fg_color="transparent")
        row_c.pack(fill="x", pady=(0, 8))

        self._auto_focus_cb = ctk.CTkCheckBox(
            row_c,
            text=self._format_auto_focus_label(),
            variable=self._safety_auto_focus_var,
            command=self._safety_on_auto_focus_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        )
        self._auto_focus_cb.pack(side="left")

        # Row D: Info line
        ctk.CTkLabel(
            target_inner,
            text="ⓘ Input goes to the focused window. Only one client can be farmed at a time.",
            height=16,
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(anchor="w")

        self.refresh_targets()
        return card

    def refresh_targets(self) -> None:
        if not self.controller.available or self.target_menu is None or self.target_var is None:
            return

        with self.app._pids_lock:
            pids_snapshot = dict(self.app.pids)

        values: list[str] = [_FOCUSED_TARGET_LABEL]
        pid_map: dict[str, int | None] = {_FOCUSED_TARGET_LABEL: None}

        for acc in self.app.storage.accounts:
            pid = pids_snapshot.get(acc.id)
            if pid:
                label = f"{acc.label} (pid {pid})"
                if label in pid_map:
                    continue
                values.append(label)
                pid_map[label] = int(pid)

        self._target_pid_map = pid_map
        self.target_menu.configure(values=values)

        current_pid = self.controller.get_target_pid()
        matched_label: str | None = None
        if current_pid is not None:
            for lbl, mapped_pid in pid_map.items():
                if mapped_pid == current_pid:
                    matched_label = lbl
                    break

        if matched_label is not None:
            self.target_var.set(matched_label)
        else:
            self.target_var.set(_FOCUSED_TARGET_LABEL)
            if current_pid is not None:
                self.controller.set_target_pid(None)

        self._update_window_info()

    def _update_window_info(self) -> None:
        if not self.controller.available or self.win_info_lbl is None:
            return
        win = self.controller.detect_window()
        if win is not None:
            w = win.client_rect.width
            h = win.client_rect.height
            proc = win.process_name or "Roblox"
            self.win_info_lbl.configure(
                text=f"Window: {proc}  {w}×{h}",
                text_color=theme.TEXT_DIM,
            )
        else:
            self.win_info_lbl.configure(
                text="No Roblox window detected",
                text_color=theme.CHIP_ERR_FG,
            )

    def _on_target_changed(self, choice: str) -> None:
        if not self.controller.available:
            return
        pid = self._target_pid_map.get(choice)
        self.controller.set_target_pid(pid)
        self._update_window_info()

    def _on_detect_window(self) -> None:
        if not self.controller.available:
            return
        self._update_window_info()

    def _on_focus_window(self) -> None:
        if not self.controller.available:
            return
        if not self.controller.focus_target_window():
            self.app.show_toast("No matching Roblox window detected.", kind="warn")
        else:
            self._update_window_info()

    # ------------------------------------------------------------------
    # Public / shared hooks for controller messages and T5-T8
    # ------------------------------------------------------------------

    def _format_start_label(self) -> str:
        lbl = self.controller.get_hotkey_display("farm_toggle")
        return f"▶ Start  {lbl}" if lbl and lbl != "—" else "▶ Start"

    def _format_stop_label(self) -> str:
        lbl = self.controller.get_hotkey_display("farm_estop")
        return f"■ Stop  {lbl}" if lbl and lbl != "—" else "■ Stop"

    def _format_target_desc(self) -> str:
        lbl = self.controller.get_hotkey_display("farm_toggle")
        suffix = f" ({lbl})" if lbl and lbl != "—" else ""
        return f"Choose which Roblox window Farm targets and how focus behaves on Start{suffix}."

    def _format_auto_focus_label(self) -> str:
        lbl = self.controller.get_hotkey_display("farm_toggle")
        suffix = f" ({lbl})" if lbl and lbl != "—" else ""
        return f"Auto focus Roblox window on Start{suffix}"

    def refresh_hotkey_labels(self) -> None:
        """Refresh all UI labels referencing Farm Start/Stop and Emergency Stop hotkeys."""
        self._refresh_start_button_state()
        if hasattr(self, "_target_desc_lbl"):
            theme.set_cfg(self._target_desc_lbl, text=self._format_target_desc())
        if hasattr(self, "_auto_focus_cb"):
            theme.set_cfg(self._auto_focus_cb, text=self._format_auto_focus_label())

    def _refresh_start_button_state(self) -> None:
        if not self.controller.available:
            return
        if self._running:
            theme.set_cfg(
                self.start_btn,
                text=self._format_stop_label(),
                state="normal",
                fg_color=theme.RED,
                hover_color=theme.RED_HOVER,
                text_color="#FFFFFF",
            )
            if self._start_hint_lbl.winfo_manager():
                self._start_hint_lbl.pack_forget()
            return

        blocked = bool(self._start_blocked_reason) and self._is_switch_hit_active()
        if blocked:
            theme.set_cfg(
                self.start_btn,
                text=self._format_start_label(),
                state="disabled",
                fg_color=theme.CARD_2,
                hover_color=theme.CARD_2,
                text_color=theme.TEXT_DIM,
            )
            theme.set_cfg(self._start_hint_lbl, text=self._start_blocked_reason or "")
            if not self._start_hint_lbl.winfo_manager():
                self._start_hint_lbl.pack(side="right", padx=(0, 10))
        else:
            theme.set_cfg(
                self.start_btn,
                text=self._format_start_label(),
                state="normal",
                fg_color=theme.BLUE,
                hover_color=theme.BLUE_HOVER,
                text_color="#FFFFFF",
            )
            if self._start_hint_lbl.winfo_manager():
                self._start_hint_lbl.pack_forget()

    def set_start_blocked(self, reason: str | None) -> None:
        """Allow T5 to block Start with a dim hint when no slots are selected."""
        if not self.controller.available:
            return
        self._start_blocked_reason = reason
        self._refresh_start_button_state()

    def set_running_ui(self, running: bool, state_label: str = "") -> None:
        if not self.controller.available:
            return
        was_running = self._running
        self._running = bool(running)
        theme.set_cfg(self.task_seg, state="disabled" if self._running else "normal")

        if self._running:
            if state_label.startswith("Waiting for Roblox focus"):
                theme.set_cfg(self._status_pill_frame, fg_color=theme.CHIP_LCH_BG)
                theme.set_cfg(
                    self._status_pill_lbl,
                    text="● Waiting for focus",
                    text_color=theme.CHIP_LCH_FG,
                )
            else:
                theme.set_cfg(self._status_pill_frame, fg_color=theme.CHIP_RUN_BG)
                theme.set_cfg(
                    self._status_pill_lbl,
                    text="● Running",
                    text_color=theme.CHIP_RUN_FG,
                )
            if not was_running:
                self._start_runtime_timer()
            if getattr(self, "_st_built", False):
                if state_label:
                    theme.set_cfg(self._st_state_lbl, text=state_label)
                if hasattr(self, "_st_sync_badge_lbl"):
                    theme.set_cfg(
                        self._st_sync_badge_lbl,
                        text="● Live",
                        text_color=theme.CHIP_RUN_FG,
                    )
        else:
            theme.set_cfg(self._status_pill_frame, fg_color=theme.CHIP_IDL_BG)
            theme.set_cfg(
                self._status_pill_lbl,
                text="● Idle",
                text_color=theme.CHIP_IDL_FG,
            )
            self._stop_runtime_timer()
            if getattr(self, "_st_built", False):
                theme.set_cfg(self._st_state_lbl, text=state_label or "Idle")
                self._st_set_active_slot("")
                self._st_set_move_status("")
                if hasattr(self, "_st_sync_badge_lbl"):
                    theme.set_cfg(
                        self._st_sync_badge_lbl,
                        text="● Saved",
                        text_color=theme.TEXT_DIM,
                    )
                self._st_update_runtime_labels()

        self._refresh_start_button_state()

    def on_status(self, st: Any) -> None:
        if not self.controller.available:
            return
        running = bool(getattr(st, "running", False))
        state_label = str(getattr(st, "state_label", "") or "")
        self.set_running_ui(running, state_label)

        if not getattr(self, "_st_built", False):
            return

        theme.set_cfg(
            self._st_state_lbl,
            text=state_label or ("Running" if running else "Idle"),
        )

        # Read persisted JSON snapshot as source of truth, overlaid with live fields
        saved = self.controller.get_saved_stats(reload_from_disk=False)

        # Switch Hit stats
        active_slot = str(getattr(st, "active_slot", "") or "").strip() if running else ""
        total_swings = (
            saved.switch_hit.swings
            if saved is not None
            else int(getattr(st, "total_swings", 0) or 0)
        )
        total_loops = (
            saved.switch_hit.loops
            if saved is not None
            else int(getattr(st, "total_loops", 0) or 0)
        )
        hits_per_sec = (
            float(getattr(st, "hits_per_sec", 0.0) or 0.0)
            if running
            else (saved.switch_hit.last_hits_per_sec if saved is not None else 0.0)
        )
        kills = (
            saved.switch_hit.kills
            if saved is not None
            else int(getattr(st, "kills", 0) or 0)
        )
        avg_ttk = (
            saved.switch_hit.avg_ttk
            if saved is not None
            else float(getattr(st, "avg_ttk", 0.0) or 0.0)
        )
        move_status = str(getattr(st, "move_status", "") or "").strip() if running else ""

        self._st_set_active_slot(active_slot)
        theme.set_cfg(self._st_swings_lbl, text=f"{total_swings:,}")
        theme.set_cfg(self._st_loops_lbl, text=f"{total_loops:,}")
        theme.set_cfg(self._st_hps_lbl, text=f"{hits_per_sec:.1f}")
        kills_txt = f"{kills:,}  ({avg_ttk:.1f}s)" if (kills > 0 and avg_ttk > 0.0) else f"{kills:,}"
        theme.set_cfg(self._st_kills_lbl, text=kills_txt)
        self._st_set_move_status(move_status)

        # Fishing stats
        casts = (
            saved.fishing.casts
            if saved is not None
            else int(getattr(st, "fishing_loops", 0) or 0)
        )
        catches = (
            saved.fishing.catches
            if saved is not None
            else int(getattr(st, "fishing_catches", 0) or 0)
        )
        theme.set_cfg(self._st_casts_lbl, text=f"{casts:,}")
        if casts > 0:
            pct = round((catches / casts) * 100)
            catches_txt = f"{catches:,}  ({pct}%)"
        else:
            catches_txt = f"{catches:,}"
        theme.set_cfg(self._st_catches_lbl, text=catches_txt)

        if saved is not None:
            self._st_render_fishing_items(
                saved.fishing.history_tuples(),
                saved.fishing.items_total,
                total_catches=catches,
            )
        else:
            self._st_render_fishing_items(
                getattr(st, "fishing_item_history", None),
                getattr(st, "fishing_items", None),
                total_catches=catches,
            )

        stop_reason = str(getattr(st, "fishing_stop_reason", "") or "").strip()
        if running:
            self._last_fishing_stop_reason = ""
        elif stop_reason and stop_reason != self._last_fishing_stop_reason:
            self._last_fishing_stop_reason = stop_reason
            self.app.show_toast(
                f"Fishing stopped: {stop_reason}", kind="warn", duration_ms=6000
            )

        # Auto Mine stats
        ores_mined = (
            saved.auto_mine.ores_mined
            if saved is not None
            else int(getattr(st, "ores_mined", 0) or 0)
        )
        ores_vis = int(getattr(st, "ores_detected", 0) or 0) if running else 0
        theme.set_cfg(self._st_ores_mined_lbl, text=f"{ores_mined:,}")
        theme.set_cfg(self._st_ores_vis_lbl, text=f"{ores_vis:,}")

        self._st_update_runtime_labels()
        self._sync_status_group()

    def on_log(self, msg: str) -> None:
        """Farm logs are recorded in the main Activity tab."""
        return

    def on_test_result(self, found: bool, metrics: str) -> None:
        if not self.controller.available:
            return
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

    def on_mine_test_result(self, found: bool, metrics: str) -> None:
        if not self.controller.available:
            return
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

    def on_theme_changed(self) -> None:
        """Theme hook (all widgets in FarmView use adaptive CustomTkinter tokens)."""
        return

    def populate_from_config(self) -> None:
        """Sync all view widgets and active task tab from loaded `controller` config."""
        if not self.controller.available:
            return
        self._populating = True
        try:
            if self.only_focused_var is not None:
                self.only_focused_var.set(
                    bool(self.controller.settings.only_when_roblox_focused)
                )
            self._sh_populate()
            self._fi_populate()
            self._am_populate()
            self._safety_populate()
            self._sync_task_panel()
            self.refresh_live_status_from_json(reload_from_disk=True)
        finally:
            self._populating = False
