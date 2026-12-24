"""ActivityView extracted from App shell."""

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


class ActivityView:
    def __init__(self, app: Any) -> None:
        self.app = app

    def _build_activity_view(self):
        view = ctk.CTkFrame(self.app.views_container, fg_color="transparent")
        view.grid_columnconfigure(0, weight=1)
        view.grid_rowconfigure(1, weight=1)
        self.app._views["activity"] = view

        hdr = ctk.CTkFrame(view, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=20, pady=(0, 12))
        ctk.CTkLabel(
            hdr, text="Activity log", font=(self.app.font, 16, "bold"), text_color=theme.TEXT
        ).pack(side="left")
        ctk.CTkButton(
            hdr,
            text="Clear log",
            height=32,
            width=88,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            text_color=theme.TEXT,
            font=(self.app.font, 12, "bold"),
            command=self._clear_log,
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

        self.app.full_log_box = tk.Text(
            card,
            state="disabled",
            font=("Consolas", 10),
            bg=theme.resolve(theme.CARD),
            fg=theme.resolve(theme.TEXT_DIM),
            insertbackground=theme.resolve(theme.TEXT),
            relief="flat",
            borderwidth=0,
            padx=14,
            pady=12,
            wrap="word",
        )
        self._style_log_tags()
        scroll = ctk.CTkScrollbar(card, command=self.app.full_log_box.yview)
        self.app.full_log_box.configure(yscrollcommand=scroll.set)
        self.app.full_log_box.grid(row=0, column=0, sticky="nsew", padx=(4, 0), pady=4)
        scroll.grid(row=0, column=1, sticky="ns", padx=(0, 4), pady=4)
        self.app._add_frost_corners(card, size=20)

    def _style_log_tags(self):
        self.app.full_log_box.tag_configure("time", foreground=theme.resolve(theme.TIME_TEXT))
        self.app.full_log_box.tag_configure("ok", foreground=theme.GREEN)
        self.app.full_log_box.tag_configure("warn", foreground=theme.AMBER)
        self.app.full_log_box.tag_configure("err", foreground=theme.RED)
        self.app.full_log_box.tag_configure("info", foreground=theme.resolve(theme.TEXT_DIM))

    def _append_log(self, msg: str, acc_id: str | None = None):
        low = msg.lower()
        if any(k in low for k in ("error", "failed", "invalid", "no new roblox", "rate limited", "expired")):
            tag = "err"
        elif any(k in low for k in ("warning", "waiting", "closed/unreachable", "cancelled")):
            tag = "warn"
        elif any(k in low for k in ("running (pid", "is valid:", "holding roblox_singletonmutex")):
            tag = "ok"
        else:
            tag = "info"

        ts = time.strftime("%H:%M:%S")
        self.app._logs.append((ts, msg, tag, acc_id))
        if len(self.app._logs) > 2000:
            del self.app._logs[:500]

        self.app._pending_logs.append((ts, msg, tag))
        if not self.app._in_drain:
            self._flush_logs()

    def _flush_logs(self):
        if not self.app._pending_logs:
            return
        batch = self.app._pending_logs
        self.app._pending_logs = []
        at_bottom = self.app.full_log_box.yview()[1] >= 0.999
        self.app.full_log_box.configure(state="normal")
        for ts, msg, tag in batch:
            self.app.full_log_box.insert("end", f"[{ts}] ", "time")
            self.app.full_log_box.insert("end", f"{msg}\n", tag)
        if int(self.app.full_log_box.index("end-1c").split(".")[0]) > 2000:
            self.app.full_log_box.delete("1.0", "500.0")
        if at_bottom:
            self.app.full_log_box.see("end")
        self.app.full_log_box.configure(state="disabled")

    def _clear_log(self):
        self.app._logs.clear()
        self.app._pending_logs.clear()
        self.app.full_log_box.configure(state="normal")
        self.app.full_log_box.delete("1.0", "end")
        self.app.full_log_box.configure(state="disabled")
