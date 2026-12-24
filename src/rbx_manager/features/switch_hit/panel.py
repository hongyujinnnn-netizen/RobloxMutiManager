"""Switch Hit UI panel and Live Status group."""

from __future__ import annotations

import tkinter as tk
from typing import Any

import customtkinter as ctk

from rbx_manager.ui.themes import base as theme
from rbx_manager.models import HOTBAR_KEYS
from rbx_manager.farm.base import PanelContext
from rbx_manager.features.switch_hit.config import (
    HIT_MODE_LABELS,
    MOVE_MODE_DESCRIPTIONS,
    MOVE_MODE_LABELS,
    SPEED_PRESETS_MS,
    HitMode,
    MoveMode,
    SwitchHitConfig,
    SwitchMethod,
)
from rbx_manager.features.switch_hit.stats import SwitchHitStats


class SwitchHitPanel:
    """FeaturePanel implementation for Switch Hit / Auto Monster Hunt."""

    def __init__(self, parent: tk.Misc, ctx: PanelContext) -> None:
        self._ctx = ctx
        self.controller = ctx.controller
        self.font = ctx.font
        self.frame = ctk.CTkFrame(parent, fg_color="transparent")
        self.frame.grid_columnconfigure(0, weight=1)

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
        self._start_blocked_reason: str | None = None

        self._build_cards()

    def _cfg(self) -> SwitchHitConfig:
        cfg = self.controller.get_feature_config("switch_hit")
        if isinstance(cfg, SwitchHitConfig):
            return cfg
        return SwitchHitConfig()

    def _sh_make_card(self, parent: tk.Misc) -> tuple[ctk.CTkFrame, ctk.CTkFrame]:
        if self._ctx.make_card is not None:
            return self._ctx.make_card(parent)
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
        if self._ctx.make_entry is not None:
            return self._ctx.make_entry(parent, textvariable, width=width, justify=justify)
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

    def _set_start_blocked(self, reason: str | None) -> None:
        self._start_blocked_reason = reason
        if self._ctx.set_start_blocked is not None:
            self._ctx.set_start_blocked(reason)

    def start_blocked_reason(self) -> str | None:
        return self._start_blocked_reason

    def _build_cards(self) -> None:
        # Card 1: Hotbar slots
        _, c1 = self._sh_make_card(self.frame)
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
        _, c2 = self._sh_make_card(self.frame)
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
        _, c3 = self._sh_make_card(self.frame)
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
        _, c4 = self._sh_make_card(self.frame)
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
        _, c5 = self._sh_make_card(self.frame)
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
        if self._ctx.build_safety_card is not None:
            self._sh_safety_card = self._ctx.build_safety_card(self.frame)

        self.sync_from_config()

    def _sh_notify_change(self) -> None:
        if self._sh_syncing:
            return
        self._ctx.on_config_changed()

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
            cfg = self._cfg()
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
            cfg = self._cfg()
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
        cfg = self._cfg()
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
            self._set_start_blocked("Select at least one hotbar slot")
        else:
            self._set_start_blocked(None)

    def _sh_toggle_slot(self, key: str) -> None:
        if not self.controller.available:
            return
        cfg = self._cfg()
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
        self._cfg().slots = list(self._HOTBAR_KEYS)
        self._sh_sync_slots_ui()
        self._sh_notify_change()

    def _sh_clear_slots(self) -> None:
        if not self.controller.available:
            return
        self._cfg().slots = []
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
        cfg = self._cfg()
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
        cfg = self._cfg()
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
        cfg = self._cfg()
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
        self._cfg().hit_mode = mode
        self._sh_notify_change()

    def _sh_step_clicks(self, delta: int) -> None:
        if not self.controller.available:
            return
        cfg = self._cfg()
        prev = int(cfg.clicks_per_slot)
        new_val = max(1, min(10, prev + delta))
        cfg.clicks_per_slot = new_val
        self._sh_clicks_var.set(str(new_val))
        if new_val != prev:
            self._sh_notify_change()

    def _sh_sync_coords_visibility(self) -> None:
        cfg = self._cfg()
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
        self._cfg().switch_method = method
        self._sh_sync_coords_visibility()
        self._sh_notify_change()

    def _sh_on_auto_detect_changed(self) -> None:
        if self._sh_syncing or not self.controller.available:
            return
        self._cfg().auto_detect_hotbar = bool(self._sh_auto_detect_var.get())
        self._sh_sync_coords_visibility()
        self._sh_notify_change()

    def _sh_sync_move_visibility(self) -> None:
        cfg = self._cfg()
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
        self._cfg().move_mode = mode
        self._sh_sync_move_visibility()
        self._sh_notify_change()

    def _sh_on_smart_camera_changed(self) -> None:
        if self._sh_syncing or not self.controller.available:
            return
        self._cfg().smart_camera = bool(self._sh_smart_cam_var.get())
        self._sh_notify_change()

    def _sh_on_avoid_landmarks_changed(self) -> None:
        if self._sh_syncing or not self.controller.available:
            return
        self._cfg().avoid_landmarks = bool(self._sh_avoid_lm_var.get())
        self._sh_sync_move_visibility()
        self._sh_notify_change()

    def _sh_on_hunt_mode_changed(self, label: str) -> None:
        if self._sh_syncing or not self.controller.available:
            return
        mode = self._sh_hunt_mode_by_label.get(label, "engage")
        self._cfg().hunt_mode = mode
        self._sh_sync_move_visibility()
        self._sh_notify_change()

    def _sh_on_aim_cursor_changed(self) -> None:
        if self._sh_syncing or not self.controller.available:
            return
        self._cfg().aim_cursor_at_target = bool(self._sh_aim_cursor_var.get())
        self._sh_notify_change()

    def sync_from_config(self) -> None:
        """Sync all Switch Hit panel widgets from the controller config."""
        if not self.controller.available or not getattr(self, "_sh_built", False):
            return
        cfg = self._cfg()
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


