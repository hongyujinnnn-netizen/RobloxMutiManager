"""SettingsView extracted from App shell."""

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
from ..dialogs import GameDialog
from ..widgets import *


class SettingsView:
    def __init__(self, app: Any) -> None:
        self.app = app

    def _build_settings_view(self):
        view = ctk.CTkFrame(self.app.views_container, fg_color="transparent")
        view.grid_columnconfigure(0, weight=1)
        view.grid_rowconfigure(1, weight=1)
        self.app._views["settings"] = view

        hdr = ctk.CTkFrame(view, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=20, pady=(0, 12))
        ctk.CTkLabel(
            hdr, text="Settings", font=(self.app.font, 16, "bold"), text_color=theme.TEXT
        ).pack(side="left")

        scroll = ctk.CTkScrollableFrame(view, fg_color="transparent", corner_radius=0)
        scroll.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 12))
        scroll.grid_columnconfigure(0, weight=1)
        theme.enable_smooth_scroll(scroll)
        self.app._settings_scroll = scroll

        # Main Card 0: Hotkey Config Center (top of Settings)
        hotkey_card = self.app._build_hotkey_config_card(scroll)
        hotkey_card.grid(row=0, column=0, sticky="ew", padx=6, pady=(0, 12))

        # Games Config Card
        games_card = ctk.CTkFrame(
            scroll,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        games_card.grid(row=1, column=0, sticky="ew", padx=6, pady=(0, 12))

        g_hdr = ctk.CTkFrame(games_card, fg_color="transparent")
        g_hdr.pack(fill="x", padx=16, pady=(14, 10))
        g_left = ctk.CTkFrame(g_hdr, fg_color="transparent")
        g_left.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            g_left, text="Games", font=(self.app.font, 13, "bold"), text_color=theme.TEXT
        ).pack(anchor="w")
        ctk.CTkLabel(
            g_left,
            text="Add Roblox games here to switch between them from the top bar.",
            font=(self.app.font, 12),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w")
        ctk.CTkButton(
            g_hdr,
            text=" Add game",
            image=theme.make_icon("plus", "#FFFFFF", size=15),
            compound="left",
            height=34,
            corner_radius=8,
            fg_color=theme.accent("primary"),
            hover_color=theme.accent_hover("primary"),
            text_color="#FFFFFF",
            font=(self.app.font, 13, "bold"),
            command=self.add_game,
        ).pack(side="right")

        ctk.CTkFrame(games_card, height=1, fg_color=theme.BORDER).pack(fill="x", padx=16)

        self.app.games_list_frame = ctk.CTkFrame(games_card, fg_color="transparent")
        self.app.games_list_frame.pack(fill="x", padx=12, pady=(8, 12))

        # Farm Target Window Card
        next_row = 2
        if "farm" in self.app._views:
            farm_target_card = self.app._views["farm"].build_target_card(scroll)
            if farm_target_card is not None:
                farm_target_card.grid(row=next_row, column=0, sticky="ew", padx=6, pady=(0, 12))
                next_row += 1

        # Appearance Card
        card = ctk.CTkFrame(
            scroll,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        card.grid(row=next_row, column=0, sticky="ew", padx=6, pady=(0, 12))
        self.app._add_frost_corners(card, size=18)
        next_row += 1

        row1 = ctk.CTkFrame(card, fg_color="transparent")
        row1.pack(fill="x", padx=16, pady=(14, 10))
        left1 = ctk.CTkFrame(row1, fg_color="transparent")
        left1.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            left1, text="Appearance", font=(self.app.font, 13, "bold"), text_color=theme.TEXT
        ).pack(anchor="w")
        ctk.CTkLabel(
            left1,
            text="Switch between Light, Dark, and Christmas themes.",
            font=(self.app.font, 12),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w")

        cur_theme_choice = (
            "🎄 Christmas"
            if self.app.storage.skin == "christmas"
            else ("Dark" if self.app.storage.theme == "dark" else "Light")
        )
        self.app.theme_seg_var = tk.StringVar(value=cur_theme_choice)
        ctk.CTkSegmentedButton(
            row1,
            values=["Light", "Dark", "🎄 Christmas"],
            variable=self.app.theme_seg_var,
            command=self.app._on_theme_selected,
            height=32,
            corner_radius=8,
            fg_color=theme.CARD_2,
            selected_color=theme.accent("primary"),
            selected_hover_color=theme.accent_hover("primary"),
            unselected_color=theme.CARD_2,
            unselected_hover_color=theme.HOVER,
            font=(self.app.font, 12, "bold"),
        ).pack(side="right")

        twinkle_row = ctk.CTkFrame(card, fg_color="transparent")
        twinkle_row.pack(fill="x", padx=16, pady=(0, 14))
        self.app.xmas_twinkle_var = tk.BooleanVar(value=bool(self.app.storage.xmas_twinkle))
        self.app.xmas_twinkle_cb = ctk.CTkCheckBox(
            twinkle_row,
            text="Twinkling lights (Christmas only)",
            variable=self.app.xmas_twinkle_var,
            command=self.app._on_xmas_twinkle_toggled,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=5,
            border_width=2,
            fg_color=theme.accent("primary"),
            hover_color=theme.accent_hover("primary"),
            border_color=theme.BORDER,
            text_color=theme.TEXT if theme.is_xmas() else theme.TEXT_DIM,
            font=(self.app.font, 12),
            state="normal" if theme.is_xmas() else "disabled",
        )
        self.app.xmas_twinkle_cb.pack(side="left")

        # App Update Card (Hybrid in-app version updater)
        update_card = self.app._build_app_update_card(scroll)
        update_card.grid(row=next_row, column=0, sticky="ew", padx=6, pady=(0, 12))
        next_row += 1

        # Maintenance Card
        card2 = ctk.CTkFrame(
            scroll,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        card2.grid(row=next_row, column=0, sticky="ew", padx=6, pady=(0, 12))

        row2 = ctk.CTkFrame(card2, fg_color="transparent")
        row2.pack(fill="x", padx=16, pady=14)
        left2 = ctk.CTkFrame(row2, fg_color="transparent")
        left2.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            left2, text="Account validation", font=(self.app.font, 13, "bold"), text_color=theme.TEXT
        ).pack(anchor="w")
        ctk.CTkLabel(
            left2,
            text="Verify stored cookies and refresh usernames & Roblox avatars.",
            font=(self.app.font, 12),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w")
        ctk.CTkButton(
            row2,
            text=" Validate all",
            image=theme.make_icon("shield_check", theme.TEAL_FG, size=15),
            compound="left",
            height=34,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.CHIP_TEAL_BG,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.app.font, 13, "bold"),
            command=self.app.validate_all,
        ).pack(side="right")

        ctk.CTkFrame(card2, height=1, fg_color=theme.BORDER).pack(fill="x", padx=16)

        row3 = ctk.CTkFrame(card2, fg_color="transparent")
        row3.pack(fill="x", padx=16, pady=14)
        left3 = ctk.CTkFrame(row3, fg_color="transparent")
        left3.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            left3, text="Running clients", font=(self.app.font, 13, "bold"), text_color=theme.TEXT
        ).pack(anchor="w")
        ctk.CTkLabel(
            left3,
            text="Force-close every running RobloxPlayerBeta.exe process and cancel active queues.",
            font=(self.app.font, 12),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w")
        ctk.CTkButton(
            row3,
            text=" Close all clients",
            image=theme.make_icon("close", "#FFFFFF", size=15),
            compound="left",
            height=34,
            corner_radius=8,
            fg_color=theme.RED,
            hover_color=theme.RED_HOVER,
            text_color="#FFFFFF",
            font=(self.app.font, 13, "bold"),
            command=self.app.close_all,
        ).pack(side="right")

    def _build_game_row(self, game: SavedGame) -> dict:
        row = ctk.CTkFrame(
            self.app.games_list_frame,
            fg_color="transparent",
            corner_radius=8,
        )

        left = ctk.CTkFrame(row, fg_color="transparent")
        left.pack(side="left", fill="x", expand=True, padx=12, pady=8)
        name_lbl = ctk.CTkLabel(
            left, text=game.name, font=(self.app.font, 13, "bold"), text_color=theme.TEXT
        )
        name_lbl.pack(anchor="w")
        pid_lbl = ctk.CTkLabel(
            left, text=f"Place {game.place_id}", font=("Consolas", 11), text_color=theme.TEXT_DIM
        )
        pid_lbl.pack(anchor="w")

        right = ctk.CTkFrame(row, fg_color="transparent")
        right.pack(side="right", padx=10, pady=8)

        # Pack fixed edit/delete buttons on the right; swap active_pill/use_btn on the left
        del_b = ctk.CTkButton(
            right,
            text="",
            image=theme.make_icon("trash", theme.CHIP_ERR_FG, size=14),
            width=28,
            height=28,
            corner_radius=8,
            fg_color="transparent",
            hover_color=theme.CHIP_ERR_BG,
            border_width=1,
            border_color=theme.BORDER,
        )
        del_b.pack(side="right", padx=(2, 0))
        _Tooltip(del_b, "Remove game", self.app.font)

        edit_b = ctk.CTkButton(
            right,
            text="",
            image=theme.make_icon("edit", theme.CHIP_LCH_FG, size=14),
            width=28,
            height=28,
            corner_radius=8,
            fg_color="transparent",
            hover_color=theme.CHIP_LCH_BG,
            border_width=1,
            border_color=theme.BORDER,
        )
        edit_b.pack(side="right", padx=2)
        _Tooltip(edit_b, "Edit game", self.app.font)

        active_pill = ctk.CTkFrame(right, fg_color=theme.CHIP_RUN_BG, corner_radius=999)
        ctk.CTkLabel(
            active_pill, text="●  Active", font=(self.app.font, 11, "bold"), text_color=theme.CHIP_RUN_FG
        ).pack(padx=10, pady=3)

        use_btn = ctk.CTkButton(
            right,
            text="Use",
            width=56,
            height=28,
            corner_radius=8,
            fg_color=theme.CARD,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.app.font, 12, "bold"),
        )

        refs = {
            "row": row,
            "name_lbl": name_lbl,
            "pid_lbl": pid_lbl,
            "active_pill": active_pill,
            "use_btn": use_btn,
            "edit_b": edit_b,
            "del_b": del_b,
            "is_active": None,
            "game": game,
        }
        use_btn.configure(command=lambda r=refs: self.app.select_game(r["game"].place_id))
        edit_b.configure(command=lambda r=refs: self.edit_game(r["game"]))
        del_b.configure(command=lambda r=refs: self.remove_game(r["game"]))
        self.app._games_row_widgets[game.place_id] = refs
        return refs

    def _refresh_games_settings(self):
        if not hasattr(self.app, "games_list_frame"):
            return
        self.app._dirty_games = False

        valid_pids = {g.place_id for g in self.app.storage.saved_games}
        for pid in [k for k in list(self.app._games_row_widgets.keys()) if k not in valid_pids]:
            refs = self.app._games_row_widgets.pop(pid, None)
            if refs is not None:
                try:
                    refs["row"].destroy()
                except Exception:
                    pass

        if not self.app.storage.saved_games:
            for refs in self.app._games_row_widgets.values():
                refs["row"].pack_forget()
            self.app._games_visible_order = []
            if self.app._games_empty_lbl is None:
                self.app._games_empty_lbl = ctk.CTkLabel(
                    self.app.games_list_frame,
                    text="No games configured yet — click '+ Add game' to add your first game.",
                    font=(self.app.font, 12),
                    text_color=theme.TEXT_DIM,
                )
            self.app._games_empty_lbl.pack(anchor="w", padx=8, pady=12)
            return

        if self.app._games_empty_lbl is not None:
            self.app._games_empty_lbl.pack_forget()

        new_order = [g.place_id for g in self.app.storage.saved_games]
        order_changed = new_order != self.app._games_visible_order
        for g in self.app.storage.saved_games:
            if g.place_id not in self.app._games_row_widgets:
                self._build_game_row(g)
                order_changed = True

        if order_changed:
            for refs in self.app._games_row_widgets.values():
                refs["row"].pack_forget()
            for pid in new_order:
                self.app._games_row_widgets[pid]["row"].pack(fill="x", pady=2)
            self.app._games_visible_order = new_order

        active_pid = self.app.place_var.get().strip()
        for g in self.app.storage.saved_games:
            refs = self.app._games_row_widgets[g.place_id]
            refs["game"] = g
            is_active = g.place_id == active_pid
            theme.set_cfg(refs["row"], fg_color=theme.CARD_2 if is_active else "transparent")
            theme.set_cfg(refs["name_lbl"], text=g.name)
            theme.set_cfg(refs["pid_lbl"], text=f"Place {g.place_id}")
            if refs["is_active"] != is_active:
                if is_active:
                    refs["use_btn"].pack_forget()
                    refs["active_pill"].pack(side="left", padx=(0, 6))
                else:
                    refs["active_pill"].pack_forget()
                    refs["use_btn"].pack(side="left", padx=(0, 6))
                refs["is_active"] = is_active

    def add_game(self):
        dlg = GameDialog(self.app.root, self.app.font)
        if not dlg.result:
            return
        name, place_id = dlg.result
        existing = next((g for g in self.app.storage.saved_games if g.place_id == place_id), None)
        if existing:
            if name:
                existing.name = name
            game = existing
        else:
            cached = self.app._game_cache.get(place_id)
            resolved_name = name or (cached["name"] if cached else f"Place {place_id}")
            game = SavedGame(name=resolved_name, place_id=place_id)
            self.app.storage.saved_games.insert(0, game)
        self.app.storage.active_place_id = place_id
        self.app.storage.save()
        self.app.place_var.set(place_id)
        self._refresh_games_settings()
        self.app.log(f"Added game '{game.name}' (Place {place_id}).")
        self.app.show_toast(f"Switched to {game.name}", kind="ok")

    def edit_game(self, game: SavedGame):
        dlg = GameDialog(self.app.root, self.app.font, game=game)
        if not dlg.result:
            return
        name, place_id = dlg.result
        was_active = self.app.place_var.get().strip() == game.place_id
        game.place_id = place_id
        game.name = name or f"Place {place_id}"
        if was_active:
            self.app.storage.active_place_id = place_id
        self.app.storage.save()
        if was_active:
            self.app.place_var.set(place_id)
            self.app._schedule_game_preview(immediate=True)
        self._refresh_games_settings()
        self.app.show_toast(f"Updated game '{game.name}'", kind="ok")

    def remove_game(self, game: SavedGame):
        if not messagebox.askyesno("Remove Game", f"Remove '{game.name}'?", parent=self.app.root):
            return
        was_active = self.app.place_var.get().strip() == game.place_id
        if game in self.app.storage.saved_games:
            self.app.storage.saved_games.remove(game)
        if was_active:
            next_pid = self.app.storage.saved_games[0].place_id if self.app.storage.saved_games else ""
            self.app.storage.active_place_id = next_pid
            self.app.place_var.set(next_pid)
        self.app.storage.save()
        self._refresh_games_settings()
        self.app.log(f"Removed game '{game.name}'.")
