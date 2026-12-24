"""AccountsView extracted from App shell."""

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
import theme
import theme_xmas
from ..dialogs import AccountDialog, GameDialog
from ..widgets import *


class AccountsView:
    def __init__(self, app: Any) -> None:
        self.app = app

    def _build_command_bar(self, row_idx: int = 0):
        """Top command bar: game icon + Place ID/preview + segmented server mode + Launch split button."""
        wrap = ctk.CTkFrame(self.app.content, fg_color="transparent")
        wrap.grid(row=row_idx, column=0, sticky="ew", padx=20, pady=(4, 12) if theme.is_xmas() else (16, 12))

        card = ctk.CTkFrame(
            wrap,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        card.pack(fill="x")

        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(
            fill="x",
            padx=16 if theme.is_xmas() else 12,
            pady=14 if theme.is_xmas() else 12,
        )

        if theme.is_xmas():
            self.app._add_frost_corners(card, corners=("tl", "tr", "bl", "br"), size=22, below=inner)

        # Game icon (48x48)
        self.app.game_icon_lbl = ctk.CTkLabel(inner, text="", image=self.app._game_icon_img)
        self.app.game_icon_lbl.pack(side="left", padx=(2 if theme.is_xmas() else 0, 12), pady=1)

        # Game name + Change button + clean stats line (no raw Place ID input box)
        place_col = ctk.CTkFrame(inner, fg_color="transparent")
        place_col.pack(side="left", fill="x", expand=True, padx=(0, 12))

        initial_pid = (
            self.app.storage.active_place_id
            or (self.app.storage.saved_games[0].place_id if self.app.storage.saved_games else "")
            or (self.app.storage.recent_places[0] if self.app.storage.recent_places else "")
        )
        self.app.place_var = tk.StringVar(value=initial_pid)
        self.app.place_var.trace_add("write", lambda *_: self._schedule_game_preview(immediate=True))

        title_row = ctk.CTkFrame(place_col, fg_color="transparent")
        title_row.pack(fill="x")

        self.app.game_name_lbl = ctk.CTkLabel(
            title_row,
            text=self._game_display_name(initial_pid) or "No game selected",
            font=(self.app.font, 15, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        )
        self.app.game_name_lbl.pack(side="left")
        self.app.game_name_lbl.bind("<Button-1>", lambda _e: self._show_game_picker_menu())

        self.app.btn_change_game = ctk.CTkButton(
            title_row,
            text="",
            image=theme.make_icon("chevron_down", theme.TEXT_DIM, size=13),
            width=24,
            height=24,
            corner_radius=7,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            command=self._show_game_picker_menu,
        )
        self.app.btn_change_game.pack(side="left", padx=(8, 0))

        self.app.game_meta_lbl = ctk.CTkLabel(
            place_col,
            text="Add a game in Settings to get started" if not initial_pid else "Loading game info…",
            font=(self.app.font, 12),
            text_color=theme.TEXT_DIM,
            anchor="w",
        )
        self.app.game_meta_lbl.pack(fill="x", pady=(3, 0))

        # Segmented server mode control (Idea #3)
        seg_wrap = ctk.CTkFrame(inner, fg_color="transparent")
        seg_wrap.pack(side="left", padx=(0, 12))
        self.app.server_seg_var = tk.StringVar(value="Auto")
        self.app.server_seg = ctk.CTkSegmentedButton(
            seg_wrap,
            values=["Auto", "Random", "Lowest", "Same"],
            variable=self.app.server_seg_var,
            command=self.app._on_server_mode_changed,
            height=34,
            corner_radius=8,
            fg_color=theme.XMAS_SEG_BG if theme.is_xmas() else theme.CARD_2,
            selected_color=theme.accent("segment_selected"),
            selected_hover_color=theme.accent_hover("segment_selected"),
            unselected_color=theme.XMAS_SEG_BG if theme.is_xmas() else theme.CARD_2,
            unselected_hover_color=theme.HOVER,
            text_color=theme.TEXT,
            font=(self.app.font, 12, "bold"),
        )
        self.app.server_seg.pack(pady=(9, 0) if theme.is_xmas() else (0, 0))
        if theme.is_xmas():
            self.app._xmas_seg_bow = ctk.CTkLabel(
                seg_wrap,
                text="",
                width=34,
                height=15,
                fg_color="transparent",
                image=theme_xmas.make_seg_bow(
                    34,
                    15,
                    top_bg=theme.resolve(theme.CARD),
                    rim_bg=theme.resolve(theme.CARD),
                    bottom_bg=theme.XMAS_GOLD,
                    split_y=9,
                    rim_h=0,
                ),
            )
            seg_wrap.bind("<Configure>", lambda _e: self.app.root.after_idle(self.app._sync_xmas_server_seg), add="+")
            self.app._sync_xmas_server_seg()
            self.app.root.after(60, self.app._sync_xmas_server_seg)

        # Primary Split Button: "▶ Launch all" + "▾" (Idea #4)
        launch_bg = theme.accent("launch")
        launch_hov = theme.accent_hover("launch")
        split = ctk.CTkFrame(inner, fg_color=launch_bg, corner_radius=8)
        split.pack(side="right", padx=(0, 2 if theme.is_xmas() else 0))

        btn_pady = (7, 3) if theme.is_xmas() else 2
        self.app.btn_launch_all = ctk.CTkButton(
            split,
            text=" Launch all     " if theme.is_xmas() else " Launch all",
            image=(
                theme_xmas.make_sleigh_icon(18)
                if theme.is_xmas()
                else theme.make_icon("play", "#FFFFFF", size=14)
            ),
            compound="left",
            height=32,
            corner_radius=8,
            fg_color=launch_bg,
            hover_color=launch_hov,
            text_color="#FFFFFF",
            font=(self.app.font, 13, "bold"),
            command=self.app.launch_all,
        )
        self.app.btn_launch_all.pack(side="left", padx=(2, 0), pady=btn_pady)
        if theme.is_xmas():
            spk = ctk.CTkLabel(
                self.app.btn_launch_all,
                text="",
                width=14,
                height=14,
                fg_color=launch_bg,
                image=theme_xmas.make_sparkle_icon(14, theme_xmas.XMAS_GOLD_LIGHT),
            )
            spk.place(relx=1.0, rely=0.50, anchor="e", x=-8)
            theme_xmas.bind_passthrough(spk, self.app.btn_launch_all)

        ctk.CTkFrame(
            split,
            width=1,
            height=18,
            fg_color="#236140" if theme.is_xmas() else "#16A34A",
        ).pack(side="left", pady=(10, 6) if theme.is_xmas() else 8)

        self.app.btn_launch_menu = ctk.CTkButton(
            split,
            text="",
            image=theme.make_icon("chevron_down", "#FFFFFF", size=13),
            width=30 if theme.is_xmas() else 28,
            height=32,
            corner_radius=8,
            fg_color=launch_bg,
            hover_color=launch_hov,
            command=self._show_launch_split_menu,
        )
        self.app.btn_launch_menu.pack(side="left", padx=(0, 2), pady=btn_pady)

        if theme.is_xmas():
            card_bg = theme.resolve(theme.CARD)
            cap_h = 12
            snow_btn = ctk.CTkLabel(
                split,
                text="",
                width=168,
                height=cap_h,
                fg_color="transparent",
                image=theme_xmas.make_snow_cap(
                    168,
                    cap_h,
                    corner="split",
                    bg_color=launch_bg,
                    outer_bg=card_bg,
                    radius=8,
                ),
            )
            snow_btn.place(x=0, y=0, anchor="nw")
            snow_btn.lift()
            self.app._xmas_launch_cap_w = 168

            def _sync_launch_cap(ev=None) -> None:
                try:
                    scale = ctk.ScalingTracker.get_widget_scaling(split) or 1.0
                    raw_w = getattr(ev, "width", 0) or split.winfo_width()
                    sw = int(round(raw_w / scale))
                except Exception:
                    return
                if sw < 60 or abs(sw - self.app._xmas_launch_cap_w) < 1:
                    return
                self.app._xmas_launch_cap_w = sw
                cap_img = theme_xmas.make_snow_cap(
                    sw,
                    cap_h,
                    corner="split",
                    bg_color=launch_bg,
                    outer_bg=card_bg,
                    radius=8,
                )
                theme.set_cfg(snow_btn, width=sw, image=cap_img)
                snow_btn.lift()

            def _on_launch_cap_click(ev) -> None:
                try:
                    w_now = int(split.winfo_width() or self.app._xmas_launch_cap_w)
                    scale = ctk.ScalingTracker.get_widget_scaling(split) or 1.0
                    menu_zone = int(round(34 * scale))
                    if ev.x >= max(0, w_now - menu_zone):
                        self._show_launch_split_menu()
                    else:
                        self.app.launch_all()
                except Exception:
                    pass

            split.bind("<Configure>", _sync_launch_cap, add="+")
            snow_btn.bind("<Button-1>", _on_launch_cap_click)
            self.app.root.after_idle(_sync_launch_cap)

    def _build_accounts_view(self):
        view = ctk.CTkFrame(self.app.views_container, fg_color="transparent")
        view.grid_columnconfigure(0, weight=1)
        view.grid_rowconfigure(1, weight=1)
        self.app._views["accounts"] = view

        # Toolbar: Title + Search + Hop / Rejoin / Add account
        toolbar = ctk.CTkFrame(view, fg_color="transparent")
        toolbar.grid(row=0, column=0, sticky="ew", padx=20, pady=(0, 10))

        ctk.CTkLabel(
            toolbar, text="Accounts", font=(self.app.font, 16, "bold"), text_color=theme.TEXT
        ).pack(side="left")

        self.app.search_entry = ctk.CTkEntry(
            toolbar,
            placeholder_text="Search accounts…",
            width=220,
            height=32,
            corner_radius=8,
            fg_color=theme.CARD_2,
            border_color=theme.BORDER,
            border_width=1,
            font=(self.app.font, 12),
        )
        self.app.search_entry.pack(side="left", padx=(16, 0))
        self.app.search_entry.bind("<KeyRelease>", self._on_accounts_search_key)
        if theme.is_xmas():
            sf = ctk.CTkLabel(
                self.app.search_entry,
                text="",
                width=16,
                height=16,
                fg_color=theme.CARD_2,
                image=theme_xmas.make_snowflake_icon(14, theme.XMAS_ICE_FG),
            )
            sf.place(relx=1.0, rely=0.5, anchor="e", x=-8)
            sf.bind("<Button-1>", lambda _e: self.app.search_entry.focus_set())

        self.app.btn_add = ctk.CTkButton(
            toolbar,
            text=" + Add account" if theme.is_xmas() else " Add account",
            image=(
                theme_xmas.make_gift(18)
                if theme.is_xmas()
                else theme.make_icon("plus", "#FFFFFF", size=15)
            ),
            compound="left",
            height=34,
            corner_radius=8,
            fg_color=theme.accent("primary"),
            hover_color=theme.accent_hover("primary"),
            border_width=1 if theme.is_xmas() else 0,
            border_color="#CE4B53" if theme.is_xmas() else theme.accent("primary"),
            text_color="#FFFFFF",
            font=(self.app.font, 13, "bold"),
            command=self.add_account,
        )
        self.app.btn_add.pack(side="right")
        if theme.is_xmas():
            add_cap = ctk.CTkLabel(
                self.app.btn_add,
                text="",
                width=54,
                height=13,
                fg_color="transparent",
                image=theme_xmas.make_snow_cap(
                    54,
                    13,
                    corner="tr",
                    bg_color=theme.XMAS_RED,
                    outer_bg=theme.resolve(theme.BG),
                    border_color="#CE4B53",
                    radius=8,
                ),
            )
            add_cap.place(relx=1.0, rely=0.0, anchor="ne", x=0, y=0)
            theme_xmas.bind_passthrough(add_cap, self.app.btn_add)

        self.app.btn_rejoin = ctk.CTkButton(
            toolbar,
            text=" Rejoin",
            image=theme.make_icon("rejoin", theme.XMAS_ICE_FG if theme.is_xmas() else theme.CYAN_FG, size=15),
            compound="left",
            height=34,
            corner_radius=8,
            fg_color=theme.XMAS_ICE if theme.is_xmas() else theme.CARD_2,
            hover_color=theme.XMAS_ICE_HOVER if theme.is_xmas() else theme.CHIP_CYAN_BG,
            border_width=1,
            border_color="#46728A" if theme.is_xmas() else theme.BORDER,
            text_color="#FFFFFF" if theme.is_xmas() else theme.TEXT,
            font=(self.app.font, 13, "bold"),
            command=self.app.rejoin,
        )
        self.app.btn_rejoin.pack(side="right", padx=(0, 8))
        self.app._rejoin_tooltip = _Tooltip(self.app.btn_rejoin, "Rejoin last server", self.app.font)

        self.app.btn_hop = ctk.CTkButton(
            toolbar,
            text=" Hop selected",
            image=theme.make_icon("hop", "#FFFFFF" if theme.is_xmas() else theme.PURPLE_FG, size=15),
            compound="left",
            height=34,
            corner_radius=8,
            fg_color=theme.XMAS_BURGUNDY if theme.is_xmas() else theme.CARD_2,
            hover_color=theme.XMAS_BURGUNDY_HOVER if theme.is_xmas() else theme.CHIP_PURPLE_BG,
            border_width=1,
            border_color="#A8444B" if theme.is_xmas() else theme.BORDER,
            text_color="#FFFFFF" if theme.is_xmas() else theme.TEXT,
            font=(self.app.font, 13, "bold"),
            command=self.app.hop_server,
        )
        self.app.btn_hop.pack(side="right", padx=(0, 8))
        self.app._hop_tooltip = _Tooltip(self.app.btn_hop, "Hop selected", self.app.font)

        # Accounts Card (Header + Scrollable rows)
        list_card = ctk.CTkFrame(
            view,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        list_card.grid(row=1, column=0, sticky="nsew", padx=20, pady=(0, 16))
        list_card.grid_columnconfigure(0, weight=1)
        list_card.grid_rowconfigure(2, weight=1)

        # Table header
        if theme.is_xmas():
            hdr_h = 42
            hdr_bg_hex = "#1A2C26"
            self.app._table_hdr = ctk.CTkFrame(list_card, fg_color=hdr_bg_hex, corner_radius=0, height=hdr_h)
            self.app._table_hdr.grid(row=0, column=0, sticky="ew")
            self.app._table_hdr.grid_propagate(False)
            self.app._table_hdr.grid_rowconfigure(0, weight=1)
            # Match row column alignment (accounts_scroll padx=4 + row padx=6 = 10px left, +16 scrollbar = 26px right)
            self.app._table_hdr.grid_columnconfigure(0, minsize=46, weight=0)
            self.app._table_hdr.grid_columnconfigure(1, minsize=200, weight=1)
            self.app._table_hdr.grid_columnconfigure(2, minsize=150, weight=0)
            self.app._table_hdr.grid_columnconfigure(3, minsize=86, weight=0)
            self.app._table_hdr.grid_columnconfigure(4, minsize=142, weight=0)
            self.app._table_hdr.grid_columnconfigure(5, minsize=182, weight=0)

            self.app._xmas_tbl_hdr_w = 880
            hdr_bg_lbl = ctk.CTkLabel(
                self.app._table_hdr,
                text="",
                height=hdr_h,
                fg_color="transparent",
                image=theme_xmas.make_frosted_table_header(
                    self.app._xmas_tbl_hdr_w,
                    hdr_h,
                    header_bg=hdr_bg_hex,
                    outer_bg=theme.resolve(theme.BG),
                    border_color=theme.resolve(theme.BORDER),
                    radius=12,
                ),
            )
            hdr_bg_lbl.place(x=0, y=0, relwidth=1.0, relheight=1.0)

            def _sync_tbl_hdr_bg(ev=None) -> None:
                try:
                    scale = ctk.ScalingTracker.get_widget_scaling(self.app._table_hdr) or 1.0
                    raw_w = getattr(ev, "width", 0) or self.app._table_hdr.winfo_width()
                    hw = int(round(raw_w / scale))
                except Exception:
                    return
                if hw < 120 or abs(hw - self.app._xmas_tbl_hdr_w) < 2:
                    return
                self.app._xmas_tbl_hdr_w = hw
                img = theme_xmas.make_frosted_table_header(
                    hw,
                    hdr_h,
                    header_bg=hdr_bg_hex,
                    outer_bg=theme.resolve(theme.BG),
                    border_color=theme.resolve(theme.BORDER),
                    radius=12,
                )
                theme.set_cfg(hdr_bg_lbl, width=hw, image=img)

            self.app._table_hdr.bind("<Configure>", _sync_tbl_hdr_bg, add="+")
            self.app.root.after_idle(_sync_tbl_hdr_bg)

            self.app.select_all_var = tk.BooleanVar(value=False)
            cb_all = ctk.CTkCheckBox(
                self.app._table_hdr,
                text="",
                width=20,
                height=20,
                checkbox_width=18,
                checkbox_height=18,
                corner_radius=4,
                variable=self.app.select_all_var,
                command=self._toggle_select_all,
                bg_color=hdr_bg_hex,
                fg_color=theme.BLUE,
                hover_color=theme.BLUE_HOVER,
                border_color="#98ACA5",
            )
            cb_all.grid(row=0, column=0, sticky="w", padx=(16, 8))
            cb_all.lift()

            self.app._hdr_labels: dict[int, ctk.CTkLabel] = {}
            for col_idx, col_name in ((1, "Account"), (2, "Server"), (3, "Session"), (4, "Status")):
                lbl = ctk.CTkLabel(
                    self.app._table_hdr,
                    text=col_name,
                    font=(self.app.font, 12, "bold"),
                    text_color="#B2C6BE",
                    fg_color=hdr_bg_hex,
                    anchor="w",
                )
                lbl.grid(row=0, column=col_idx, sticky="w", padx=4)
                lbl.lift()
                self.app._hdr_labels[col_idx] = lbl

            self.app.accounts_scroll = ctk.CTkScrollableFrame(
                list_card, fg_color="transparent", corner_radius=0
            )
            self.app.accounts_scroll.grid(row=2, column=0, sticky="nsew", padx=4, pady=4)
            self.app.accounts_scroll.grid_columnconfigure(0, weight=1)
            theme.enable_smooth_scroll(self.app.accounts_scroll)
            self.app._add_frost_corners(list_card, corners=("bl", "br"), size=24, below=self.app.accounts_scroll)
        else:
            self.app._table_hdr = ctk.CTkFrame(list_card, fg_color="transparent", height=36)
            self.app._table_hdr.grid(row=0, column=0, sticky="ew", padx=(10, 26), pady=(6, 4))
            self._apply_table_cols(self.app._table_hdr)

            self.app.select_all_var = tk.BooleanVar(value=False)
            ctk.CTkCheckBox(
                self.app._table_hdr,
                text="",
                width=20,
                checkbox_width=18,
                checkbox_height=18,
                corner_radius=4,
                variable=self.app.select_all_var,
                command=self._toggle_select_all,
                fg_color=theme.BLUE,
                hover_color=theme.BLUE_HOVER,
            ).grid(row=0, column=0, sticky="w", padx=(6, 8))

            self.app._hdr_labels: dict[int, ctk.CTkLabel] = {}
            for col_idx, col_name in ((1, "Account"), (2, "Server"), (3, "Session"), (4, "Status")):
                lbl = ctk.CTkLabel(
                    self.app._table_hdr,
                    text=col_name,
                    font=(self.app.font, 12, "bold"),
                    text_color=theme.TEXT_DIM,
                    anchor="w",
                )
                lbl.grid(row=0, column=col_idx, sticky="w", padx=4)
                self.app._hdr_labels[col_idx] = lbl

            ctk.CTkFrame(
                list_card,
                height=1,
                corner_radius=0,
                fg_color=theme.BORDER,
            ).grid(row=1, column=0, sticky="ew", padx=1)

            self.app.accounts_scroll = ctk.CTkScrollableFrame(
                list_card, fg_color="transparent", corner_radius=0
            )
            self.app.accounts_scroll.grid(row=2, column=0, sticky="nsew", padx=4, pady=4)
            self.app.accounts_scroll.grid_columnconfigure(0, weight=1)
            theme.enable_smooth_scroll(self.app.accounts_scroll)

    def _status_chip_style(self, status: str) -> tuple[tuple[str, str], tuple[str, str], str]:
        if status == RUNNING:
            return theme.CHIP_RUN_BG, theme.CHIP_RUN_FG, "●  Running"
        if status == LAUNCHING:
            return theme.CHIP_LCH_BG, theme.CHIP_LCH_FG, "●  Launching"
        if status == EXPIRED:
            return theme.CHIP_ERR_BG, theme.CHIP_ERR_FG, "●  Cookie expired"
        if status == ERROR:
            return theme.CHIP_ERR_BG, theme.CHIP_ERR_FG, "●  Error"
        return theme.CHIP_IDL_BG, theme.CHIP_IDL_FG, "●  Idle"

    def _on_accounts_search_key(self, _event=None):
        q = self.app.search_entry.get().strip().lower() if hasattr(self.app, "search_entry") else ""
        if q == self.app._last_accounts_query:
            if self.app._accounts_search_after_id is not None:
                try:
                    self.app.root.after_cancel(self.app._accounts_search_after_id)
                except Exception:
                    pass
                self.app._accounts_search_after_id = None
            return
        if self.app._accounts_search_after_id is not None:
            try:
                self.app.root.after_cancel(self.app._accounts_search_after_id)
            except Exception:
                pass
        self.app._accounts_search_after_id = self.app.root.after(150, self._apply_accounts_search)

    def _apply_accounts_search(self):
        self.app._accounts_search_after_id = None
        q = self.app.search_entry.get().strip().lower() if hasattr(self.app, "search_entry") else ""
        if q == self.app._last_accounts_query:
            return
        self.app._last_accounts_query = q
        self._refresh_accounts()

    def _toggle_select_all(self):
        if self.app.select_all_var.get():
            self.app.selected_ids = {a.id for a in self._filtered_accounts()}
        else:
            self.app.selected_ids.clear()
        for acc_id, refs in self.app._row_widgets.items():
            want = acc_id in self.app.selected_ids
            var = refs["sel_var"]
            if bool(var.get()) != want:
                var.set(want)
        self.app._update_friends_target_hint()

    def _toggle_row_select(self, acc_id: str, var: tk.BooleanVar):
        if var.get():
            self.app.selected_ids.add(acc_id)
        else:
            self.app.selected_ids.discard(acc_id)
        filtered = self._filtered_accounts()
        want_all = bool(filtered) and all(a.id in self.app.selected_ids for a in filtered)
        if bool(self.app.select_all_var.get()) != want_all:
            self.app.select_all_var.set(want_all)
        self.app._update_friends_target_hint()

    def _filtered_accounts(self) -> list[Account]:
        q = self.app.search_entry.get().strip().lower() if hasattr(self.app, "search_entry") else ""
        if not q:
            return list(self.app.storage.accounts)
        return [
            a for a in self.app.storage.accounts
            if q in a.label.lower() or q in (a.username or "").lower()
        ]

    def _refresh_accounts(self):
        t0 = time.perf_counter() if _PROFILE_ENABLED else 0.0
        # Prune stale selection IDs and destroy removed account rows only
        valid_ids = {a.id for a in self.app.storage.accounts}
        self.app.selected_ids &= valid_ids

        removed_ids = [aid for aid in list(self.app._row_widgets.keys()) if aid not in valid_ids]
        for aid in removed_ids:
            refs = self.app._row_widgets.pop(aid, None)
            if refs is not None:
                try:
                    refs["wrapper"].destroy()
                except Exception:
                    pass
        if removed_ids:
            self.app._accounts_visible_order = [
                aid for aid in self.app._accounts_visible_order if aid in valid_ids
            ]

        filtered = self._filtered_accounts()
        new_order = [a.id for a in filtered]

        if not filtered:
            for aid in self.app._accounts_visible_order:
                refs = self.app._row_widgets.get(aid)
                if refs is not None:
                    refs["wrapper"].grid_remove()
                    refs["grid_row"] = None
            self.app._accounts_visible_order = []
            msg = (
                "No accounts match your search."
                if self.app.storage.accounts
                else "No accounts yet — click '+ Add account' to get started."
            )
            if self.app._accounts_empty_lbl is None:
                self.app._accounts_empty_lbl = ctk.CTkLabel(
                    self.app.accounts_scroll,
                    text=msg,
                    font=(self.app.font, 13),
                    text_color=theme.TEXT_DIM,
                )
            else:
                theme.set_cfg(self.app._accounts_empty_lbl, text=msg)
            self.app._accounts_empty_lbl.grid(row=0, column=0, pady=36)
        else:
            if self.app._accounts_empty_lbl is not None:
                self.app._accounts_empty_lbl.grid_remove()

            for acc in filtered:
                if acc.id not in self.app._row_widgets:
                    self._build_account_row(acc)

            order_changed = new_order != self.app._accounts_visible_order
            if order_changed:
                new_set = set(new_order)
                for old_id in self.app._accounts_visible_order:
                    if old_id not in new_set:
                        refs = self.app._row_widgets.get(old_id)
                        if refs is not None:
                            refs["wrapper"].grid_remove()
                            refs["grid_row"] = None

                last_idx = len(filtered) - 1
                for idx, acc in enumerate(filtered):
                    refs = self.app._row_widgets[acc.id]
                    if refs["grid_row"] != idx:
                        refs["wrapper"].grid(row=idx, column=0, sticky="ew")
                        refs["grid_row"] = idx
                    want_sep = idx < last_idx
                    if refs["sep_visible"] != want_sep:
                        if want_sep:
                            refs["sep"].grid(row=1, column=0, sticky="ew", padx=10)
                        else:
                            refs["sep"].grid_remove()
                        refs["sep_visible"] = want_sep
                self.app._accounts_visible_order = new_order

            for acc in filtered:
                self._update_account_row(acc)

        want_all = bool(filtered) and all(a.id in self.app.selected_ids for a in filtered)
        if bool(self.app.select_all_var.get()) != want_all:
            self.app.select_all_var.set(want_all)
        self._update_summary()
        _profile_log("_refresh_accounts", t0)

    def _update_account_row_by_id(self, acc_id: str, update_summary: bool = True) -> None:
        acc = self.app._find(acc_id)
        if acc is None:
            return
        if acc_id not in self.app._row_widgets:
            self._refresh_accounts()
            return
        self._update_account_row(acc)
        if update_summary:
            self._update_summary()

    def _row_action(self, acc_id: str, action: str, anchor: tk.Widget | None = None) -> None:
        acc = self.app._find(acc_id)
        if acc is None:
            return
        if action == "hop":
            self.app._start_launch([acc], "hop")
        elif action == "rejoin":
            self.app._start_launch([acc], "rejoin")
        elif action == "close":
            self.app._close_single_account(acc)
        elif action == "launch":
            self.app._start_launch([acc], "launch")
        elif action == "edit":
            self.edit_account(acc)
        elif action == "more" and anchor is not None:
            self._show_account_overflow_menu(acc, anchor)

    @staticmethod
    def _apply_table_cols(frame: ctk.CTkFrame) -> None:
        """Shared column geometry so header labels and row cells align vertically."""
        frame.grid_columnconfigure(0, minsize=36, weight=0)
        frame.grid_columnconfigure(1, minsize=200, weight=1)
        frame.grid_columnconfigure(2, minsize=150, weight=0)
        frame.grid_columnconfigure(3, minsize=86, weight=0)
        frame.grid_columnconfigure(4, minsize=142, weight=0)
        frame.grid_columnconfigure(5, minsize=156, weight=0)

    def _build_account_row(self, acc: Account) -> dict:
        wrapper = ctk.CTkFrame(self.app.accounts_scroll, fg_color="transparent", corner_radius=0)
        wrapper.grid_columnconfigure(0, weight=1)

        row = ctk.CTkFrame(wrapper, fg_color="transparent", corner_radius=8)
        row.grid(row=0, column=0, sticky="ew", padx=6, pady=2)
        self._apply_table_cols(row)

        # Col 0: Checkbox
        sel_var = tk.BooleanVar(value=(acc.id in self.app.selected_ids))
        cb = ctk.CTkCheckBox(
            row,
            text="",
            width=20,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            variable=sel_var,
            command=lambda aid=acc.id, v=sel_var: self._toggle_row_select(aid, v),
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
        )
        cb.grid(row=0, column=0, sticky="w", padx=(6, 8), pady=10)

        # Col 1: Avatar + Label / @username
        ident = ctk.CTkFrame(row, fg_color="transparent")
        ident.grid(row=0, column=1, sticky="ew", padx=4, pady=6)
        av_lbl = ctk.CTkLabel(ident, text="")
        av_lbl.pack(side="left", padx=(0, 10))

        txt = ctk.CTkFrame(ident, fg_color="transparent")
        txt.pack(side="left", fill="x", expand=True)
        name_lbl = ctk.CTkLabel(
            txt, text="", height=18, font=(self.app.font, 13, "bold"), text_color=theme.TEXT, anchor="w"
        )
        name_lbl.pack(anchor="w")
        sub_lbl = ctk.CTkLabel(
            txt, text="", height=16, font=(self.app.font, 12), text_color=theme.TEXT_DIM, anchor="w"
        )
        sub_lbl.pack(anchor="w")

        # Col 2: Server
        srv_lbl = ctk.CTkLabel(row, text="—", font=(self.app.font, 12), text_color=theme.TEXT_DIM, anchor="w")
        srv_lbl.grid(row=0, column=2, sticky="w", padx=4)

        # Col 3: Session time
        sess_lbl = ctk.CTkLabel(
            row, text="—", font=(self.app.font, 12), text_color=theme.TEXT_DIM, anchor="w"
        )
        sess_lbl.grid(row=0, column=3, sticky="w", padx=4)

        # Col 4: Status pill chip
        chip = ctk.CTkFrame(row, fg_color=theme.CHIP_IDL_BG, corner_radius=999)
        chip.grid(row=0, column=4, sticky="w", padx=4)
        chip_lbl = ctk.CTkLabel(
            chip, text=IDLE, font=(self.app.font, 12, "bold"), text_color=theme.CHIP_IDL_FG
        )
        chip_lbl.pack(padx=10, pady=3)

        # Col 5: Pre-created action button groups (swapped via pack/pack_forget with zero rebuild)
        acts = ctk.CTkFrame(row, fg_color="transparent")
        acts.grid(row=0, column=5, sticky="e", padx=(4, 8))

        more_btn = ctk.CTkButton(
            acts,
            text="",
            image=theme.make_icon("more", theme.TEXT if theme.is_xmas() else theme.TEXT_DIM, size=15),
            width=32,
            height=30,
            corner_radius=8,
            fg_color=theme.CARD_2 if theme.is_xmas() else "transparent",
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
        )
        more_btn.configure(command=lambda aid=acc.id, b=more_btn: self._row_action(aid, "more", b))
        more_btn.pack(side="right", padx=(2, 0))
        _Tooltip(more_btn, "More actions", self.app.font)

        def _make_icon_btn(parent, icon_name: str, tip: str, cmd, icon_color, hov):
            b = ctk.CTkButton(
                parent,
                text="",
                image=theme.make_icon(icon_name, icon_color, size=15),
                width=32,
                height=30,
                corner_radius=8,
                fg_color=theme.CARD_2 if theme.is_xmas() else "transparent",
                hover_color=hov,
                border_width=1,
                border_color=theme.BORDER,
                command=cmd,
            )
            b.pack(side="left", padx=2)
            _Tooltip(b, tip, self.app.font)
            return b

        acts_running = ctk.CTkFrame(acts, fg_color="transparent")
        btn_hop = _make_icon_btn(
            acts_running,
            "hop",
            "Server hop",
            lambda aid=acc.id: self._row_action(aid, "hop"),
            theme.PURPLE_FG,
            theme.CHIP_PURPLE_BG,
        )
        btn_rejoin = _make_icon_btn(
            acts_running,
            "rejoin",
            "Rejoin server",
            lambda aid=acc.id: self._row_action(aid, "rejoin"),
            theme.CYAN_FG,
            theme.CHIP_CYAN_BG,
        )
        _make_icon_btn(
            acts_running,
            "close",
            "Close client",
            lambda aid=acc.id: self._row_action(aid, "close"),
            theme.CHIP_ERR_FG,
            theme.CHIP_ERR_BG,
        )

        acts_idle = ctk.CTkFrame(acts, fg_color="transparent")
        btn_play = _make_icon_btn(
            acts_idle,
            "play",
            "Launch account",
            lambda aid=acc.id: self._row_action(aid, "launch"),
            theme.CHIP_RUN_FG,
            theme.CHIP_RUN_BG,
        )
        btn_edit = _make_icon_btn(
            acts_idle,
            "edit",
            "Edit account",
            lambda aid=acc.id: self._row_action(aid, "edit"),
            theme.CHIP_LCH_FG,
            theme.CHIP_LCH_BG,
        )

        # Hover highlight on row
        def _on_enter(_e, r=row):
            theme.set_cfg(r, fg_color=theme.CARD_2)

        def _on_leave(_e, r=row):
            theme.set_cfg(r, fg_color="transparent")

        row.bind("<Enter>", _on_enter)
        row.bind("<Leave>", _on_leave)
        ident.bind("<Enter>", _on_enter)
        ident.bind("<Leave>", _on_leave)

        sep = ctk.CTkFrame(wrapper, height=1, fg_color=theme.BORDER)

        refs = {
            "wrapper": wrapper,
            "row": row,
            "sel_var": sel_var,
            "av_lbl": av_lbl,
            "name_lbl": name_lbl,
            "sub_lbl": sub_lbl,
            "srv_lbl": srv_lbl,
            "sess_lbl": sess_lbl,
            "chip": chip,
            "chip_lbl": chip_lbl,
            "acts_running": acts_running,
            "acts_idle": acts_idle,
            "busy_btns_running": (
                (btn_hop, "hop", theme.PURPLE_FG),
                (btn_rejoin, "rejoin", theme.CYAN_FG),
            ),
            "busy_btns_idle": (
                (btn_play, "play", theme.CHIP_RUN_FG),
                (btn_edit, "edit", theme.CHIP_LCH_FG),
            ),
            "sep": sep,
            "sep_visible": False,
            "grid_row": None,
            "is_running": None,
            "busy": None,
        }
        self.app._row_widgets[acc.id] = refs
        return refs

    def _update_account_row(self, acc: Account) -> None:
        refs = self.app._row_widgets.get(acc.id)
        if refs is None:
            return

        status = self.app.status.get(acc.id, IDLE)
        is_running = status == RUNNING

        want_sel = acc.id in self.app.selected_ids
        if bool(refs["sel_var"].get()) != want_sel:
            refs["sel_var"].set(want_sel)

        av_img = self._get_avatar_image(acc)
        theme.set_cfg(refs["av_lbl"], image=av_img)
        theme.set_cfg(refs["name_lbl"], text=acc.label)
        sub = f"@{acc.username}" if acc.username else acc.masked_cookie
        theme.set_cfg(refs["sub_lbl"], text=sub)

        jid = self.app.job_ids.get(acc.id)
        cnt = self.app.server_counts.get(acc.id)
        if jid:
            srv_text = f"{jid[:8]} · {cnt}" if cnt else jid[:8]
            srv_font = ("Consolas", 11)
            srv_color = theme.TEXT
        elif is_running:
            srv_text = "Auto"
            srv_font = (self.app.font, 12)
            srv_color = theme.TEXT_DIM
        else:
            srv_text = "—"
            srv_font = (self.app.font, 12)
            srv_color = theme.TEXT_DIM
        theme.set_cfg(refs["srv_lbl"], text=srv_text, font=srv_font, text_color=srv_color)

        started = self.app.started_at.get(acc.id)
        sess_text = _format_duration(time.time() - started) if (is_running and started) else "—"
        theme.set_cfg(refs["sess_lbl"], text=sess_text)

        chip_bg, chip_fg, chip_text = self._status_chip_style(status)
        if theme.is_xmas():
            if status == RUNNING:
                chip_bdr = theme.XMAS_CHIP_RUN_BORDER
            elif status == LAUNCHING:
                chip_bdr = theme.XMAS_CHIP_LCH_BORDER
            elif status in (ERROR, EXPIRED):
                chip_bdr = theme.XMAS_CHIP_ERR_BORDER
            else:
                chip_bdr = theme.XMAS_CHIP_IDL_BORDER
            theme.set_cfg(refs["chip"], fg_color=chip_bg, border_width=1, border_color=chip_bdr)
        else:
            theme.set_cfg(refs["chip"], fg_color=chip_bg)
        theme.set_cfg(refs["chip_lbl"], text=chip_text, text_color=chip_fg)

        if refs["is_running"] != is_running:
            if is_running:
                refs["acts_idle"].pack_forget()
                refs["acts_running"].pack(side="left")
            else:
                refs["acts_running"].pack_forget()
                refs["acts_idle"].pack(side="left")
            refs["is_running"] = is_running
            refs["busy"] = None  # ensure active button group syncs busy state

        if refs["busy"] != self.app.busy:
            busy_state = "disabled" if self.app.busy else "normal"
            group = refs["busy_btns_running"] if is_running else refs["busy_btns_idle"]
            for btn, icon_name, normal_color in group:
                img_color = theme.TEXT_DIM if self.app.busy else normal_color
                theme.set_cfg(
                    btn,
                    state=busy_state,
                    image=theme.make_icon(icon_name, img_color, size=15),
                )
            refs["busy"] = self.app.busy

    def _tick_sessions(self):
        if not self.app.root.winfo_exists():
            return
        now = time.time()
        for acc_id, refs in list(self.app._row_widgets.items()):
            started = self.app.started_at.get(acc_id)
            if self.app.status.get(acc_id) == RUNNING and started:
                try:
                    theme.set_cfg(refs["sess_lbl"], text=_format_duration(now - started))
                except Exception:
                    pass
        self.app.root.after(30_000, self._tick_sessions)

    def _update_summary(self):
        total = len(self.app.storage.accounts)
        running = sum(1 for a in self.app.storage.accounts if self.app.status.get(a.id) == RUNNING)
        theme.set_cfg(self.app.summary_running_lbl, text=f"{running} of {total} clients running")
        theme.set_progress(self.app.summary_progress, (running / total) if total > 0 else 0.0)
        if "accounts" in self.app._nav_badges:
            theme.set_cfg(self.app._nav_badges["accounts"], text=str(total))
        if "friends" in self.app._nav_badges:
            ingame = sum(1 for f in self.app._friends_list if f.get("presence_type") == 2)
            theme.set_cfg(self.app._nav_badges["friends"], text=str(ingame))
        if "saved" in self.app._nav_badges:
            theme.set_cfg(self.app._nav_badges["saved"], text=str(len(self.app.storage.saved_servers)))
        self.app._update_friends_target_hint()

    def _show_game_picker_menu(self):
        items: list[dict] = [{"kind": "header", "label": "SELECT GAME"}]
        active_pid = self.app.place_var.get().strip()
        if not self.app.storage.saved_games:
            items.append({"label": "No games added yet", "disabled": True})
        else:
            for g in self.app.storage.saved_games:
                is_cur = g.place_id == active_pid
                items.append(
                    {
                        "icon": "dot" if is_cur else "blank",
                        "icon_color": theme.CHIP_RUN_FG,
                        "label": self._game_display_name(g.place_id),
                        "command": lambda pid=g.place_id: self.select_game(pid),
                    }
                )
        items.append({"kind": "sep"})
        items.append(
            {
                "icon": "plus",
                "icon_color": theme.BLUE_FG,
                "label": "Add game…",
                "command": self.app.add_game,
            }
        )
        items.append(
            {
                "icon": "settings",
                "icon_color": theme.TEXT_DIM,
                "label": "Manage games in Settings",
                "command": lambda: self.app._switch_nav("settings"),
            }
        )
        self.app._open_menu(items, anchor=self.app.btn_change_game, align="left", min_width=230)

    def _show_launch_split_menu(self):
        items: list[dict] = [
            {
                "icon": "play",
                "icon_color": theme.CHIP_RUN_FG,
                "label": "Launch selected",
                "disabled": self.app.busy,
                "command": self.app.launch_selected,
            },
        ]
        if self.app.storage.saved_servers:
            items.append({"kind": "sep"})
            items.append({"kind": "header", "label": "JOIN SAVED SERVER"})
            for srv in self.app.storage.saved_servers[:6]:
                items.append(
                    {
                        "icon": "star",
                        "icon_color": theme.CHIP_LCH_FG,
                        "label": f"{srv.name}  ({srv.job_id[:8]})",
                        "disabled": self.app.busy,
                        "command": lambda s=srv: self.app.join_saved_server(s),
                    }
                )
        items.append({"kind": "sep"})
        items.append(
            {
                "icon": "close",
                "label": "Close all clients",
                "danger": True,
                "command": self.app.close_all,
            }
        )
        self.app._open_menu(items, anchor=self.app.btn_launch_menu, align="right", min_width=220)

    def _show_account_overflow_menu(self, acc: Account, anchor_widget: tk.Widget):
        is_running = self.app.status.get(acc.id) == RUNNING
        items: list[dict] = []
        if is_running:
            items.append(
                {
                    "icon": "star",
                    "icon_color": theme.CHIP_LCH_FG,
                    "label": "Save current server",
                    "command": lambda: self.app.save_current_server(acc),
                }
            )
            items.append(
                {
                    "icon": "shield_check",
                    "icon_color": theme.TEAL_FG,
                    "label": "Validate cookie",
                    "command": lambda: self._start_validate([acc]),
                }
            )
        else:
            items.append(
                {
                    "icon": "hop",
                    "icon_color": theme.PURPLE_FG,
                    "label": "Server hop",
                    "disabled": self.app.busy,
                    "command": lambda: self.app._start_launch([acc], "hop"),
                }
            )
            items.append(
                {
                    "icon": "rejoin",
                    "icon_color": theme.CYAN_FG,
                    "label": "Rejoin last server",
                    "disabled": self.app.busy,
                    "command": lambda: self.app._start_launch([acc], "rejoin"),
                }
            )
            items.append(
                {
                    "icon": "shield_check",
                    "icon_color": theme.TEAL_FG,
                    "label": "Validate cookie",
                    "command": lambda: self._start_validate([acc]),
                }
            )
        items.append({"kind": "sep"})
        items.append(
            {
                "icon": "edit",
                "icon_color": theme.CHIP_LCH_FG,
                "label": "Edit account",
                "disabled": self.app.busy,
                "command": lambda: self.edit_account(acc),
            }
        )
        items.append(
            {
                "icon": "trash",
                "label": "Remove account",
                "danger": True,
                "disabled": self.app.busy,
                "command": lambda: self.remove_accounts([acc]),
            }
        )
        self.app._open_menu(items, anchor=anchor_widget, align="right", min_width=196)

    def add_account(self):
        dlg = AccountDialog(self.app.root, "Add account", self.app.font)
        if not dlg.result:
            return
        acc: Account | None = None
        try:
            acc = Account.create(*dlg.result)
            self.app.storage.accounts.append(acc)
            self.app.status[acc.id] = IDLE
            self.app.storage.save()
        except Exception as e:
            if acc is not None and acc in self.app.storage.accounts:
                self.app.storage.accounts.remove(acc)
                self.app.status.pop(acc.id, None)
            messagebox.showerror("Add account failed", f"Could not save account:\n{e}", parent=self.app.root)
            self.app.log(f"Failed to add account: {e}")
            return
        self._refresh_accounts()
        self.app.log(f"Added account '{acc.label}'. Validating...")
        self.app.show_toast(f"Added '{acc.label}' — validating cookie…", kind="info")
        self._start_validate([acc])

    def edit_account(self, acc: Account | None = None):
        if self.app.busy:
            return
        if acc is None:
            accs = self.app._selected_accounts()
            if len(accs) != 1:
                messagebox.showinfo("Edit", "Select exactly one account to edit.", parent=self.app.root)
                return
            acc = accs[0]
        dlg = AccountDialog(self.app.root, "Edit account", self.app.font, acc)
        if not dlg.result:
            return
        label, cookie = dlg.result
        old_label, old_enc, old_masked, old_user, old_uid = (
            acc.label, acc._enc_cookie, acc._masked, acc.username, acc.user_id
        )
        try:
            acc.label = label
            if cookie:
                acc.set_cookie(cookie)
                acc.username = ""
                acc.user_id = None
            self.app.storage.save()
        except Exception as e:
            acc.label, acc._enc_cookie, acc._masked, acc.username, acc.user_id = (
                old_label, old_enc, old_masked, old_user, old_uid
            )
            messagebox.showerror("Edit account failed", f"Could not save account:\n{e}", parent=self.app.root)
            self.app.log(f"Failed to update account '{old_label}': {e}")
            return
        self._invalidate_account_avatar_cache(acc_id=acc.id)
        if self.app._last_accounts_query:
            self._refresh_accounts()
        else:
            self._update_account_row_by_id(acc.id)
        self.app.log(f"Updated account '{acc.label}'.")
        self.app.show_toast(f"Updated '{acc.label}'", kind="ok")
        if cookie:
            self._start_validate([acc])

    def remove_accounts(self, accs: list[Account] | None = None):
        if self.app.busy:
            return
        targets = accs if accs is not None else self.app._selected_accounts()
        if not targets:
            return
        names = ", ".join(a.label for a in targets)
        if not messagebox.askyesno("Remove", f"Remove {names}?", parent=self.app.root):
            return
        removed_pids: list[int] = []
        for a in targets:
            if a in self.app.storage.accounts:
                self.app.storage.accounts.remove(a)
            self.app.selected_ids.discard(a.id)
            self.app.status.pop(a.id, None)
            with self.app._pids_lock:
                removed_pid = self.app.pids.pop(a.id, None)
            if removed_pid is not None:
                removed_pids.append(removed_pid)
            self.app.job_ids.pop(a.id, None)
            self.app.server_counts.pop(a.id, None)
            self.app.place_ids.pop(a.id, None)
            self.app.started_at.pop(a.id, None)
        self.app.storage.save()
        self._refresh_accounts()
        for pid in removed_pids:
            self.app._handle_client_closed(pid)
        self.app.log(f"Removed: {names}")
        self.app.show_toast(f"Removed {names}", kind="info")

    def validate_all(self):
        if self.app.storage.accounts:
            self._start_validate(list(self.app.storage.accounts))
            self.app.show_toast(f"Validating {len(self.app.storage.accounts)} account(s)…", kind="info")

    def _start_validate(self, accs: list[Account]):
        threading.Thread(target=self._validate_worker, args=(accs,), daemon=True).start()

    def _validate_worker(self, accs: list[Account]):
        for acc in accs:
            try:
                user = roblox_api.get_authenticated_user(acc.cookie)
                self.app.post("username", acc.id, user.get("name", ""), user.get("id"))
                self.app.log(f"'{acc.label}' is valid: {user.get('name')} (id {user.get('id')})", acc_id=acc.id)
            except roblox_api.InvalidCookieError as e:
                self.app.post("status", acc.id, EXPIRED)
                self.app.log(f"'{acc.label}': {e}", acc_id=acc.id)
                self.app.post("toast", f"'{acc.label}': cookie expired (401)", "err")
            except roblox_api.RobloxApiError as e:
                self.app.post("status", acc.id, ERROR)
                self.app.log(f"'{acc.label}': {e}", acc_id=acc.id)
            except Exception as e:
                self.app.post("status", acc.id, ERROR)
                self.app.log(f"'{acc.label}': unexpected error: {e.__class__.__name__}: {e}", acc_id=acc.id)

    def _set_username(self, acc_id: str, name: str, user_id: int | None):
        acc = self.app._find(acc_id)
        if not acc:
            return
        acc.username = name
        if user_id is not None:
            try:
                acc.user_id = int(user_id)
            except (TypeError, ValueError):
                pass
        if self.app.status.get(acc_id) in (ERROR, EXPIRED):
            self.app.status[acc_id] = IDLE
        self.app.storage.save()
        if self.app._in_drain:
            if self.app._last_accounts_query:
                self.app._dirty_full_accounts = True
            else:
                self.app._dirty_accounts.add(acc_id)
        else:
            if self.app._last_accounts_query:
                self._refresh_accounts()
            else:
                self._update_account_row_by_id(acc_id)
        self._fetch_missing_avatars()

    def _fetch_missing_avatars(self):
        for acc in self.app.storage.accounts:
            if acc.user_id and acc.user_id not in self.app._avatar_bytes and acc.user_id not in self.app._avatar_fetching:
                self.app._avatar_fetching.add(acc.user_id)
                threading.Thread(
                    target=self._avatar_worker, args=(acc.user_id,), daemon=True
                ).start()

    def _avatar_worker(self, user_id: int):
        data = roblox_api.get_avatar_headshot(user_id)
        self.app.post("avatar", user_id, data)

    def _get_avatar_image(self, acc: Account) -> ctk.CTkImage:
        uid = acc.user_id
        raw = self.app._avatar_bytes.get(uid) if uid else None
        cache_key = f"{acc.id}:{bool(raw)}:{acc.label[:1]}"
        if cache_key not in self.app._avatar_imgs:
            self.app._avatar_imgs[cache_key] = theme.make_avatar_image(
                raw, acc.label, theme.avatar_color(acc.id), size=36, seed=acc.id
            )
        return self.app._avatar_imgs[cache_key]

    def _invalidate_account_avatar_cache(self, acc_id: str | None = None, user_id: int | None = None) -> list[str]:
        """Invalidate only avatar CTkImage cache entries for matching account(s), returning affected acc_ids."""
        affected: list[str] = []
        if acc_id is not None:
            affected.append(acc_id)
        if user_id is not None:
            for a in self.app.storage.accounts:
                if a.user_id == user_id and a.id not in affected:
                    affected.append(a.id)
        if affected:
            prefixes = tuple(f"{aid}:" for aid in affected)
            for k in [k for k in self.app._avatar_imgs if k.startswith(prefixes)]:
                self.app._avatar_imgs.pop(k, None)
        return affected

    def _game_display_name(self, place_id: str) -> str:
        if not place_id:
            return ""
        saved = next((g for g in self.app.storage.saved_games if g.place_id == place_id), None)
        if saved and saved.name and not saved.name.startswith("Place "):
            return saved.name
        cached = self.app._game_cache.get(place_id)
        if cached and cached.get("name"):
            return cached["name"]
        if saved and saved.name:
            return saved.name
        return f"Place {place_id}"

    def _fetch_missing_game_names(self):
        for g in self.app.storage.saved_games:
            if g.place_id not in self.app._game_cache and g.name == f"Place {g.place_id}":
                threading.Thread(
                    target=self._game_preview_worker, args=(g.place_id,), daemon=True
                ).start()

    def _schedule_game_preview(self, immediate: bool = False):
        if self.app._preview_after_id is not None:
            try:
                self.app.root.after_cancel(self.app._preview_after_id)
            except Exception:
                pass
            self.app._preview_after_id = None
        delay = 50 if immediate else 450
        self.app._preview_after_id = self.app.root.after(delay, self._trigger_game_preview)

    def _trigger_game_preview(self):
        self.app._preview_after_id = None
        place_id = launcher.parse_place_id(self.app.place_var.get())
        if not place_id:
            self.app._last_preview_place = ""
            self.app._game_icon_img = theme.make_game_icon(None, size=48)
            self.app.game_icon_lbl.configure(image=self.app._game_icon_img)
            self.app.game_name_lbl.configure(text="No game selected")
            self.app.game_meta_lbl.configure(text="Add a game in Settings to get started")
            return
        self.app.game_name_lbl.configure(text=self._game_display_name(place_id))
        if place_id == self.app._last_preview_place and place_id in self.app._game_cache:
            self._apply_game_info(self.app._game_cache[place_id])
            return
        self.app._last_preview_place = place_id
        if place_id in self.app._game_cache:
            self._apply_game_info(self.app._game_cache[place_id])
            return
        self.app.game_meta_lbl.configure(text="Loading game info…")
        threading.Thread(target=self._game_preview_worker, args=(place_id,), daemon=True).start()

    def _game_preview_worker(self, place_id: str):
        info = roblox_api.get_game_info(place_id)
        self.app.post("game_info", place_id, info)

    def _apply_game_info(self, info: dict):
        self.app._game_icon_img = theme.make_game_icon(info.get("icon_bytes"), size=48)
        self.app.game_icon_lbl.configure(image=self.app._game_icon_img)
        pid = info["place_id"]
        saved = next((g for g in self.app.storage.saved_games if g.place_id == pid), None)
        display_name = (
            saved.name
            if (saved and saved.name and not saved.name.startswith("Place "))
            else info["name"]
        )
        self.app.game_name_lbl.configure(text=display_name)
        parts: list[str] = []
        playing = info.get("playing", 0)
        if playing:
            parts.append(f"{_format_count(playing)} playing")
        if info.get("like_pct") is not None:
            parts.append(f"{info['like_pct']}% liked")
        self.app.game_meta_lbl.configure(text=" · ".join(parts) if parts else "Ready to launch")

    def select_game(self, place_id: str):
        self.app.storage.active_place_id = place_id
        try:
            self.app.storage.save()
        except Exception:
            pass
        theme.set_cfg(self.app.game_name_lbl, text=self._game_display_name(place_id) or "No game selected")
        self.app.place_var.set(place_id)
        if self.app._active_nav == "settings":
            self.app._refresh_games_settings()
        else:
            self.app._dirty_games = True
