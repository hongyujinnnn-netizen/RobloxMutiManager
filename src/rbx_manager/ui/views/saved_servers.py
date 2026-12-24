"""SavedServersView extracted from App shell."""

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
from ..dialogs import SaveServerDialog
from ..widgets import *


class SavedServersView:
    def __init__(self, app: Any) -> None:
        self.app = app

    def _build_saved_servers_view(self):
        view = ctk.CTkFrame(self.app.views_container, fg_color="transparent")
        view.grid_columnconfigure(0, weight=1)
        view.grid_rowconfigure(1, weight=1)
        self.app._views["saved"] = view

        hdr = ctk.CTkFrame(view, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=20, pady=(0, 12))
        ctk.CTkLabel(
            hdr, text="Saved servers", font=(self.app.font, 16, "bold"), text_color=theme.TEXT
        ).pack(side="left")
        ctk.CTkButton(
            hdr,
            text=" Save Server",
            image=theme.make_icon("star", "#FFFFFF", size=15),
            compound="left",
            height=34,
            corner_radius=8,
            fg_color=theme.accent("primary"),
            hover_color=theme.accent_hover("primary"),
            text_color="#FFFFFF",
            font=(self.app.font, 13, "bold"),
            command=self.save_current_server,
        ).pack(side="right")

        card = ctk.CTkFrame(
            view,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        card.grid(row=1, column=0, sticky="nsew", padx=20, pady=(0, 16))
        card.grid_columnconfigure(0, weight=1)
        card.grid_rowconfigure(0, weight=1)

        self.app.saved_scroll = ctk.CTkScrollableFrame(card, fg_color="transparent", corner_radius=0)
        self.app.saved_scroll.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
        self.app.saved_scroll.grid_columnconfigure(0, weight=1)
        theme.enable_smooth_scroll(self.app.saved_scroll)
        self.app._add_frost_corners(card, size=20)

    @staticmethod
    def _saved_server_key(srv: SavedServer) -> str:
        return f"{srv.place_id}:{srv.job_id}"

    def _build_saved_server_row(self, srv: SavedServer) -> dict:
        key = self._saved_server_key(srv)
        card = ctk.CTkFrame(
            self.app.saved_scroll,
            fg_color=theme.CARD_2,
            corner_radius=10,
        )

        info = ctk.CTkFrame(card, fg_color="transparent")
        info.pack(side="left", fill="x", expand=True, padx=14, pady=10)
        name_lbl = ctk.CTkLabel(
            info, text=srv.name, font=(self.app.font, 13, "bold"), text_color=theme.TEXT
        )
        name_lbl.pack(anchor="w")
        sub_lbl = ctk.CTkLabel(
            info,
            text=f"Place {srv.place_id} · Job {srv.job_id[:12]}…",
            font=("Consolas", 11),
            text_color=theme.TEXT_DIM,
        )
        sub_lbl.pack(anchor="w", pady=(2, 0))

        btns = ctk.CTkFrame(card, fg_color="transparent")
        btns.pack(side="right", padx=12, pady=10)
        join_btn = ctk.CTkButton(
            btns,
            text=" Join",
            image=theme.make_icon("play", "#FFFFFF", size=13),
            compound="left",
            width=84,
            height=32,
            corner_radius=8,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color="#FFFFFF",
            font=(self.app.font, 12, "bold"),
        )
        join_btn.pack(side="left", padx=(0, 6))
        del_btn = ctk.CTkButton(
            btns,
            text="",
            image=theme.make_icon("trash", theme.CHIP_ERR_FG, size=14),
            width=32,
            height=32,
            corner_radius=8,
            fg_color=theme.CARD,
            hover_color=theme.CHIP_ERR_BG,
        )
        del_btn.pack(side="left")

        refs = {
            "card": card,
            "name_lbl": name_lbl,
            "sub_lbl": sub_lbl,
            "join_btn": join_btn,
            "del_btn": del_btn,
            "grid_row": None,
            "srv": srv,
        }
        join_btn.configure(command=lambda r=refs: self.join_saved_server(r["srv"]))
        del_btn.configure(command=lambda r=refs: self.remove_saved_server(r["srv"]))
        self.app._saved_row_widgets[key] = refs
        return refs

    def _refresh_saved_servers_view(self):
        self.app._dirty_saved = False
        valid_keys = {self._saved_server_key(s) for s in self.app.storage.saved_servers}
        removed_keys = [k for k in list(self.app._saved_row_widgets.keys()) if k not in valid_keys]
        for k in removed_keys:
            refs = self.app._saved_row_widgets.pop(k, None)
            if refs is not None:
                try:
                    refs["card"].destroy()
                except Exception:
                    pass
        if removed_keys:
            self.app._saved_visible_order = [
                k for k in self.app._saved_visible_order if k in valid_keys
            ]

        if not self.app.storage.saved_servers:
            for k in self.app._saved_visible_order:
                refs = self.app._saved_row_widgets.get(k)
                if refs is not None:
                    refs["card"].grid_remove()
                    refs["grid_row"] = None
            self.app._saved_visible_order = []
            if self.app._saved_empty_lbl is None:
                self.app._saved_empty_lbl = ctk.CTkLabel(
                    self.app.saved_scroll,
                    text="No saved servers yet — click 'Save Server' to bookmark a server.",
                    font=(self.app.font, 13),
                    text_color=theme.TEXT_DIM,
                )
            self.app._saved_empty_lbl.grid(row=0, column=0, pady=36)
        else:
            if self.app._saved_empty_lbl is not None:
                self.app._saved_empty_lbl.grid_remove()

            new_order = [self._saved_server_key(s) for s in self.app.storage.saved_servers]
            for srv in self.app.storage.saved_servers:
                k = self._saved_server_key(srv)
                if k not in self.app._saved_row_widgets:
                    self._build_saved_server_row(srv)

            if new_order != self.app._saved_visible_order:
                for idx, k in enumerate(new_order):
                    refs = self.app._saved_row_widgets[k]
                    if refs["grid_row"] != idx:
                        refs["card"].grid(row=idx, column=0, sticky="ew", padx=6, pady=4)
                        refs["grid_row"] = idx
                self.app._saved_visible_order = new_order

            busy_state = "disabled" if self.app.busy else "normal"
            for srv in self.app.storage.saved_servers:
                refs = self.app._saved_row_widgets[self._saved_server_key(srv)]
                refs["srv"] = srv
                theme.set_cfg(refs["name_lbl"], text=srv.name)
                theme.set_cfg(refs["sub_lbl"], text=f"Place {srv.place_id} · Job {srv.job_id[:12]}…")
                theme.set_cfg(refs["join_btn"], state=busy_state)

        self.app._update_summary()

    def save_current_server(self, preferred_acc: Account | None = None):
        candidates = (
            [preferred_acc]
            if preferred_acc is not None
            else (self.app._selected_accounts() or list(self.app.storage.accounts))
        )
        acc_with_job = next((a for a in candidates if self.app.job_ids.get(a.id)), None)
        place_id = (
            self.app.place_ids.get(acc_with_job.id, "") if acc_with_job else ""
        ) or (launcher.parse_place_id(self.app.place_var.get()) or "")
        job_id = self.app.job_ids.get(acc_with_job.id, "") if acc_with_job else ""
        default_name = f"Server {job_id[:8]}" if job_id else ""

        dlg = SaveServerDialog(
            self.app.root, self.app.font, place_id=place_id, job_id=job_id, default_name=default_name
        )
        if not dlg.result:
            return
        name, pid_val, jid_val = dlg.result
        existing = next(
            (s for s in self.app.storage.saved_servers if s.place_id == pid_val and s.job_id == jid_val),
            None,
        )
        if existing:
            existing.name = name
            saved = existing
        else:
            saved = SavedServer(name=name, place_id=pid_val, job_id=jid_val)
            self.app.storage.saved_servers.insert(0, saved)
        self.app.storage.save()
        if self.app._active_nav == "saved":
            self._refresh_saved_servers_view()
        else:
            self.app._dirty_saved = True
            self.app._update_summary()
        self.app.log(f"Saved server '{saved.name}' (Place {saved.place_id}, {saved.job_id[:8]}…).")
        self.app.show_toast(f"Saved server '{saved.name}'", kind="ok")

    def remove_saved_server(self, saved: SavedServer):
        if not messagebox.askyesno(
            "Remove Saved Server", f"Remove saved server '{saved.name}'?", parent=self.app.root
        ):
            return
        if saved in self.app.storage.saved_servers:
            self.app.storage.saved_servers.remove(saved)
        self.app.storage.save()
        self._refresh_saved_servers_view()
        self.app.log(f"Removed saved server '{saved.name}'.")

    def join_saved_server(self, saved: SavedServer):
        if not self.app.storage.accounts:
            messagebox.showinfo("Join Saved", "Add some accounts first.", parent=self.app.root)
            return
        self.app.place_var.set(saved.place_id)
        self.app._switch_nav("accounts")
        self.app._start_launch(self.app._target_accounts(), action="join_saved", saved_server=saved)
