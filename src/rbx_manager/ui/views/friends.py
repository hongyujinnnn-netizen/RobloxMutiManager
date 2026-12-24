"""FriendsView extracted from App shell."""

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


class FriendsView:
    def __init__(self, app: Any) -> None:
        self.app = app

    def _build_friends_view(self):
        view = ctk.CTkFrame(self.app.views_container, fg_color="transparent")
        view.grid_columnconfigure(0, weight=1)
        view.grid_rowconfigure(2, weight=1)
        self.app._views["friends"] = view

        hdr = ctk.CTkFrame(view, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=20, pady=(0, 10))
        ctk.CTkLabel(
            hdr, text="Join friends", font=(self.app.font, 16, "bold"), text_color=theme.TEXT
        ).pack(side="left")

        right_hdr = ctk.CTkFrame(hdr, fg_color="transparent")
        right_hdr.pack(side="right")

        ctk.CTkLabel(
            right_hdr, text="Account:", font=(self.app.font, 12), text_color=theme.TEXT_DIM
        ).pack(side="left", padx=(0, 6))

        self.app.friends_acc_var = tk.StringVar(value="No accounts")
        self.app.friends_acc_menu = ctk.CTkOptionMenu(
            right_hdr,
            values=["No accounts"],
            variable=self.app.friends_acc_var,
            command=self._on_friends_account_changed,
            width=190,
            height=34,
            corner_radius=8,
            fg_color=theme.CARD,
            button_color=theme.CARD_2,
            button_hover_color=theme.HOVER,
            dropdown_fg_color=theme.CARD,
            dropdown_hover_color=theme.HOVER,
            dropdown_text_color=theme.TEXT,
            text_color=theme.TEXT,
            font=(self.app.font, 12, "bold"),
        )
        self.app.friends_acc_menu.pack(side="left", padx=(0, 8))

        self.app.btn_refresh_friends = ctk.CTkButton(
            right_hdr,
            text=" Refresh",
            image=theme.make_icon("refresh", "#FFFFFF", size=14),
            compound="left",
            width=102,
            height=34,
            corner_radius=8,
            fg_color=theme.accent("primary"),
            hover_color=theme.accent_hover("primary"),
            text_color="#FFFFFF",
            font=(self.app.font, 13, "bold"),
            command=self.refresh_friends,
        )
        self.app.btn_refresh_friends.pack(side="left")

        # Filter + target hint toolbar
        flt = ctk.CTkFrame(view, fg_color="transparent")
        flt.grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 10))

        self.app.friends_search_var = tk.StringVar()
        self.app.friends_search_entry = ctk.CTkEntry(
            flt,
            textvariable=self.app.friends_search_var,
            placeholder_text="Search friends or game…",
            width=240,
            height=32,
            corner_radius=8,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            text_color=theme.TEXT,
            placeholder_text_color=theme.TEXT_DIM,
            font=(self.app.font, 12),
        )
        self.app.friends_search_entry.pack(side="left", padx=(0, 12))
        self.app.friends_search_entry.bind("<KeyRelease>", self._on_friends_search_key)

        self.app.friends_ingame_only_var = tk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            flt,
            text="In-Game only",
            variable=self.app.friends_ingame_only_var,
            command=self._refresh_friends_view,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=5,
            border_width=2,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.app.font, 12),
        ).pack(side="left")

        self.app.friends_target_lbl = ctk.CTkLabel(
            flt,
            text="",
            font=(self.app.font, 12),
            text_color=theme.TEXT_DIM,
        )
        self.app.friends_target_lbl.pack(side="right")

        card = ctk.CTkFrame(
            view,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        card.grid(row=2, column=0, sticky="nsew", padx=20, pady=(0, 16))
        card.grid_columnconfigure(0, weight=1)
        card.grid_rowconfigure(0, weight=1)

        self.app.friends_scroll = ctk.CTkScrollableFrame(card, fg_color="transparent", corner_radius=0)
        self.app.friends_scroll.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
        self.app.friends_scroll.grid_columnconfigure(0, weight=1)
        theme.enable_smooth_scroll(self.app.friends_scroll)
        self.app._add_frost_corners(card, size=20)

    def _on_friends_search_key(self, _event=None):
        q = self.app.friends_search_var.get().strip().lower() if hasattr(self.app, "friends_search_var") else ""
        if q == self.app._last_friends_query:
            if self.app._friends_search_after_id is not None:
                try:
                    self.app.root.after_cancel(self.app._friends_search_after_id)
                except Exception:
                    pass
                self.app._friends_search_after_id = None
            return
        if self.app._friends_search_after_id is not None:
            try:
                self.app.root.after_cancel(self.app._friends_search_after_id)
            except Exception:
                pass
        self.app._friends_search_after_id = self.app.root.after(150, self._apply_friends_search)

    def _apply_friends_search(self):
        self.app._friends_search_after_id = None
        q = self.app.friends_search_var.get().strip().lower() if hasattr(self.app, "friends_search_var") else ""
        if q == self.app._last_friends_query:
            return
        self.app._last_friends_query = q
        self._refresh_friends_view()

    def _friends_account_display(self, acc: Account) -> str:
        return f"{acc.label} (@{acc.username})" if acc.username else acc.label

    def _sync_friends_account_menu(self):
        if not hasattr(self.app, "friends_acc_menu"):
            return
        if not self.app.storage.accounts:
            self.app._friends_acc_map = {}
            self.app._friends_account_id = None
            self.app.friends_acc_menu.configure(values=["No accounts"], state="disabled")
            self.app.friends_acc_var.set("No accounts")
            return

        new_map: dict[str, str] = {}
        values: list[str] = []
        selected_display: str | None = None
        for idx, acc in enumerate(self.app.storage.accounts):
            base = self._friends_account_display(acc)
            disp = base if base not in new_map else f"{base} #{idx + 1}"
            new_map[disp] = acc.id
            values.append(disp)
            if acc.id == self.app._friends_account_id:
                selected_display = disp

        self.app._friends_acc_map = new_map
        if selected_display is None:
            selected_display = values[0]
            self.app._friends_account_id = new_map[selected_display]
        self.app.friends_acc_menu.configure(values=values, state="normal")
        self.app.friends_acc_var.set(selected_display)

    def _update_friends_target_hint(self):
        if not hasattr(self.app, "friends_target_lbl"):
            return
        if not self.app.storage.accounts:
            theme.set_cfg(self.app.friends_target_lbl, text="")
            return
        sel = self.app._selected_accounts()
        if sel:
            hint = f"Joining with: {len(sel)} selected account(s)"
        else:
            running = [a for a in self.app.storage.accounts if self.app.status.get(a.id) == RUNNING]
            if running:
                hint = f"Joining with: {len(running)} running account(s)"
            else:
                hint = f"Joining with: all {len(self.app.storage.accounts)} account(s)"
        theme.set_cfg(self.app.friends_target_lbl, text=hint)

    def _on_friends_account_changed(self, choice: str):
        acc_id = self.app._friends_acc_map.get(choice)
        if acc_id and acc_id != self.app._friends_account_id:
            self.app._friends_account_id = acc_id
            self.refresh_friends()

    def refresh_friends(self):
        if self.app._friends_loading:
            return
        if not self.app.storage.accounts:
            self.app._friends_list = []
            self.app._friends_error = None
            self._refresh_friends_view()
            return
        self._sync_friends_account_menu()
        acc = self.app._find(self.app._friends_account_id) if self.app._friends_account_id else self.app.storage.accounts[0]
        if not acc:
            return
        self.app._friends_account_id = acc.id
        self.app._friends_loading = True
        self.app._friends_loaded_once = True
        self.app._friends_error = None
        self.app._friends_req_id += 1
        req_id = self.app._friends_req_id
        self.app.btn_refresh_friends.configure(state="disabled", text=" Loading…")
        self._refresh_friends_view()
        threading.Thread(target=self._friends_worker, args=(req_id, acc), daemon=True).start()

    def _friends_worker(self, req_id: int, acc: Account):
        try:
            cookie = acc.cookie
            resolved_uid, friends = roblox_api.get_friends_with_presence(cookie, user_id=acc.user_id)
            self.app.post("friends_loaded", req_id, acc.id, resolved_uid, friends)
            # Fetch avatars for in-game and online friends (up to 40) in background
            to_fetch = [
                f["user_id"]
                for f in friends
                if f.get("presence_type") in (1, 2, 3) and f["user_id"] not in self.app._avatar_bytes
            ][:40]
            if to_fetch:
                avatars = roblox_api.get_avatar_headshots_batch(to_fetch)
                if avatars:
                    self.app.post("friends_avatars", avatars)
        except roblox_api.InvalidCookieError as e:
            self.app.post("status", acc.id, EXPIRED)
            self.app.post("friends_error", req_id, str(e))
            self.app.log(f"'{acc.label}' (Join friends): {e}", acc_id=acc.id)
        except roblox_api.RobloxApiError as e:
            self.app.post("friends_error", req_id, str(e))
            self.app.log(f"Join friends error: {e}", acc_id=acc.id)
        except Exception as e:
            self.app.post("friends_error", req_id, f"Could not load friends: {e}")
            self.app.log(f"Join friends error: {e.__class__.__name__}: {e}", acc_id=acc.id)

    def _show_friends_empty(self, text: str, text_color=None, wraplength: int = 0) -> None:
        for fid in self.app._friends_visible_order:
            refs = self.app._friends_row_widgets.get(fid)
            if refs is not None:
                refs["card"].grid_remove()
                refs["grid_row"] = None
        self.app._friends_visible_order = []
        color = text_color if text_color is not None else theme.TEXT_DIM
        if self.app._friends_empty_lbl is None:
            self.app._friends_empty_lbl = ctk.CTkLabel(
                self.app.friends_scroll,
                text=text,
                font=(self.app.font, 13),
                text_color=color,
                wraplength=wraplength,
            )
        else:
            theme.set_cfg(
                self.app._friends_empty_lbl,
                text=text,
                text_color=color,
                wraplength=wraplength,
            )
        self.app._friends_empty_lbl.grid(row=0, column=0, pady=36)

    def _build_friend_row(self, friend: dict) -> dict:
        fid = friend["user_id"]
        card = ctk.CTkFrame(
            self.app.friends_scroll,
            fg_color=theme.CARD_2,
            corner_radius=10,
        )

        av_lbl = ctk.CTkLabel(card, text="")
        av_lbl.pack(side="left", padx=(12, 10), pady=10)

        info = ctk.CTkFrame(card, fg_color="transparent")
        info.pack(side="left", fill="x", expand=True, pady=8)

        name_row = ctk.CTkFrame(info, fg_color="transparent")
        name_row.pack(anchor="w")
        dname_lbl = ctk.CTkLabel(
            name_row, text="", font=(self.app.font, 13, "bold"), text_color=theme.TEXT
        )
        dname_lbl.pack(side="left")
        uname_lbl = ctk.CTkLabel(
            name_row, text="", font=(self.app.font, 12), text_color=theme.TEXT_DIM
        )

        meta_row = ctk.CTkFrame(info, fg_color="transparent")
        meta_row.pack(anchor="w", pady=(2, 0))
        chip = ctk.CTkFrame(meta_row, fg_color=theme.CHIP_IDL_BG, corner_radius=999)
        chip.pack(side="left", padx=(0, 8))
        chip_lbl = ctk.CTkLabel(
            chip, text="Offline", font=(self.app.font, 11, "bold"), text_color=theme.CHIP_IDL_FG
        )
        chip_lbl.pack(padx=8, pady=1)

        loc_lbl = ctk.CTkLabel(
            meta_row, text="", font=(self.app.font, 12), text_color=theme.TEXT_DIM
        )

        join_btn = ctk.CTkButton(
            card,
            text=" Join",
            image=theme.make_icon("play", "#FFFFFF", size=13),
            compound="left",
            width=88,
            height=32,
            corner_radius=8,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color="#FFFFFF",
            font=(self.app.font, 12, "bold"),
        )

        refs = {
            "card": card,
            "av_lbl": av_lbl,
            "dname_lbl": dname_lbl,
            "uname_lbl": uname_lbl,
            "uname_shown": False,
            "chip": chip,
            "chip_lbl": chip_lbl,
            "loc_lbl": loc_lbl,
            "loc_shown": False,
            "join_btn": join_btn,
            "join_shown": False,
            "grid_row": None,
            "friend": friend,
        }
        join_btn.configure(command=lambda r=refs: self.join_friend(r["friend"]))
        self.app._friends_row_widgets[fid] = refs
        return refs

    def _update_friend_row(self, friend: dict, busy_state: str) -> None:
        fid = friend["user_id"]
        refs = self.app._friends_row_widgets[fid]
        refs["friend"] = friend

        ptype = friend.get("presence_type", 0)
        dname = friend.get("display_name") or friend.get("username") or str(fid)
        uname = friend.get("username") or ""
        loc = friend.get("last_location") or "Offline"
        gid = friend.get("game_id")

        av_img = self.app._friends_avatar_imgs.get(fid)
        if av_img is None:
            av_img = theme.make_avatar_image(
                self.app._avatar_bytes.get(fid),
                dname,
                theme.avatar_color(uname or str(fid)),
                size=36,
                seed=str(fid),
            )
            self.app._friends_avatar_imgs[fid] = av_img
        theme.set_cfg(refs["av_lbl"], image=av_img)
        theme.set_cfg(refs["dname_lbl"], text=dname)

        want_uname = bool(uname and uname.lower() != dname.lower())
        if want_uname:
            theme.set_cfg(refs["uname_lbl"], text=f"  @{uname}")
            if not refs["uname_shown"]:
                refs["uname_lbl"].pack(side="left")
                refs["uname_shown"] = True
        elif refs["uname_shown"]:
            refs["uname_lbl"].pack_forget()
            refs["uname_shown"] = False

        if ptype == 2:
            chip_bg, chip_fg, chip_txt = theme.CHIP_RUN_BG, theme.CHIP_RUN_FG, "● In-Game"
        elif ptype == 1:
            chip_bg, chip_fg, chip_txt = theme.CHIP_BLUE_BG, theme.BLUE_FG, "● Online"
        elif ptype == 3:
            chip_bg, chip_fg, chip_txt = theme.CHIP_LCH_BG, theme.CHIP_LCH_FG, "● Studio"
        else:
            chip_bg, chip_fg, chip_txt = theme.CHIP_IDL_BG, theme.CHIP_IDL_FG, "Offline"

        theme.set_cfg(refs["chip"], fg_color=chip_bg)
        theme.set_cfg(refs["chip_lbl"], text=chip_txt, text_color=chip_fg)

        if ptype == 2:
            loc_text = f"{loc}  ·  Server {gid[:8]}…" if gid else loc
            theme.set_cfg(refs["loc_lbl"], text=loc_text)
            if not refs["loc_shown"]:
                refs["loc_lbl"].pack(side="left")
                refs["loc_shown"] = True
            theme.set_cfg(refs["join_btn"], state=busy_state)
            if not refs["join_shown"]:
                refs["join_btn"].pack(side="right", padx=12, pady=10)
                refs["join_shown"] = True
        else:
            if refs["loc_shown"]:
                refs["loc_lbl"].pack_forget()
                refs["loc_shown"] = False
            if refs["join_shown"]:
                refs["join_btn"].pack_forget()
                refs["join_shown"] = False

    def _refresh_friends_view(self):
        if not hasattr(self.app, "friends_scroll"):
            return
        self.app._dirty_friends = False

        if not self.app.storage.accounts:
            self._show_friends_empty("Add an account in the Accounts tab first to see your friends.")
            self.app._update_summary()
            return

        if self.app._friends_loading:
            self._show_friends_empty("Loading friends list…")
            self.app._update_summary()
            return

        if self.app._friends_error:
            self._show_friends_empty(self.app._friends_error, text_color=theme.CHIP_ERR_FG, wraplength=600)
            self.app._update_summary()
            return

        if not self.app._friends_loaded_once:
            self._show_friends_empty("Click 'Refresh' to load friends currently in-game.")
            self.app._update_summary()
            return

        # Prune rows for users no longer in the friend list
        valid_fids = {f["user_id"] for f in self.app._friends_list}
        removed_fids = [fid for fid in list(self.app._friends_row_widgets.keys()) if fid not in valid_fids]
        for fid in removed_fids:
            refs = self.app._friends_row_widgets.pop(fid, None)
            if refs is not None:
                try:
                    refs["card"].destroy()
                except Exception:
                    pass
            self.app._friends_avatar_imgs.pop(fid, None)
        if removed_fids:
            self.app._friends_visible_order = [
                fid for fid in self.app._friends_visible_order if fid in valid_fids
            ]

        query = self.app.friends_search_var.get().strip().lower() if hasattr(self.app, "friends_search_var") else ""
        ingame_only = self.app.friends_ingame_only_var.get() if hasattr(self.app, "friends_ingame_only_var") else True

        filtered = []
        for f in self.app._friends_list:
            if ingame_only and f.get("presence_type") != 2:
                continue
            if query:
                hay = f"{f.get('display_name', '')} {f.get('username', '')} {f.get('last_location', '')}".lower()
                if query not in hay:
                    continue
            filtered.append(f)

        if not filtered:
            if not self.app._friends_list:
                empty_msg = "This account has no friends yet."
            elif ingame_only and not query:
                empty_msg = "No friends are currently in-game. Uncheck 'In-Game only' to see all friends."
            else:
                empty_msg = "No friends match your filter."
            self._show_friends_empty(empty_msg)
            self.app._update_summary()
            return

        if self.app._friends_empty_lbl is not None:
            self.app._friends_empty_lbl.grid_remove()

        new_order = [f["user_id"] for f in filtered]
        for friend in filtered:
            if friend["user_id"] not in self.app._friends_row_widgets:
                self._build_friend_row(friend)

        if new_order != self.app._friends_visible_order:
            new_set = set(new_order)
            for old_fid in self.app._friends_visible_order:
                if old_fid not in new_set:
                    refs = self.app._friends_row_widgets.get(old_fid)
                    if refs is not None:
                        refs["card"].grid_remove()
                        refs["grid_row"] = None
            for idx, fid in enumerate(new_order):
                refs = self.app._friends_row_widgets[fid]
                if refs["grid_row"] != idx:
                    refs["card"].grid(row=idx, column=0, sticky="ew", padx=6, pady=4)
                    refs["grid_row"] = idx
            self.app._friends_visible_order = new_order

        busy_state = "disabled" if self.app.busy else "normal"
        for friend in filtered:
            self._update_friend_row(friend, busy_state)

        self.app._update_summary()

    def join_friend(self, friend: dict):
        if not self.app.storage.accounts:
            messagebox.showinfo("Join Friends", "Add some accounts first.", parent=self.app.root)
            return
        if self.app.busy:
            return
        if friend.get("place_id"):
            self.app.place_var.set(friend["place_id"])
        self.app._switch_nav("accounts")
        self.app._start_launch(self.app._target_accounts(), action="join_friend", friend=friend)

    def _update_friends_avatars(self, user_ids: list[int]) -> None:
        """Rebuild and apply avatar CTkImages only for affected friend rows."""
        by_uid = {f["user_id"]: f for f in self.app._friends_list}
        for uid in user_ids:
            self.app._friends_avatar_imgs.pop(uid, None)
            refs = self.app._friends_row_widgets.get(uid)
            if refs is None:
                continue
            friend = by_uid.get(uid)
            dname = (
                (friend.get("display_name") or friend.get("username") or str(uid))
                if friend
                else str(uid)
            )
            uname = (friend.get("username") or "") if friend else ""
            av_img = theme.make_avatar_image(
                self.app._avatar_bytes.get(uid),
                dname,
                theme.avatar_color(uname or str(uid)),
                size=36,
            )
            self.app._friends_avatar_imgs[uid] = av_img
            theme.set_cfg(refs["av_lbl"], image=av_img)