class SwitchHitStatusGroup:
    """FeatureStatusGroup implementation for Switch Hit live stats."""

    def __init__(self, parent: tk.Misc, ctx: PanelContext) -> None:
        self._ctx = ctx
        self.font = ctx.font
        self.frame = ctk.CTkFrame(parent, fg_color="transparent")

        slot_row = ctk.CTkFrame(self.frame, fg_color="transparent")
        slot_row.pack(fill="x", pady=(0, 2))
        ctk.CTkLabel(
            slot_row,
            text="Active slot",
            height=18,
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(side="left")
        self.active_slot_chip = ctk.CTkFrame(
            slot_row,
            fg_color=theme.CARD_2,
            corner_radius=6,
        )
        self.active_slot_chip.pack(side="right")
        self.active_slot_lbl = ctk.CTkLabel(
            self.active_slot_chip,
            text="—",
            height=16,
            font=("Consolas", 12, "bold"),
            text_color=theme.TEXT_DIM,
        )
        self.active_slot_lbl.pack(padx=8, pady=1)

        self.swings_lbl = self._make_stat_row("Swings", "0")
        self.loops_lbl = self._make_stat_row("Loops", "0")
        self.hps_lbl = self._make_stat_row("Hits / sec", "0.0")
        self.kills_lbl = self._make_stat_row("Kills", "0")

        move_row = ctk.CTkFrame(self.frame, fg_color="transparent")
        move_row.pack(fill="x", pady=(1, 0))
        ctk.CTkLabel(
            move_row,
            text="Move",
            height=17,
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(side="left", anchor="n")
        self.move_lbl = ctk.CTkLabel(
            move_row,
            text="—",
            height=17,
            font=(self.font, 12, "bold"),
            text_color=theme.TEXT_DIM,
            wraplength=175,
            justify="right",
            anchor="e",
        )
        self.move_lbl.pack(side="right", fill="x", expand=True, padx=(8, 0))

    def _make_stat_row(self, label: str, initial_value: str) -> ctk.CTkLabel:
        if self._ctx.make_stat_row is not None:
            return self._ctx.make_stat_row(self.frame, label, initial_value)
        row = ctk.CTkFrame(self.frame, fg_color="transparent")
        row.pack(fill="x", pady=(1, 0))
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

    def set_active_slot(self, slot: str) -> None:
        clean = str(slot or "").strip()
        if clean:
            theme.set_cfg(self.active_slot_chip, fg_color=theme.CHIP_BLUE_BG)
            theme.set_cfg(self.active_slot_lbl, text=clean, text_color=theme.BLUE_FG)
        else:
            theme.set_cfg(self.active_slot_chip, fg_color=theme.CARD_2)
            theme.set_cfg(self.active_slot_lbl, text="—", text_color=theme.TEXT_DIM)

    def set_move_status(self, status: str) -> None:
        clean = str(status or "").strip()
        if clean:
            if len(clean) > 36:
                clean = clean[:35] + "…"
            theme.set_cfg(self.move_lbl, text=clean, text_color=theme.TEXT)
        else:
            theme.set_cfg(self.move_lbl, text="—", text_color=theme.TEXT_DIM)

    def update_from_saved(self, saved_section: dict[str, Any]) -> None:
        sh = SwitchHitStats.from_dict(saved_section)
        theme.set_cfg(self.swings_lbl, text=f"{sh.swings:,}")
        theme.set_cfg(self.loops_lbl, text=f"{sh.loops:,}")
        theme.set_cfg(self.hps_lbl, text=f"{sh.last_hits_per_sec:.1f}")
        kills_txt = (
            f"{sh.kills:,}  ({sh.avg_ttk:.1f}s)"
            if (sh.kills > 0 and sh.avg_ttk > 0.0)
            else f"{sh.kills:,}"
        )
        theme.set_cfg(self.kills_lbl, text=kills_txt)

    def update_from_status(
        self, st: Any, saved_section: dict[str, Any], *, running: bool
    ) -> None:
        saved_sh = SwitchHitStats.from_dict(saved_section)
        fstats = getattr(st, "feature_stats", None) or {}
        flive = getattr(st, "feature_live", None) or {}
        is_mine = getattr(st, "task_mode", "") == "switch_hit"
        st_sh = SwitchHitStats.from_dict(fstats) if is_mine else saved_sh

        active_slot = (
            str(flive.get("active_slot", "") or "").strip()
            if (running and is_mine)
            else ""
        )
        total_swings = saved_sh.swings if saved_section else st_sh.swings
        total_loops = saved_sh.loops if saved_section else st_sh.loops
        hits_per_sec = (
            float(flive.get("hits_per_sec", 0.0) or 0.0)
            if (running and is_mine)
            else saved_sh.last_hits_per_sec
        )
        kills = saved_sh.kills if saved_section else st_sh.kills
        avg_ttk = saved_sh.avg_ttk if saved_section else st_sh.avg_ttk
        move_status = (
            str(getattr(st, "move_status", "") or "").strip()
            if (running and is_mine)
            else ""
        )

        self.set_active_slot(active_slot)
        theme.set_cfg(self.swings_lbl, text=f"{total_swings:,}")
        theme.set_cfg(self.loops_lbl, text=f"{total_loops:,}")
        theme.set_cfg(self.hps_lbl, text=f"{hits_per_sec:.1f}")
        kills_txt = (
            f"{kills:,}  ({avg_ttk:.1f}s)"
            if (kills > 0 and avg_ttk > 0.0)
            else f"{kills:,}"
        )
        theme.set_cfg(self.kills_lbl, text=kills_txt)
        self.set_move_status(move_status)
