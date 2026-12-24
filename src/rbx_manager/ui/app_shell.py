"""Modern CustomTkinter UI shell for managing and launching multiple Roblox accounts.

Worker threads never touch widgets; they push messages onto self.q, and the
Tk main loop drains it every 100 ms via root.after.
"""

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
from rbx_manager.ui.views.farm import FarmView
from .dialogs import AccountDialog, GameDialog, SaveServerDialog
from .launch_controller import LaunchController
from .views.accounts import AccountsView
from .views.activity import ActivityView
from .views.friends import FriendsView
from .views.saved_servers import SavedServersView
from .views.settings import SettingsView
from .views.settings_hotkeys import SettingsHotkeysSection
from .views.settings_updates import SettingsUpdatesSection
from .widgets import *


class App:
    def __init__(self, root: ctk.CTk, storage: Storage):
        self.root = root
        self.accounts_view = AccountsView(self)
        self.friends_view = FriendsView(self)
        self.saved_servers_view = SavedServersView(self)
        self.activity_view = ActivityView(self)
        self.settings_updates = SettingsUpdatesSection(self)
        self.settings_hotkeys = SettingsHotkeysSection(self)
        self.settings_view = SettingsView(self)
        self.launch_ctl = LaunchController(self)
        self.storage = storage
        self.q: queue.Queue = queue.Queue()
        self.status: dict[str, str] = {a.id: IDLE for a in storage.accounts}
        self.pids: dict[str, int] = {}
        self._pids_lock = threading.Lock()
        self.job_ids: dict[str, str] = {}
        self.server_counts: dict[str, str] = {}  # acc_id -> "12 / 16"
        self.place_ids: dict[str, str] = {}
        self.started_at: dict[str, float] = {}
        self.selected_ids: set[str] = set()
        self.busy = False
        self._cancel = threading.Event()

        # Media caches
        self._avatar_bytes: dict[int, bytes] = {}
        self._avatar_fetching: set[int] = set()
        self._avatar_imgs: dict[str, ctk.CTkImage] = {}
        self._game_cache: dict[str, dict] = {}
        self._game_icon_img: ctk.CTkImage = theme.make_game_icon(None, size=48)
        self._preview_after_id: str | None = None
        self._last_preview_place: str = ""

        # Activity log records: list of (timestamp_str, msg, level, acc_id_or_none)
        self._logs: list[tuple[str, str, str, str | None]] = []
        self._active_nav: str = ""

        # Toast state
        self._toast_frame: ctk.CTkFrame | None = None
        self._toast_after_id: str | None = None
        self._toast_anim_id: str | None = None
        self._toast_widgets: dict | None = None
        self._active_menu: FloatingMenu | None = None

        # Row widget references for incremental/smooth updates
        self._row_widgets: dict[str, dict] = {}
        self._accounts_visible_order: list[str] = []
        self._accounts_empty_lbl: ctk.CTkLabel | None = None
        self._accounts_search_after_id: str | None = None
        self._last_accounts_query: str = ""

        self._friends_row_widgets: dict[int, dict] = {}
        self._friends_visible_order: list[int] = []
        self._friends_empty_lbl: ctk.CTkLabel | None = None
        self._friends_search_after_id: str | None = None
        self._last_friends_query: str = ""

        self._saved_row_widgets: dict[str, dict] = {}
        self._saved_visible_order: list[str] = []
        self._saved_empty_lbl: ctk.CTkLabel | None = None

        self._games_row_widgets: dict[str, dict] = {}
        self._games_visible_order: list[str] = []
        self._games_empty_lbl: ctk.CTkLabel | None = None

        # Coalesced UI refresh dirty flags
        self._dirty_accounts: set[str] = set()
        self._dirty_full_accounts: bool = False
        self._dirty_friends: bool = False
        self._dirty_friends_avatars: set[int] = set()
        self._dirty_saved: bool = False
        self._dirty_games: bool = False
        self._dirty_summary: bool = False
        self._pending_logs: list[tuple[str, str, str]] = []
        self._pending_farm_status = None
        self._in_drain: bool = False

        # Join friends state
        self._friends_list: list[dict] = []
        self._friends_loading: bool = False
        self._friends_loaded_once: bool = False
        self._friends_account_id: str | None = None
        self._friends_error: str | None = None
        self._friends_req_id: int = 0
        self._friends_avatar_imgs: dict[int, ctk.CTkImage] = {}
        self._friends_acc_map: dict[str, str] = {}

        root.title("Roblox Multi-Account Manager")
        root.geometry("1140x740")
        root.minsize(940, 640)
        self.font = theme.apply_theme(root, "dark" if theme.is_xmas() else self.storage.theme)
        root.configure(fg_color=theme.BG)
        theme.apply_window_icon(root)
        _bind_text_context_menus(root)
        root.report_callback_exception = self._report_callback_exception

        self.farm = FarmController(self.post, hotkeys_config=self.storage.hotkeys)
        self.respawn_service = RespawnService(
            controller=self.farm.get_input_controller(),
            pause_farm_fn=self.farm.pause_farm_input,
            resume_farm_fn=self.farm.resume_farm_input,
        )
        self._hotkey_conflicts: dict[str, list[KeyConflict]] = self.farm.get_hotkey_conflicts()
        self._hotkey_conflict_candidates: dict[str, tuple[str, list[KeyConflict]]] = {}
        self._hotkey_capture_action: str | None = None
        self._hotkey_capture_press_id: str | None = None
        self._hotkey_capture_release_id: str | None = None
        self._hotkey_capture_focus_id: str | None = None
        self._hotkey_capture_after_id: str | None = None
        self._hotkey_capture_pending_mod: str | None = None
        self._hotkey_rows: dict[str, dict] = {}
        self._hotkey_expanded: set[str] = set()
        self._last_hop_hotkey_at: dict[str, float] = {}
        self._pending_farm_retarget_acc_id: str | None = None
        self._hud_win: tk.Toplevel | None = None
        self._hud_after_id: str | None = None
        self._close_handler = None
        self._update_checking: bool = False
        self._update_installing: bool = False
        self._update_result: app_updater.UpdateCheckResult | None = None
        self._xmas_garland_lbl: ctk.CTkLabel | None = None
        self._xmas_garland_w: int = 0
        self._xmas_garland_after: str | None = None
        self._xmas_twinkle_phase: int = 0
        self._xmas_twinkle_after: str | None = None
        self._xmas_nav_pills: dict[str, ctk.CTkLabel] = {}
        self._xmas_seg_bow: ctk.CTkLabel | None = None
        self._xmas_event_card: theme_xmas.SnowfallEventCard | None = None
        self._xmas_event_bar: ctk.CTkLabel | None = None
        self._xmas_event_pct: int = -1

        self._build()
        self._refresh_dynamic_hotkey_labels()
        self._refresh_accounts()
        self._sync_friends_account_menu()
        self._dirty_friends = True
        self._dirty_saved = True
        self._dirty_games = True
        self._schedule_game_preview(immediate=True)
        self._fetch_missing_game_names()
        self._fetch_missing_avatars()

        self.root.after(100, self._drain_queue)
        self.root.after(30_000, self._tick_sessions)
        self.root.after(200, theme.prewarm_icons)
        self.root.after(250, self._check_hotkeys_on_startup)
        self.root.after(400, self._check_rollback_notice_on_startup)
        self.root.after(3000, self._maybe_auto_check_updates)
        self.root.after(4500, self._maybe_show_xmas_hint)
        threading.Thread(target=self._monitor_clients, daemon=True).start()

    def set_close_handler(self, fn) -> None:
        """Register main.py's clean shutdown callback (releases mutex & stops farm)."""
        self._close_handler = fn

    def _report_callback_exception(self, exc, val, _tb):
        msg = f"Unexpected error: {exc.__name__}: {val}"
        try:
            self._append_log(msg)
        except Exception:
            pass
        messagebox.showerror("Unexpected error", f"{exc.__name__}: {val}", parent=self.root)

    def _build(self):
        shell = ctk.CTkFrame(self.root, fg_color=theme.BG, corner_radius=0)
        shell.pack(fill="both", expand=True)
        shell.grid_columnconfigure(1, weight=1)
        shell.grid_rowconfigure(0, weight=1)

        # ---- Left Sidebar (212px) ----
        self.sidebar = ctk.CTkFrame(
            shell, width=212, fg_color=theme.SIDE, corner_radius=0, border_width=0
        )
        self.sidebar.grid(row=0, column=0, sticky="nsw")
        self.sidebar.grid_propagate(False)

        # 1px vertical divider between sidebar and main content
        ctk.CTkFrame(shell, width=1, fg_color=theme.BORDER, corner_radius=0).grid(
            row=0, column=0, sticky="nse"
        )

        # Brand header
        brand = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        brand.pack(fill="x", padx=(14, 8), pady=(16, 12 if theme.is_xmas() else 20))
        self._brand_img = theme.make_brand_logo(size=32)
        ctk.CTkLabel(brand, text="", image=self._brand_img).pack(side="left", padx=(0, 8), anchor="n")
        if theme.is_xmas():
            btext = ctk.CTkFrame(brand, fg_color="transparent")
            btext.pack(side="left", fill="x", expand=True, anchor="n")
            ctk.CTkLabel(
                btext, text="Multi Manager", height=18, font=(self.font, 13, "bold"), text_color=theme.TEXT
            ).pack(anchor="w")
            ctk.CTkLabel(
                btext, text="Roblox", height=16, font=(self.font, 12), text_color=theme.TEXT_DIM
            ).pack(anchor="w")

            ver_wrap = ctk.CTkFrame(brand, width=62, height=40, fg_color="transparent")
            ver_wrap.pack(side="right", anchor="n")
            ver_wrap.pack_propagate(False)
            sprig_ver = ctk.CTkLabel(
                ver_wrap,
                text="",
                width=62,
                height=40,
                image=theme_xmas.make_version_sprig(62, 40, bg_color=theme.resolve(theme.SIDE)),
                fg_color="transparent",
            )
            sprig_ver.place(x=0, y=0)
            self._brand_version_btn = ctk.CTkButton(
                ver_wrap,
                text=f"v{APP_VERSION}",
                width=44,
                height=19,
                corner_radius=999,
                fg_color="#1B2C26",
                hover_color=theme.HOVER,
                border_width=1,
                border_color="#355046",
                text_color="#DCE7E2",
                font=(self.font, 10, "bold"),
                cursor="hand2",
                command=self._open_app_update_settings,
            )
            self._brand_version_btn.place(x=17, y=1)
            self._brand_version_btn.lift()
            theme_xmas.bind_passthrough(sprig_ver, self._brand_version_btn)
        else:
            btext = ctk.CTkFrame(brand, fg_color="transparent")
            btext.pack(side="left", fill="x", expand=True)
            brand_top = ctk.CTkFrame(btext, fg_color="transparent")
            brand_top.pack(fill="x")
            ctk.CTkLabel(
                brand_top, text="Multi Manager", height=18, font=(self.font, 13, "bold"), text_color=theme.TEXT
            ).pack(side="left")
            self._brand_version_btn = ctk.CTkButton(
                brand_top,
                text=f"v{APP_VERSION}",
                width=44,
                height=19,
                corner_radius=999,
                fg_color=theme.CHIP_IDL_BG,
                hover_color=theme.HOVER,
                border_width=1,
                border_color=theme.BORDER,
                text_color=theme.CHIP_IDL_FG,
                font=(self.font, 10, "bold"),
                cursor="hand2",
                command=self._open_app_update_settings,
            )
            self._brand_version_btn.pack(side="right", padx=(4, 0))
            ctk.CTkLabel(
                btext, text="Roblox", height=16, font=(self.font, 12), text_color=theme.TEXT_DIM
            ).pack(anchor="w")

        # Navigation buttons
        self._nav_buttons: dict[str, ctk.CTkButton] = {}
        self._nav_badges: dict[str, ctk.CTkLabel] = {}
        self._nav_icon_names: dict[str, str] = {
            "accounts": "nav_accounts",
            "farm": "nav_farm",
            "friends": "nav_friends",
            "saved": "nav_saved",
            "activity": "nav_activity",
            "settings": "nav_settings",
        }
        nav_items = (
            ("accounts", "Accounts", True),
            ("farm", "Farm", False),
            ("friends", "Join friends", True),
            ("saved", "Saved servers", True),
            ("activity", "Activity", False),
            ("settings", "Settings", False),
        )
        for key, label, has_badge in nav_items:
            row = ctk.CTkFrame(self.sidebar, fg_color="transparent")
            row.pack(fill="x", padx=12, pady=2)
            if theme.is_xmas():
                pill = ctk.CTkLabel(row, text="", width=188, height=38, fg_color="transparent")
                self._xmas_nav_pills[key] = pill
                row.bind(
                    "<Configure>",
                    lambda _e, k=key: self._sync_xmas_nav_pill(k) if self._active_nav == k else None,
                    add="+",
                )
            btn = ctk.CTkButton(
                row,
                text=f"  {label}",
                image=theme.make_icon(self._nav_icon_names[key], theme.TEXT_DIM, size=16),
                compound="left",
                anchor="w",
                height=30 if theme.is_xmas() else 36,
                corner_radius=6 if theme.is_xmas() else 8,
                fg_color="transparent",
                hover_color=theme.CARD_2,
                text_color=theme.TEXT_DIM,
                font=(self.font, 13, "bold"),
                command=lambda k=key: self._switch_nav(k),
            )
            if theme.is_xmas():
                btn.pack(fill="x", padx=4, pady=4)
            else:
                btn.pack(fill="x")
            self._nav_buttons[key] = btn
            if has_badge:
                badge = ctk.CTkLabel(
                    btn,
                    text="0",
                    font=(self.font, 12),
                    text_color=theme.TEXT_DIM,
                    fg_color="transparent",
                )
                badge.place(relx=0.92, rely=0.5, anchor="e")
                self._nav_badges[key] = badge

        self._nav_farm_dot = ctk.CTkLabel(
            self._nav_buttons["farm"],
            text="●",
            text_color=theme.GREEN,
            fg_color="transparent",
            font=(self.font, 12),
        )
        self._nav_update_dot = ctk.CTkLabel(
            self._nav_buttons["settings"],
            text="●",
            text_color=theme.accent("primary"),
            fg_color="transparent",
            font=(self.font, 12),
        )

        # Bottom summary card (Idea #7)
        summary = ctk.CTkFrame(
            self.sidebar,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        summary.pack(side="bottom", fill="x", padx=12, pady=16)

        if theme.is_xmas():
            mutex_pill = ctk.CTkFrame(
                summary,
                fg_color="#183529",
                border_width=1,
                border_color="#2E664B",
                corner_radius=8,
            )
            mutex_pill.pack(anchor="w", padx=12, pady=(16, 8))
            ctk.CTkLabel(
                mutex_pill,
                text=" Mutex held",
                image=theme.make_icon("shield_check", "#6CE3A6", size=13),
                compound="left",
                height=20,
                font=(self.font, 11, "bold"),
                text_color="#C7F2DC",
            ).pack(padx=8, pady=3)
        else:
            mutex_pill = ctk.CTkFrame(
                summary,
                fg_color=theme.CHIP_RUN_BG,
                border_width=0,
                corner_radius=8,
            )
            mutex_pill.pack(anchor="w", padx=12, pady=(12, 8))
            ctk.CTkLabel(
                mutex_pill,
                text=" Mutex held",
                image=theme.make_icon("shield_check", theme.CHIP_RUN_FG, size=13),
                compound="left",
                height=20,
                font=(self.font, 11, "bold"),
                text_color=theme.CHIP_RUN_FG,
            ).pack(padx=8, pady=3)

        self.summary_running_lbl = ctk.CTkLabel(
            summary,
            text="0 of 0 clients running",
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
        )
        self.summary_running_lbl.pack(anchor="w", padx=12, pady=(0, 8))

        self.summary_progress = ctk.CTkProgressBar(
            summary,
            height=6,
            corner_radius=999,
            fg_color=theme.CARD_2,
            progress_color=theme.accent("launch"),
        )
        self.summary_progress.set(0)
        self.summary_progress.pack(fill="x", padx=12, pady=(0, 12))

        if theme.is_xmas():
            card_bg = theme.resolve(theme.CARD)
            side_bg = theme.resolve(theme.SIDE)
            bdr_col = theme.resolve(theme.BORDER)
            corner_art = ctk.CTkLabel(
                summary,
                text="",
                width=94,
                height=56,
                image=theme_xmas.make_snow_holly_corner(
                    94,
                    56,
                    bg_color=card_bg,
                    outer_bg=side_bg,
                    border_color=bdr_col,
                    radius=12,
                ),
                fg_color="transparent",
            )
            corner_art.place(relx=1.0, rely=0.0, anchor="ne", x=0, y=0)

        # Event countdown card (e.g. Steal An Egg 5-minute event cycle)
        self._build_event_timer_card()

        # ---- Right Main Area ----
        self.content = ctk.CTkFrame(shell, fg_color=theme.BG, corner_radius=0)
        self.content.grid(row=0, column=1, sticky="nsew")
        self.content.grid_columnconfigure(0, weight=1)
        if theme.is_xmas():
            self.content.grid_rowconfigure(2, weight=1)
            self._xmas_garland_lbl = ctk.CTkLabel(
                self.content,
                text="",
                height=38,
                fg_color=theme.BG,
                image=theme_xmas.make_garland(920, 38, twinkle_phase=0, bg_color=theme.resolve(theme.BG)),
            )
            self._xmas_garland_lbl.grid(row=0, column=0, sticky="ew")
            self._xmas_garland_w = 920
            self.content.bind("<Configure>", self._on_content_resize_xmas)
            if self.storage.xmas_twinkle:
                self._start_xmas_twinkle()
            self._build_command_bar(row_idx=1)
            views_row = 2
        else:
            self.content.grid_rowconfigure(1, weight=1)
            self._build_command_bar(row_idx=0)
            views_row = 1

        # Stacked views container
        self.views_container = ctk.CTkFrame(self.content, fg_color="transparent")
        self.views_container.grid(row=views_row, column=0, sticky="nsew")
        self.views_container.grid_columnconfigure(0, weight=1)
        self.views_container.grid_rowconfigure(0, weight=1)

        self._views: dict[str, ctk.CTkFrame] = {}
        self._build_accounts_view()
        self._views["farm"] = FarmView(self.views_container, self, self.farm)
        self._build_friends_view()
        self._build_saved_servers_view()
        self._build_activity_view()
        self._build_settings_view()

        # Grid every view once so grid_remove()/grid() preserves options without full reflow
        for frame in self._views.values():
            frame.grid(row=0, column=0, sticky="nsew")
            frame.grid_remove()

        self._switch_nav("accounts")

    def _add_frost_corners(
        self,
        card: ctk.CTkFrame,
        *,
        corners: tuple[str, ...] = ("tl", "tr", "bl", "br"),
        size: int = 24,
        outer_bg: str | None = None,
        radius: int = 12,
        below: tk.Widget | None = None,
    ) -> None:
        """Place seamless rounded frosted-ice corners on a card when Christmas skin is active.

        Corners are stacked above `card._canvas` but below content widgets (`below` or all
        existing non-canvas children) so they never clip thumbnails, buttons, or scrollbars.
        """
        if not theme.is_xmas():
            return
        card_bg = theme.resolve(theme.CARD)
        out_bg = outer_bg or theme.resolve(theme.BG)
        bdr_col = theme.resolve(theme.BORDER)
        pos_map = {
            "tl": (0.0, 0.0, "nw"),
            "tr": (1.0, 0.0, "ne"),
            "bl": (0.0, 1.0, "sw"),
            "br": (1.0, 1.0, "se"),
        }
        canvas_child = getattr(card, "_canvas", None)
        existing_content = [
            w for w in card.winfo_children() if w is not canvas_child
        ]
        target_below = below if below is not None else (existing_content[0] if existing_content else None)
        for c in corners:
            if c not in pos_map:
                continue
            rx, ry, anc = pos_map[c]
            lbl = ctk.CTkLabel(
                card,
                text="",
                width=size,
                height=size,
                fg_color="transparent",
                image=theme_xmas.make_frost_corner(
                    size,
                    corner=c,
                    bg_color=card_bg,
                    outer_bg=out_bg,
                    border_color=bdr_col,
                    radius=radius,
                ),
            )
            lbl.place(relx=rx, rely=ry, anchor=anc, x=0, y=0)
            if target_below is not None:
                try:
                    lbl.lower(target_below)
                except Exception:
                    pass
        for child in existing_content:
            try:
                child.lift()
            except Exception:
                pass

    def _on_content_resize_xmas(self, event=None) -> None:
        if not theme.is_xmas() or self._xmas_garland_lbl is None:
            return
        try:
            scale = ctk.ScalingTracker.get_widget_scaling(self.content) or 1.0
            raw_w = int(round((getattr(event, "width", 0) or self.content.winfo_width()) / scale))
        except Exception:
            return
        if raw_w < 100:
            return
        # Round to 50px steps so the cache stays compact while resizing
        snapped = max(200, ((raw_w + 25) // 50) * 50)
        if snapped == self._xmas_garland_w:
            return
        if self._xmas_garland_after is not None:
            try:
                self.root.after_cancel(self._xmas_garland_after)
            except Exception:
                pass
        self._xmas_garland_after = self.root.after(150, lambda w=snapped: self._render_xmas_garland(w))

    def _render_xmas_garland(self, width: int | None = None) -> None:
        self._xmas_garland_after = None
        if not theme.is_xmas() or self._xmas_garland_lbl is None or not self.root.winfo_exists():
            return
        w = max(200, int(width or self._xmas_garland_w or 920))
        self._xmas_garland_w = w
        img = theme_xmas.make_garland(
            w,
            38,
            twinkle_phase=self._xmas_twinkle_phase,
            bg_color=theme.resolve(theme.BG),
        )
        theme.set_cfg(self._xmas_garland_lbl, image=img)

    def _start_xmas_twinkle(self) -> None:
        self._stop_xmas_twinkle()
        if not theme.is_xmas() or not self.storage.xmas_twinkle:
            return

        def _tick() -> None:
            self._xmas_twinkle_after = None
            if not self.root.winfo_exists() or not theme.is_xmas() or not self.storage.xmas_twinkle:
                return
            self._xmas_twinkle_phase = 1 - self._xmas_twinkle_phase
            self._render_xmas_garland(self._xmas_garland_w)
            self._xmas_twinkle_after = self.root.after(650, _tick)

        self._xmas_twinkle_after = self.root.after(650, _tick)

    def _stop_xmas_twinkle(self) -> None:
        if self._xmas_twinkle_after is not None:
            try:
                self.root.after_cancel(self._xmas_twinkle_after)
            except Exception:
                pass
            self._xmas_twinkle_after = None

    def _sync_xmas_server_seg(self) -> None:
        """Style active server mode text dark on gold and center the festive red bow on it."""
        if not theme.is_xmas() or not hasattr(self, "server_seg"):
            return
        cur = self.server_seg_var.get()
        vals = ("Auto", "Random", "Lowest", "Same")
        active_btn = None
        try:
            bdict = getattr(self.server_seg, "_buttons_dict", {})
            for name, b in bdict.items():
                b.configure(text_color=theme.XMAS_GOLD_TEXT if name == cur else theme.TEXT)
            active_btn = bdict.get(cur)
        except Exception:
            pass
        if self._xmas_seg_bow is not None:
            placed = False
            if active_btn is not None:
                try:
                    self.server_seg.update_idletasks()
                    bw = active_btn.winfo_width()
                    if bw > 8:
                        scale = ctk.ScalingTracker.get_widget_scaling(self.server_seg) or 1.0
                        # CTkLabel.place() applies widget scaling to x and y, so pass logical coords
                        cx_logical = int(
                            round((self.server_seg.winfo_x() + active_btn.winfo_x() + bw / 2.0) / scale)
                        )
                        btn_top_logical = int(
                            round((self.server_seg.winfo_y() + active_btn.winfo_y()) / scale)
                        )
                        bow_y = max(0, btn_top_logical - 9)
                        self._xmas_seg_bow.place(relx=0.0, rely=0.0, x=cx_logical, y=bow_y, anchor="n")
                        self._xmas_seg_bow.lift()
                        placed = True
                except Exception:
                    placed = False
            if not placed:
                idx = vals.index(cur) if cur in vals else 0
                relx = (idx + 0.5) / len(vals)
                self._xmas_seg_bow.place(relx=relx, rely=0.0, x=0, y=0, anchor="n")
                self._xmas_seg_bow.lift()

    def _build_command_bar(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._build_command_bar(*args, **kwargs)

    def _build_accounts_view(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._build_accounts_view(*args, **kwargs)

    def _build_friends_view(self, *args: Any, **kwargs: Any) -> Any:
        return self.friends_view._build_friends_view(*args, **kwargs)

    def _build_saved_servers_view(self, *args: Any, **kwargs: Any) -> Any:
        return self.saved_servers_view._build_saved_servers_view(*args, **kwargs)

    def _build_activity_view(self, *args: Any, **kwargs: Any) -> Any:
        return self.activity_view._build_activity_view(*args, **kwargs)

    def _build_settings_view(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_view._build_settings_view(*args, **kwargs)

    def _build_app_update_card(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_updates._build_app_update_card(*args, **kwargs)

    def _open_app_update_settings(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_updates._open_app_update_settings(*args, **kwargs)

    def _set_settings_update_dot(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_updates._set_settings_update_dot(*args, **kwargs)

    def _on_auto_update_toggled(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_updates._on_auto_update_toggled(*args, **kwargs)

    def _check_rollback_notice_on_startup(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_updates._check_rollback_notice_on_startup(*args, **kwargs)

    def _maybe_auto_check_updates(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_updates._maybe_auto_check_updates(*args, **kwargs)

    def check_for_updates(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_updates.check_for_updates(*args, **kwargs)

    def _render_update_result(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_updates._render_update_result(*args, **kwargs)

    def _on_install_update_clicked(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_updates._on_install_update_clicked(*args, **kwargs)

    def _finish_update_and_restart(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_updates._finish_update_and_restart(*args, **kwargs)

    def _build_hotkey_config_card(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._build_hotkey_config_card(*args, **kwargs)

    def _configure_hotkey_row_grid(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._configure_hotkey_row_grid(*args, **kwargs)

    def _build_hotkey_action_row(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._build_hotkey_action_row(*args, **kwargs)

    def _populate_hotkey_options_panel(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._populate_hotkey_options_panel(*args, **kwargs)

    def _toggle_hotkey_options(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._toggle_hotkey_options(*args, **kwargs)

    def _commit_hotkey_options(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._commit_hotkey_options(*args, **kwargs)

    def _sync_hotkeys_to_controller(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._sync_hotkeys_to_controller(*args, **kwargs)

    def _refresh_hotkey_card_ui(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._refresh_hotkey_card_ui(*args, **kwargs)

    def _refresh_dynamic_hotkey_labels(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._refresh_dynamic_hotkey_labels(*args, **kwargs)

    def _on_hotkey_enabled_toggled(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._on_hotkey_enabled_toggled(*args, **kwargs)

    def _on_hotkey_double_press_toggled(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._on_hotkey_double_press_toggled(*args, **kwargs)

    def _toggle_hotkey_capture(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._toggle_hotkey_capture(*args, **kwargs)

    def _start_hotkey_capture(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._start_hotkey_capture(*args, **kwargs)

    def _on_hotkey_capture_focus_out(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._on_hotkey_capture_focus_out(*args, **kwargs)

    def _end_hotkey_capture(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._end_hotkey_capture(*args, **kwargs)

    def _cancel_hotkey_capture(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._cancel_hotkey_capture(*args, **kwargs)

    def _on_hotkey_capture_keypress(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._on_hotkey_capture_keypress(*args, **kwargs)

    def _on_hotkey_capture_keyrelease(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._on_hotkey_capture_keyrelease(*args, **kwargs)

    def _apply_hotkey_candidate(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._apply_hotkey_candidate(*args, **kwargs)

    def _reset_all_hotkeys(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._reset_all_hotkeys(*args, **kwargs)

    def _check_hotkeys_on_startup(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_hotkeys._check_hotkeys_on_startup(*args, **kwargs)

    def show_ingame_hud(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl.show_ingame_hud(*args, **kwargs)

    def _hide_ingame_hud(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl._hide_ingame_hud(*args, **kwargs)

    def _account_for_pid(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl._account_for_pid(*args, **kwargs)

    def _adopt_foreground_client(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl._adopt_foreground_client(*args, **kwargs)

    def _resolve_focused_account(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl._resolve_focused_account(*args, **kwargs)

    def _hotkey_hop(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl._hotkey_hop(*args, **kwargs)

    def _sync_xmas_nav_pill(self, key: str) -> None:
        if not theme.is_xmas():
            return
        pill = self._xmas_nav_pills.get(key)
        btn = self._nav_buttons.get(key)
        if pill is None:
            return
        try:
            scale = ctk.ScalingTracker.get_widget_scaling(pill) or 1.0
            row_w = int(round(pill.master.winfo_width() / scale))
            row_h = int(round(pill.master.winfo_height() / scale))
        except Exception:
            row_w, row_h = 0, 0
        pw = max(160, row_w) if row_w > 40 else 188
        ph = max(34, row_h) if row_h > 20 else 38
        if getattr(pill, "_last_pill_size", None) == (pw, ph) and pill.winfo_manager():
            return
        setattr(pill, "_last_pill_size", (pw, ph))
        pill_img = theme_xmas.make_dashed_pill(
            pw,
            ph,
            fill=theme.XMAS_RED,
            dash_color=theme.SNOW,
            bg_color=theme.resolve(theme.SIDE),
            radius=9,
        )
        theme.set_cfg(pill, width=pw, height=ph, image=pill_img)
        pill.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        if btn is not None:
            pill.lower(btn)
            btn.lift()

    def _style_nav_item(self, key: str, is_active: bool) -> None:
        btn = self._nav_buttons.get(key)
        is_xmas = theme.is_xmas()
        if is_xmas:
            pill = self._xmas_nav_pills.get(key)
            if pill is not None:
                if is_active:
                    self._sync_xmas_nav_pill(key)
                else:
                    pill.place_forget()
        if btn is not None:
            ico_name = self._nav_icon_names.get(key, "dot")
            if is_xmas and is_active:
                theme.set_cfg(
                    btn,
                    fg_color=theme.XMAS_RED,
                    hover_color=theme.XMAS_RED_HOVER,
                    text_color="#FFFFFF",
                    image=theme.make_icon(ico_name, "#FFFFFF", size=16),
                )
            else:
                theme.set_cfg(
                    btn,
                    fg_color=(theme.CARD_2 if is_active else "transparent"),
                    hover_color=theme.CARD_2,
                    text_color=theme.TEXT if is_active else theme.TEXT_DIM,
                    image=theme.make_icon(ico_name, theme.BLUE_FG if is_active else theme.TEXT_DIM, size=16),
                )
        badge = self._nav_badges.get(key)
        if badge is not None:
            if is_xmas and is_active:
                theme.set_cfg(badge, fg_color=theme.XMAS_RED, text_color="#FFFFFF")
            else:
                theme.set_cfg(
                    badge,
                    fg_color=theme.CARD_2 if is_active else theme.SIDE,
                    text_color=theme.TEXT if is_active else theme.TEXT_DIM,
                )
        if key == "farm" and hasattr(self, "_nav_farm_dot"):
            dot_bg = (
                theme.XMAS_RED
                if (is_xmas and is_active)
                else (theme.CARD_2 if is_active else theme.SIDE)
            )
            theme.set_cfg(self._nav_farm_dot, fg_color=dot_bg)

    def _switch_nav(self, key: str):
        if key == self._active_nav:
            return
        if self._hotkey_capture_action is not None:
            self._cancel_hotkey_capture()
        t0 = time.perf_counter() if _PROFILE_ENABLED else 0.0
        prev = self._active_nav
        self._active_nav = key

        if prev and prev in self._views:
            self._views[prev].grid_remove()
            self._style_nav_item(prev, False)

        new_frame = self._views.get(key)
        if new_frame is not None:
            new_frame.grid()
        self._style_nav_item(key, True)

        # Flush lazy dirty lists for the newly revealed tab
        if key == "friends" and self._dirty_friends:
            self._dirty_friends = False
            self._dirty_friends_avatars.clear()
            self._refresh_friends_view()
        elif key == "saved" and self._dirty_saved:
            self._dirty_saved = False
            self._refresh_saved_servers_view()
        elif key == "settings" and self._dirty_games:
            self._dirty_games = False
            self._refresh_games_settings()

        # Defer non-visual work so the new view paints immediately
        def _post_switch(target_key: str = key) -> None:
            if self._active_nav != target_key:
                return
            if target_key in ("farm", "settings") and "farm" in self._views:
                self._views["farm"].refresh_targets()
                if target_key == "farm" and hasattr(self._views["farm"], "refresh_live_status_from_json"):
                    self._views["farm"].refresh_live_status_from_json(reload_from_disk=True)
            elif target_key == "friends":
                self._sync_friends_account_menu()
                self._update_friends_target_hint()
                if not self._friends_loaded_once and not self._friends_loading and self.storage.accounts:
                    self.refresh_friends()

        self.root.after_idle(_post_switch)
        _profile_log(f"_switch_nav({key})", t0)

    def set_farm_running(self, running: bool) -> None:
        if not hasattr(self, "_nav_farm_dot"):
            return
        if running:
            dot_bg = (
                theme.XMAS_RED
                if (theme.is_xmas() and self._active_nav == "farm")
                else (theme.CARD_2 if self._active_nav == "farm" else theme.SIDE)
            )
            theme.set_cfg(
                self._nav_farm_dot,
                fg_color=dot_bg,
            )
            if not self._nav_farm_dot.winfo_manager():
                self._nav_farm_dot.place(relx=0.92, rely=0.5, anchor="e")
        else:
            if self._nav_farm_dot.winfo_manager():
                self._nav_farm_dot.place_forget()

    def _restart_app(self) -> None:
        """Cleanly release mutex/farm and relaunch the application (frozen or source mode)."""
        def _relaunch() -> None:
            try:
                app_updater.relaunch_current_app(
                    main_script=Path(__file__).resolve().parent / "main.py"
                )
            except Exception as exc:
                self._append_log(f"[Theme] Failed to relaunch: {exc}")
                return
            if self._close_handler is not None:
                self._close_handler()
            else:
                self.farm.shutdown()
                self.root.destroy()

        self.root.after(150, _relaunch)

    def _on_xmas_twinkle_toggled(self) -> None:
        enabled = bool(self.xmas_twinkle_var.get())
        self.storage.xmas_twinkle = enabled
        try:
            self.storage.save()
        except Exception as e:
            self._append_log(f"Could not save twinkle preference: {e}")
        if enabled:
            self._start_xmas_twinkle()
        else:
            self._stop_xmas_twinkle()
            self._xmas_twinkle_phase = 0
            self._render_xmas_garland(self._xmas_garland_w)

    def _maybe_show_xmas_hint(self) -> None:
        if not self.root.winfo_exists():
            return
        if self.storage.skin != "default":
            return
        today = datetime.date.today()
        in_season = (today.month == 12) or (today.month == 1 and today.day <= 6)
        if not in_season or self.storage.xmas_hint_shown_year == today.year:
            return
        self.storage.xmas_hint_shown_year = today.year
        try:
            self.storage.save()
        except Exception:
            pass
        self.show_toast("🎄 Christmas theme available in Settings → Appearance", kind="info")

    def _on_theme_selected(self, choice: str):
        want_xmas = choice == "🎄 Christmas"
        if want_xmas:
            if self.storage.skin == "christmas":
                return
            self.storage.skin = "christmas"
            try:
                self.storage.save()
            except Exception as e:
                self._append_log(f"Could not save theme preference: {e}")
            if messagebox.askyesno(
                "Restart required",
                "Restart now to apply the Christmas theme?",
                parent=self.root,
            ):
                self._restart_app()
            else:
                self.show_toast("Christmas theme saved — restart to apply.", kind="info")
            return

        new_mode = "dark" if choice == "Dark" else "light"
        if self.storage.skin == "christmas":
            self.storage.skin = "default"
            self.storage.theme = new_mode
            try:
                self.storage.save()
            except Exception as e:
                self._append_log(f"Could not save theme preference: {e}")
            if messagebox.askyesno(
                "Restart required",
                f"Restart now to switch back to {choice} theme?",
                parent=self.root,
            ):
                self._restart_app()
            else:
                self.show_toast(f"{choice} theme saved — restart to apply.", kind="info")
            return

        if new_mode != self.storage.theme:
            self.toggle_theme()

    def toggle_theme(self):
        t0 = time.perf_counter() if _PROFILE_ENABLED else 0.0
        self.storage.theme = "light" if self.storage.theme == "dark" else "dark"
        try:
            self.storage.save()
        except Exception as e:
            self._append_log(f"Could not save theme preference: {e}")
        theme.apply_theme(self.root, self.storage.theme)
        self.theme_seg_var.set("Dark" if self.storage.theme == "dark" else "Light")
        self.full_log_box.configure(
            bg=theme.resolve(theme.CARD),
            fg=theme.resolve(theme.TEXT_DIM),
            insertbackground=theme.resolve(theme.TEXT),
        )
        self._style_log_tags()
        if "farm" in self._views:
            self._views["farm"].on_theme_changed()
        self.root.update_idletasks()
        _profile_log("toggle_theme", t0)

    def _style_log_tags(self, *args: Any, **kwargs: Any) -> Any:
        return self.activity_view._style_log_tags(*args, **kwargs)

    def _ensure_toast_frame(self) -> ctk.CTkFrame:
        if self._toast_frame is not None and self._toast_frame.winfo_exists():
            return self._toast_frame
        toast = ctk.CTkFrame(
            self.root,
            height=40,
            fg_color=theme.CARD_2,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=10,
        )
        bar = ctk.CTkFrame(toast, width=4, height=22, fg_color=theme.BLUE, corner_radius=2)
        bar.pack(side="left", padx=(6, 0), pady=8)
        icon_lbl = ctk.CTkLabel(
            toast,
            text="",
            image=theme.make_icon("toast_info", theme.BLUE, size=16),
        )
        icon_lbl.pack(side="left", padx=(10, 4), pady=8)
        msg_lbl = ctk.CTkLabel(
            toast,
            text="",
            font=(self.font, 12, "bold"),
            text_color=theme.TEXT,
        )
        msg_lbl.pack(side="left", padx=(2, 10), pady=8)
        ctk.CTkButton(
            toast,
            text="",
            image=theme.make_icon("close", theme.TEXT_DIM, size=12),
            width=22,
            height=22,
            corner_radius=6,
            fg_color="transparent",
            hover_color=theme.HOVER,
            command=self._dismiss_toast,
        ).pack(side="right", padx=(0, 8), pady=8)

        self._toast_frame = toast
        self._toast_widgets = {"bar": bar, "icon": icon_lbl, "msg": msg_lbl}
        return toast

    def _cancel_toast_timers(self) -> None:
        if self._toast_after_id is not None:
            try:
                self.root.after_cancel(self._toast_after_id)
            except Exception:
                pass
            self._toast_after_id = None
        if self._toast_anim_id is not None:
            try:
                self.root.after_cancel(self._toast_anim_id)
            except Exception:
                pass
            self._toast_anim_id = None

    def _animate_toast(
        self,
        start_rely: float,
        end_rely: float,
        steps: int,
        ease_out: bool,
        on_done=None,
    ) -> None:
        step_idx = 0

        def _tick() -> None:
            nonlocal step_idx
            self._toast_anim_id = None
            if (
                not self.root.winfo_exists()
                or self._toast_frame is None
                or not self._toast_frame.winfo_exists()
            ):
                return
            step_idx += 1
            t = min(1.0, step_idx / max(1, steps))
            eased = (1.0 - (1.0 - t) ** 3) if ease_out else (t * t)
            rely = start_rely + (end_rely - start_rely) * eased
            self._toast_frame.place(relx=0.982, rely=rely, anchor="se")
            if step_idx < steps:
                self._toast_anim_id = self.root.after(16, _tick)
            elif on_done is not None:
                on_done()

        _tick()

    def show_toast(self, message: str, kind: str = "ok", duration_ms: int = 4000):
        if not self.root.winfo_exists():
            return
        self._cancel_toast_timers()

        accent_map = {
            "ok": theme.GREEN,
            "warn": theme.AMBER,
            "err": theme.RED,
            "info": theme.BLUE,
        }
        icon_map = {
            "ok": "toast_ok",
            "warn": "toast_warn",
            "err": "toast_err",
            "info": "toast_info",
        }
        accent = accent_map.get(kind, theme.BLUE)
        icon_name = icon_map.get(kind, "toast_info")

        toast = self._ensure_toast_frame()
        assert self._toast_widgets is not None
        theme.set_cfg(self._toast_widgets["bar"], fg_color=accent)
        theme.set_cfg(
            self._toast_widgets["icon"],
            image=theme.make_icon(icon_name, accent, size=16),
        )
        theme.set_cfg(self._toast_widgets["msg"], text=message)

        already_visible = bool(toast.winfo_manager())
        toast.lift()
        if already_visible:
            toast.place(relx=0.982, rely=0.972, anchor="se")
        else:
            self._animate_toast(start_rely=1.06, end_rely=0.972, steps=9, ease_out=True)

        self._toast_after_id = self.root.after(duration_ms, self._dismiss_toast)

    def _dismiss_toast(self):
        self._cancel_toast_timers()
        if (
            self._toast_frame is None
            or not self._toast_frame.winfo_exists()
            or not self._toast_frame.winfo_manager()
        ):
            return

        def _hide() -> None:
            if self._toast_frame is not None and self._toast_frame.winfo_exists():
                self._toast_frame.place_forget()

        self._animate_toast(start_rely=0.972, end_rely=1.08, steps=8, ease_out=False, on_done=_hide)

    def _game_display_name(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._game_display_name(*args, **kwargs)

    def _fetch_missing_game_names(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._fetch_missing_game_names(*args, **kwargs)

    def _schedule_game_preview(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._schedule_game_preview(*args, **kwargs)

    def _trigger_game_preview(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._trigger_game_preview(*args, **kwargs)

    def _game_preview_worker(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._game_preview_worker(*args, **kwargs)

    def _apply_game_info(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._apply_game_info(*args, **kwargs)

    def select_game(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view.select_game(*args, **kwargs)

    def _build_game_row(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_view._build_game_row(*args, **kwargs)

    def _refresh_games_settings(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_view._refresh_games_settings(*args, **kwargs)

    def add_game(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_view.add_game(*args, **kwargs)

    def edit_game(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_view.edit_game(*args, **kwargs)

    def remove_game(self, *args: Any, **kwargs: Any) -> Any:
        return self.settings_view.remove_game(*args, **kwargs)

    def _fetch_missing_avatars(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._fetch_missing_avatars(*args, **kwargs)

    def _avatar_worker(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._avatar_worker(*args, **kwargs)

    def _get_avatar_image(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._get_avatar_image(*args, **kwargs)

    def _open_menu(
        self,
        items: list[dict],
        anchor: tk.Widget,
        align: str = "right",
        min_width: int = 196,
    ):
        if self._active_menu is not None:
            self._active_menu.close()
            self._active_menu = None
        self._active_menu = FloatingMenu(
            self.root, self.font, items=items, anchor=anchor, align=align, min_width=min_width
        )

    def _show_game_picker_menu(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._show_game_picker_menu(*args, **kwargs)

    def _show_launch_split_menu(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._show_launch_split_menu(*args, **kwargs)

    def _show_account_overflow_menu(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._show_account_overflow_menu(*args, **kwargs)

    def _status_chip_style(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._status_chip_style(*args, **kwargs)

    def _on_accounts_search_key(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._on_accounts_search_key(*args, **kwargs)

    def _apply_accounts_search(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._apply_accounts_search(*args, **kwargs)

    def _on_friends_search_key(self, *args: Any, **kwargs: Any) -> Any:
        return self.friends_view._on_friends_search_key(*args, **kwargs)

    def _apply_friends_search(self, *args: Any, **kwargs: Any) -> Any:
        return self.friends_view._apply_friends_search(*args, **kwargs)

    def _toggle_select_all(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._toggle_select_all(*args, **kwargs)

    def _toggle_row_select(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._toggle_row_select(*args, **kwargs)

    def _filtered_accounts(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._filtered_accounts(*args, **kwargs)

    def _refresh_accounts(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._refresh_accounts(*args, **kwargs)

    def _update_account_row_by_id(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._update_account_row_by_id(*args, **kwargs)

    def _row_action(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._row_action(*args, **kwargs)

    def _apply_table_cols(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._apply_table_cols(*args, **kwargs)

    def _build_account_row(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._build_account_row(*args, **kwargs)

    def _update_account_row(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._update_account_row(*args, **kwargs)

    def _tick_sessions(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._tick_sessions(*args, **kwargs)

    def _build_event_timer_card(self):
        if theme.is_xmas():
            self._xmas_event_card = theme_xmas.SnowfallEventCard(
                self.sidebar,
                font_family=self.font,
                period_text=f"every {_format_countdown(self.storage.event_period)}",
                card_bg=theme.resolve(theme.CARD),
                track_bg=theme.resolve(theme.CARD_2),
                outer_bg=theme.resolve(theme.SIDE),
                border_color=theme.resolve(theme.BORDER),
                text_color=theme.resolve(theme.TEXT),
                text_dim=theme.resolve(theme.TEXT_DIM),
                urgent_color=theme.XMAS_GOLD,
                ice_fg=theme.XMAS_ICE_FG,
                clock_pil_factory=lambda sz: theme._render_vector_icon("clock", theme.XMAS_ICE_FG, sz),
                card_height=104,
            )
            self._xmas_event_card.pack(side="bottom", fill="x", padx=12, pady=(0, 0))
            self.event_period_lbl = None
            self.event_time_lbl = None
            self.event_progress = None
            self._xmas_event_bar = None
            self._event_last_remaining: int | None = None
            self._tick_event_timer()
            return

        card = ctk.CTkFrame(
            self.sidebar,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        card.pack(side="bottom", fill="x", padx=12, pady=(0, 0))

        head = ctk.CTkFrame(card, fg_color="transparent")
        head.pack(fill="x", padx=12, pady=(10, 0))
        ctk.CTkLabel(
            head,
            text=" All eggs reset",
            image=theme.make_icon("clock", theme.BLUE_FG, size=14),
            compound="left",
            height=18,
            font=(self.font, 12, "bold"),
            text_color=theme.TEXT_DIM,
        ).pack(side="left")
        self.event_period_lbl = ctk.CTkLabel(
            head,
            text=f"every {_format_countdown(self.storage.event_period)}",
            height=18,
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        )
        self.event_period_lbl.pack(side="right")

        time_row = ctk.CTkFrame(card, fg_color="transparent")
        time_row.pack(fill="x", padx=12, pady=(2, 4))
        self.event_time_lbl = ctk.CTkLabel(
            time_row,
            text="in --",
            font=(self.font, 22, "bold"),
            text_color=theme.TEXT,
        )
        self.event_time_lbl.pack(side="left")

        self.event_progress = ctk.CTkProgressBar(
            card,
            height=6,
            corner_radius=999,
            fg_color=theme.CARD_2,
            progress_color=theme.BLUE,
        )
        self.event_progress.set(0)
        self.event_progress.pack(fill="x", padx=12, pady=(0, 12))

        self._event_last_remaining: int | None = None
        self._tick_event_timer()

    def _event_remaining(self) -> int:
        period = max(10, int(self.storage.event_period or 300))
        elapsed = (time.time() - float(self.storage.event_anchor or 0.0)) % period
        return int(math.ceil(period - elapsed)) if elapsed > 0 else period

    def _tick_event_timer(self):
        if not self.root.winfo_exists():
            return
        period = max(10, int(self.storage.event_period or 300))
        remaining = self._event_remaining()
        urgent = remaining <= 30
        frac = max(0.0, min(1.0, 1.0 - (remaining / period)))
        try:
            if self._xmas_event_card is not None:
                self._xmas_event_card.update_timer(
                    f"in {_format_countdown(remaining)}",
                    fraction=frac,
                    urgent=urgent,
                    period_text=f"every {_format_countdown(period)}",
                )
            else:
                theme.set_cfg(
                    self.event_time_lbl,
                    text=f"in {_format_countdown(remaining)}",
                    text_color=theme.AMBER if urgent else theme.TEXT,
                )
                if self.event_progress is not None:
                    theme.set_cfg(
                        self.event_progress,
                        progress_color=theme.AMBER if urgent else theme.BLUE,
                    )
                    theme.set_progress(self.event_progress, frac)
        except Exception:
            pass
        last = self._event_last_remaining
        # Countdown wrapped around -> a new cycle started.
        if last is not None and remaining > last and last <= 5:
            self._append_log("Event timer: new event cycle started.")
            if self._xmas_event_card is not None:
                try:
                    self._xmas_event_card.trigger_flurry()
                except Exception:
                    pass
            try:
                self.show_toast("Event is happening now!", kind="info")
            except Exception:
                pass
        self._event_last_remaining = remaining
        # Re-align to the next whole second.
        delay = int((1.0 - (time.time() % 1.0)) * 1000) + 15
        self.root.after(max(50, delay), self._tick_event_timer)

    def _update_summary(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._update_summary(*args, **kwargs)

    def _friends_account_display(self, *args: Any, **kwargs: Any) -> Any:
        return self.friends_view._friends_account_display(*args, **kwargs)

    def _sync_friends_account_menu(self, *args: Any, **kwargs: Any) -> Any:
        return self.friends_view._sync_friends_account_menu(*args, **kwargs)

    def _update_friends_target_hint(self, *args: Any, **kwargs: Any) -> Any:
        return self.friends_view._update_friends_target_hint(*args, **kwargs)

    def _on_friends_account_changed(self, *args: Any, **kwargs: Any) -> Any:
        return self.friends_view._on_friends_account_changed(*args, **kwargs)

    def refresh_friends(self, *args: Any, **kwargs: Any) -> Any:
        return self.friends_view.refresh_friends(*args, **kwargs)

    def _friends_worker(self, *args: Any, **kwargs: Any) -> Any:
        return self.friends_view._friends_worker(*args, **kwargs)

    def _show_friends_empty(self, *args: Any, **kwargs: Any) -> Any:
        return self.friends_view._show_friends_empty(*args, **kwargs)

    def _build_friend_row(self, *args: Any, **kwargs: Any) -> Any:
        return self.friends_view._build_friend_row(*args, **kwargs)

    def _update_friend_row(self, *args: Any, **kwargs: Any) -> Any:
        return self.friends_view._update_friend_row(*args, **kwargs)

    def _refresh_friends_view(self, *args: Any, **kwargs: Any) -> Any:
        return self.friends_view._refresh_friends_view(*args, **kwargs)

    def join_friend(self, *args: Any, **kwargs: Any) -> Any:
        return self.friends_view.join_friend(*args, **kwargs)

    def _saved_server_key(self, *args: Any, **kwargs: Any) -> Any:
        return self.saved_servers_view._saved_server_key(*args, **kwargs)

    def _build_saved_server_row(self, *args: Any, **kwargs: Any) -> Any:
        return self.saved_servers_view._build_saved_server_row(*args, **kwargs)

    def _refresh_saved_servers_view(self, *args: Any, **kwargs: Any) -> Any:
        return self.saved_servers_view._refresh_saved_servers_view(*args, **kwargs)

    def post(self, kind: str, *args):
        self.q.put((kind, *args))

    def log(self, msg: str, acc_id: str | None = None):
        self.post("log", msg, acc_id)

    def _drain_queue(self):
        t0 = time.perf_counter() if _PROFILE_ENABLED else 0.0
        processed = 0
        self._in_drain = True
        try:
            while processed < _MAX_MSGS_PER_TICK:
                try:
                    kind, *args = self.q.get_nowait()
                except queue.Empty:
                    break
                processed += 1
                try:
                    self._handle_msg(kind, args)
                except Exception as e:
                    self._append_log(f"Internal error handling '{kind}': {e.__class__.__name__}: {e}")
            self._flush_dirty()
        finally:
            self._in_drain = False
            _profile_log(f"_drain_queue({processed})", t0)
            if self.root.winfo_exists():
                if processed >= _MAX_MSGS_PER_TICK:
                    delay = 16
                elif processed > 0:
                    delay = 25
                else:
                    delay = 100
                self.root.after(delay, self._drain_queue)

    def _flush_dirty(self):
        if self._pending_logs:
            self._flush_logs()

        if self._pending_farm_status is not None:
            st = self._pending_farm_status
            self._pending_farm_status = None
            self._views["farm"].on_status(st)
            self.set_farm_running(st.running)

        if self._dirty_full_accounts:
            self._dirty_full_accounts = False
            self._dirty_accounts.clear()
            self._dirty_summary = False
            self._refresh_accounts()
        elif self._dirty_accounts:
            ids = list(self._dirty_accounts)
            self._dirty_accounts.clear()
            for aid in ids:
                self._update_account_row_by_id(aid, update_summary=False)
            self._dirty_summary = True

        if self._dirty_friends:
            if self._active_nav == "friends":
                self._dirty_friends = False
                self._dirty_friends_avatars.clear()
                self._refresh_friends_view()
                self._dirty_summary = False
            else:
                self._dirty_summary = True
        elif self._dirty_friends_avatars:
            uids = list(self._dirty_friends_avatars)
            self._dirty_friends_avatars.clear()
            self._update_friends_avatars(uids)

        if self._dirty_saved:
            if self._active_nav == "saved":
                self._dirty_saved = False
                self._refresh_saved_servers_view()
                self._dirty_summary = False
            else:
                self._dirty_summary = True

        if self._dirty_games:
            if self._active_nav == "settings":
                self._dirty_games = False
                self._refresh_games_settings()

        if self._dirty_summary:
            self._dirty_summary = False
            self._update_summary()

    def _invalidate_account_avatar_cache(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._invalidate_account_avatar_cache(*args, **kwargs)

    def _update_friends_avatars(self, *args: Any, **kwargs: Any) -> Any:
        return self.friends_view._update_friends_avatars(*args, **kwargs)

    def _handle_msg(self, kind: str, args: list):
        if kind == "log":
            msg = args[0]
            acc_id = args[1] if len(args) > 1 else None
            self._append_log(msg, acc_id=acc_id)
        elif kind == "toast":
            self.show_toast(args[0], kind=args[1] if len(args) > 1 else "ok")
        elif kind == "status":
            acc_id, st = args
            if not self._find(acc_id):
                return
            self.status[acc_id] = st
            self._dirty_accounts.add(acc_id)
            self._dirty_summary = True
        elif kind == "username":
            acc_id, name, user_id = args
            self._set_username(acc_id, name, user_id)
        elif kind == "closing":
            acc_id = args[0]
            with self._pids_lock:
                closed_pid = self.pids.pop(acc_id, None)
            if closed_pid is not None and self.farm.get_target_pid() == closed_pid:
                self._pending_farm_retarget_acc_id = acc_id
            self.job_ids.pop(acc_id, None)
            self.server_counts.pop(acc_id, None)
            self.place_ids.pop(acc_id, None)
            self.started_at.pop(acc_id, None)
            self._handle_client_closed(closed_pid)
        elif kind == "started":
            acc_id, pid, job_id, place_id, srv_count = args
            if not self._find(acc_id):
                return
            with self._pids_lock:
                self.pids[acc_id] = pid
            self.place_ids[acc_id] = place_id
            self.started_at[acc_id] = time.time()
            if job_id:
                self.job_ids[acc_id] = job_id
                roblox_api.server_pool.mark_visited(place_id, job_id)
            else:
                self.job_ids.pop(acc_id, None)
            if srv_count:
                self.server_counts[acc_id] = srv_count
            else:
                self.server_counts.pop(acc_id, None)
            self.status[acc_id] = RUNNING
            self._dirty_accounts.add(acc_id)
            self._dirty_summary = True
            if self._pending_farm_retarget_acc_id == acc_id:
                self._pending_farm_retarget_acc_id = None
                self.farm.set_target_pid(pid)
            if self._active_nav in ("farm", "settings") and "farm" in self._views:
                self._views["farm"].refresh_targets()
            if place_id:
                self.root.after(2000, lambda p=place_id, a=acc_id: self._schedule_hop_prefetch(p, a))
        elif kind == "cleared":
            with self._pids_lock:
                self.pids.clear()
            self.job_ids.clear()
            self.server_counts.clear()
            self.place_ids.clear()
            self.started_at.clear()
            for a in self.storage.accounts:
                if self.status.get(a.id) in (RUNNING, LAUNCHING):
                    self.status[a.id] = IDLE
            self._dirty_full_accounts = True
            self._dirty_summary = True
            if self.farm.get_target_pid() is not None:
                self.farm.set_target_pid(None)
            if "farm" in self._views:
                self._views["farm"].refresh_targets()
        elif kind == "alive":
            self._update_alive(args[0])
        elif kind == "game_info":
            place_id, info = args
            if info:
                self._game_cache[place_id] = info
                # Auto-fill real Roblox game name for any saved game still named "Place <id>"
                updated = False
                for g in self.storage.saved_games:
                    if g.place_id == place_id and (not g.name or g.name == f"Place {place_id}"):
                        g.name = info["name"]
                        updated = True
                if updated:
                    try:
                        self.storage.save()
                    except Exception:
                        pass
                    self._dirty_games = True
                if place_id == self._last_preview_place:
                    self._apply_game_info(info)
            elif place_id == self._last_preview_place:
                theme.set_cfg(self.game_meta_lbl, text="Ready to launch")
        elif kind == "avatar":
            user_id, png_bytes = args
            self._avatar_fetching.discard(user_id)
            if png_bytes:
                self._avatar_bytes[user_id] = png_bytes
                affected = self._invalidate_account_avatar_cache(user_id=user_id)
                for aid in affected:
                    self._dirty_accounts.add(aid)
        elif kind == "friends_loaded":
            req_id, acc_id, resolved_uid, friends = args
            if req_id != self._friends_req_id:
                return
            self._friends_loading = False
            self._friends_error = None
            self._friends_list = friends
            acc = self._find(acc_id)
            if acc and resolved_uid and acc.user_id != resolved_uid:
                acc.user_id = resolved_uid
                try:
                    self.storage.save()
                except Exception:
                    pass
            if hasattr(self, "btn_refresh_friends"):
                theme.set_cfg(self.btn_refresh_friends, state="normal", text=" Refresh")
            self._dirty_friends = True
            self._dirty_summary = True
        elif kind == "friends_error":
            req_id, err_msg = args
            if req_id != self._friends_req_id:
                return
            self._friends_loading = False
            self._friends_error = err_msg
            if hasattr(self, "btn_refresh_friends"):
                theme.set_cfg(self.btn_refresh_friends, state="normal", text=" Refresh")
            self.show_toast(err_msg, kind="err")
            self._dirty_friends = True
        elif kind == "friends_avatars":
            avatar_map = args[0]
            if avatar_map:
                self._avatar_bytes.update(avatar_map)
                self._dirty_friends_avatars.update(avatar_map.keys())
        elif kind == "farm_status":
            self._pending_farm_status = args[0]
        elif kind == "farm_log":
            msg = args[0]
            self._append_log(f"[Farm] {msg}")
            self._views["farm"].on_log(msg)
        elif kind == "feature_event":
            feature_id, event, payload = args[0], args[1], args[2]
            self._views["farm"].on_feature_event(feature_id, event, payload)
        elif kind == "hotkey":
            action_id = args[0] if args else ""
            phase = args[1] if len(args) > 1 else "fire"
            key_lbl = self.storage.hotkeys.display(action_id) if action_id in HOTKEY_ACTION_MAP else ""
            if action_id == "farm_toggle" and phase == "fire":
                if not self.farm.available:
                    return
                was_running = self.farm.is_running()
                now_running = self.farm.toggle()
                if now_running and not was_running:
                    self.show_toast(f"Farm started ({key_lbl})", kind="ok")
                elif was_running and not now_running:
                    self.show_toast(f"Farm stopped ({key_lbl})", kind="info")
            elif action_id == "farm_estop" and phase == "fire":
                if not self.farm.available:
                    return
                self.farm.stop(emergency=True)
                self.show_toast(f"Emergency stop ({key_lbl})", kind="warn")
            elif action_id == "respawn" and phase == "fire":
                if "respawn" in self._hotkey_conflicts:
                    return
                cfg = self.storage.hotkeys.to_respawn_config()
                if not cfg.enabled:
                    return
                self.respawn_service.trigger(
                    cfg,
                    on_done=lambda res: self.post("respawn_done", res),
                )
            elif action_id in ("hop_server", "rejoin"):
                self._hotkey_hop(action_id, phase)
        elif kind == "respawn_done":
            res = args[0]
            if res.triggered:
                lbl = display_binding(res.key)
                self.show_toast(f"Respawned ({lbl})", kind="ok")
                self._append_log(f"[Respawn] Respawned via {lbl} ({res.elapsed_ms:.0f} ms).")
            elif res.reason.startswith("error:"):
                self._append_log(f"[Respawn] Error: {res.reason}")
                self.show_toast(f"Respawn failed: {res.reason}", kind="err")
        elif kind == "hotkey_conflicts":
            conflicts_map = dict(args[0]) if args and isinstance(args[0], dict) else {}
            self._hotkey_conflicts = conflicts_map
            self._refresh_hotkey_card_ui()
            self._refresh_dynamic_hotkey_labels()
            if conflicts_map:
                first_aid = next(iter(conflicts_map))
                adef = HOTKEY_ACTION_MAP.get(first_aid)
                a_lbl = adef.label if adef else first_aid
                key_txt = display_binding(self.storage.hotkeys.get(first_aid).key)
                first_src = conflicts_map[first_aid][0].source_label
                self.show_toast(
                    f"{a_lbl} hotkey disabled: {key_txt} overlaps with {first_src}",
                    kind="warn",
                    duration_ms=5500,
                )
                for aid, cs in conflicts_map.items():
                    lbl = HOTKEY_ACTION_MAP[aid].label if aid in HOTKEY_ACTION_MAP else aid
                    sources = "; ".join(c.source_label for c in cs)
                    self._append_log(
                        f"[Hotkey] Warning: {lbl} disabled due to overlap: {sources}"
                    )
            else:
                self._append_log("[Hotkey] All hotkey conflicts resolved.")
        elif kind == "update_checked":
            res, manual = args[0], bool(args[1]) if len(args) > 1 else False
            self._render_update_result(res, manual=manual)
        elif kind == "update_progress":
            done, total = int(args[0]), int(args[1])
            if hasattr(self, "_update_progress_bar"):
                if total > 0:
                    frac = min(1.0, max(0.0, done / total))
                    self._update_progress_bar.set(frac)
                    self._update_progress_lbl.configure(
                        text=f"Downloading… {int(frac * 100)}% ({done // 1024} / {total // 1024} KB)"
                    )
                else:
                    self._update_progress_lbl.configure(text=f"Downloading… {done // 1024} KB")
        elif kind == "update_ready":
            u_kind, u_ver, swap_script = args[0], args[1], args[2]
            self._finish_update_and_restart(u_kind, u_ver, swap_script)
        elif kind == "update_error":
            err_msg = str(args[0])
            self._update_installing = False
            if hasattr(self, "_update_install_btn"):
                theme.set_cfg(self._update_install_btn, state="normal", text="Retry Update")
                theme.set_cfg(self._update_check_btn, state="normal")
                self._update_progress_lbl.configure(text=f"Error: {err_msg}")
            self._append_log(f"[Updater] Error: {err_msg}")
            self.show_toast(f"Update failed: {err_msg}", kind="err", duration_ms=5500)
        elif kind == "done":
            self._set_busy(False)

    def _append_log(self, *args: Any, **kwargs: Any) -> Any:
        return self.activity_view._append_log(*args, **kwargs)

    def _flush_logs(self, *args: Any, **kwargs: Any) -> Any:
        return self.activity_view._flush_logs(*args, **kwargs)

    def _clear_log(self, *args: Any, **kwargs: Any) -> Any:
        return self.activity_view._clear_log(*args, **kwargs)

    def _set_busy(self, busy: bool):
        self.busy = busy
        state = "disabled" if busy else "normal"
        theme.set_cfg(self.btn_launch_all, state=state)
        theme.set_cfg(self.btn_hop, state=state)
        theme.set_cfg(self.btn_rejoin, state=state)
        # Update visible account rows in-place (no destroy/rebuild)
        for acc in self._filtered_accounts():
            if acc.id in self._row_widgets:
                self._update_account_row(acc)
        if self._active_nav == "friends":
            self._refresh_friends_view()
        else:
            self._dirty_friends = True
        if self._active_nav == "saved":
            self._refresh_saved_servers_view()
        else:
            self._dirty_saved = True

    def _find(self, acc_id: str) -> Account | None:
        return next((a for a in self.storage.accounts if a.id == acc_id), None)

    def _selected_accounts(self) -> list[Account]:
        return [a for a in self.storage.accounts if a.id in self.selected_ids]

    def add_account(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view.add_account(*args, **kwargs)

    def edit_account(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view.edit_account(*args, **kwargs)

    def remove_accounts(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view.remove_accounts(*args, **kwargs)

    def validate_all(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view.validate_all(*args, **kwargs)

    def _start_validate(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._start_validate(*args, **kwargs)

    def _validate_worker(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._validate_worker(*args, **kwargs)

    def _set_username(self, *args: Any, **kwargs: Any) -> Any:
        return self.accounts_view._set_username(*args, **kwargs)

    def _target_accounts(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl._target_accounts(*args, **kwargs)

    def launch_selected(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl.launch_selected(*args, **kwargs)

    def launch_all(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl.launch_all(*args, **kwargs)

    def hop_server(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl.hop_server(*args, **kwargs)

    def rejoin(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl.rejoin(*args, **kwargs)

    def save_current_server(self, *args: Any, **kwargs: Any) -> Any:
        return self.saved_servers_view.save_current_server(*args, **kwargs)

    def remove_saved_server(self, *args: Any, **kwargs: Any) -> Any:
        return self.saved_servers_view.remove_saved_server(*args, **kwargs)

    def join_saved_server(self, *args: Any, **kwargs: Any) -> Any:
        return self.saved_servers_view.join_saved_server(*args, **kwargs)

    def _on_server_mode_changed(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl._on_server_mode_changed(*args, **kwargs)

    def _schedule_hop_prefetch(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl._schedule_hop_prefetch(*args, **kwargs)

    def _start_launch(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl._start_launch(*args, **kwargs)

    def _launch_worker(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl._launch_worker(*args, **kwargs)

    def _safe_cookie(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl._safe_cookie(*args, **kwargs)

    def _launch_one(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl._launch_one(*args, **kwargs)

    def _close_single_account(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl._close_single_account(*args, **kwargs)

    def _close_single_worker(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl._close_single_worker(*args, **kwargs)

    def close_all(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl.close_all(*args, **kwargs)

    def _close_worker(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl._close_worker(*args, **kwargs)

    def _monitor_clients(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl._monitor_clients(*args, **kwargs)

    def _handle_client_closed(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl._handle_client_closed(*args, **kwargs)

    def _update_alive(self, *args: Any, **kwargs: Any) -> Any:
        return self.launch_ctl._update_alive(*args, **kwargs)
