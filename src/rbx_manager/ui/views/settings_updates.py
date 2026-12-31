"""SettingsUpdatesSection extracted from App shell."""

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


class SettingsUpdatesSection:
    def __init__(self, app: Any) -> None:
        self.app = app

    def _build_app_update_card(self, parent: tk.Misc) -> ctk.CTkFrame:
        card = ctk.CTkFrame(
            parent,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        self.app._update_card = card

        # Header row
        hdr = ctk.CTkFrame(card, fg_color="transparent")
        hdr.pack(fill="x", padx=16, pady=(14, 10))
        hdr_left = ctk.CTkFrame(hdr, fg_color="transparent")
        hdr_left.pack(side="left", fill="x", expand=True)

        title_row = ctk.CTkFrame(hdr_left, fg_color="transparent")
        title_row.pack(anchor="w")
        ctk.CTkLabel(
            title_row,
            text="⟳  App Update",
            font=(self.app.font, 13, "bold"),
            text_color=theme.TEXT,
        ).pack(side="left", padx=(0, 10))

        self.app._update_status_pill = ctk.CTkFrame(
            title_row, fg_color=theme.CHIP_IDL_BG, corner_radius=999
        )
        self.app._update_status_pill.pack(side="left")
        self.app._update_status_pill_lbl = ctk.CTkLabel(
            self.app._update_status_pill,
            text=f"v{APP_VERSION}",
            font=(self.app.font, 11, "bold"),
            text_color=theme.CHIP_IDL_FG,
            padx=9,
            pady=1,
        )
        self.app._update_status_pill_lbl.pack()

        version_subtitle = (
            f"Version {APP_VERSION}"
            if getattr(sys, "frozen", False)
            else f"Version {APP_VERSION} (Dev)"
        )
        ctk.CTkLabel(
            hdr_left,
            text=version_subtitle,
            font=(self.app.font, 12),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(2, 0))

        self.app._update_check_btn = ctk.CTkButton(
            hdr,
            text="Check for updates",
            height=34,
            width=142,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.app.font, 12, "bold"),
            command=lambda: self.check_for_updates(manual=True),
        )
        self.app._update_check_btn.pack(side="right")

        ctk.CTkFrame(card, height=1, fg_color=theme.BORDER).pack(fill="x", padx=16)

        # Auto-check toggle row
        row_auto = ctk.CTkFrame(card, fg_color="transparent")
        row_auto.pack(fill="x", padx=16, pady=12)
        auto_left = ctk.CTkFrame(row_auto, fg_color="transparent")
        auto_left.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            auto_left,
            text="Auto-check for updates on startup",
            font=(self.app.font, 13),
            text_color=theme.TEXT,
        ).pack(anchor="w")
        ctk.CTkLabel(
            auto_left,
            text="Lightweight updates install in seconds—no reinstall required.",
            font=(self.app.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w")

        self.app._auto_update_var = tk.BooleanVar(value=bool(self.app.storage.auto_check_updates))
        ctk.CTkSwitch(
            row_auto,
            text="",
            width=44,
            variable=self.app._auto_update_var,
            command=self._on_auto_update_toggled,
            progress_color=theme.BLUE,
            button_color="#FFFFFF",
            button_hover_color="#F3F4F6",
            fg_color=theme.BORDER,
        ).pack(side="right")

        # Dynamic update details / install panel (shown only when an update or progress is active)
        self.app._update_detail_panel = ctk.CTkFrame(
            card,
            fg_color=theme.CARD_2,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=10,
        )
        self.app._update_detail_title = ctk.CTkLabel(
            self.app._update_detail_panel,
            text="",
            font=(self.app.font, 12, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        )
        self.app._update_detail_title.pack(fill="x", padx=12, pady=(10, 4))

        self.app._update_changelog_lbl = ctk.CTkLabel(
            self.app._update_detail_panel,
            text="",
            font=(self.app.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
            justify="left",
            wraplength=700,
        )
        self.app._update_changelog_lbl.pack(fill="x", padx=12, pady=(0, 8))

        action_row = ctk.CTkFrame(self.app._update_detail_panel, fg_color="transparent")
        action_row.pack(fill="x", padx=12, pady=(0, 10))

        prog_wrap = ctk.CTkFrame(action_row, fg_color="transparent")
        prog_wrap.pack(side="left", fill="x", expand=True, padx=(0, 12))
        self.app._update_progress_bar = ctk.CTkProgressBar(
            prog_wrap,
            height=8,
            corner_radius=999,
            fg_color=theme.CARD,
            progress_color=theme.BLUE,
        )
        self.app._update_progress_bar.set(0)
        self.app._update_progress_lbl = ctk.CTkLabel(
            prog_wrap,
            text="",
            font=(self.app.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
        )

        self.app._update_install_btn = ctk.CTkButton(
            action_row,
            text="Update & Restart",
            height=32,
            width=150,
            corner_radius=8,
            fg_color=theme.GREEN,
            hover_color=theme.GREEN_HOVER,
            text_color="#FFFFFF",
            font=(self.app.font, 12, "bold"),
            command=self._on_install_update_clicked,
        )
        self.app._update_install_btn.pack(side="right")

        return card

    def _open_app_update_settings(self) -> None:
        """Jump straight to Settings and scroll the App Update card into view."""
        self.app._switch_nav("settings")

        def _scroll_to_card() -> None:
            scroll = getattr(self.app, "_settings_scroll", None)
            card = getattr(self.app, "_update_card", None)
            if scroll is None or card is None:
                return
            try:
                self.app.root.update_idletasks()
                canvas = getattr(scroll, "_parent_canvas", None)
                if canvas is None:
                    return
                bbox = canvas.bbox("all")
                if not bbox:
                    return
                total_h = max(1, bbox[3] - bbox[1])
                target_y = max(0, card.winfo_y() - 12)
                canvas.yview_moveto(min(1.0, target_y / total_h))
            except Exception:
                pass

        self.app.root.after(25, _scroll_to_card)

    def _set_settings_update_dot(self, visible: bool) -> None:
        if hasattr(self.app, "_brand_version_btn"):
            if visible:
                theme.set_cfg(
                    self.app._brand_version_btn,
                    fg_color=theme.CHIP_BLUE_BG,
                    hover_color=theme.BLUE,
                    border_color=theme.BLUE,
                    text_color=theme.BLUE_FG,
                    text=f"↑ v{APP_VERSION}",
                )
            else:
                theme.set_cfg(
                    self.app._brand_version_btn,
                    fg_color=theme.CHIP_IDL_BG,
                    hover_color=theme.HOVER,
                    border_color=theme.BORDER,
                    text_color=theme.CHIP_IDL_FG,
                    text=f"v{APP_VERSION}",
                )
        if not hasattr(self.app, "_nav_update_dot"):
            return
        if visible:
            theme.set_cfg(
                self.app._nav_update_dot,
                fg_color=theme.CARD_2 if self.app._active_nav == "settings" else theme.SIDE,
            )
            if not self.app._nav_update_dot.winfo_manager():
                self.app._nav_update_dot.place(relx=0.92, rely=0.5, anchor="e")
        else:
            if self.app._nav_update_dot.winfo_manager():
                self.app._nav_update_dot.place_forget()

    def _on_auto_update_toggled(self) -> None:
        self.app.storage.auto_check_updates = bool(self.app._auto_update_var.get())
        try:
            self.app.storage.save()
        except Exception as exc:
            self.app._append_log(f"[Updater] Could not save auto-check setting: {exc}")

    def _check_rollback_notice_on_startup(self) -> None:
        try:
            notice = app_updater.pop_last_rollback_notice()
        except Exception:
            notice = ""
        if notice:
            self.app._append_log(f"[Updater] WARNING: {notice}")
            self.app.show_toast(notice, kind="warn", duration_ms=6500)

    def _maybe_auto_check_updates(self) -> None:
        if self.app.storage.auto_check_updates:
            self.check_for_updates(manual=False)

    def check_for_updates(self, *, manual: bool = False) -> None:
        if self.app._update_checking or self.app._update_installing:
            return
        self.app._update_checking = True
        if hasattr(self.app, "_update_check_btn"):
            theme.set_cfg(self.app._update_check_btn, state="disabled", text="Checking…")
            theme.set_cfg(self.app._update_status_pill, fg_color=theme.CHIP_IDL_BG)
            theme.set_cfg(self.app._update_status_pill_lbl, text="Checking…", text_color=theme.CHIP_IDL_FG)

        def _worker() -> None:
            res = app_updater.check_for_updates()
            self.app.post("update_checked", res, manual)

        threading.Thread(target=_worker, name="UpdateCheck", daemon=True).start()

    def _render_update_result(self, res: app_updater.UpdateCheckResult, manual: bool) -> None:
        self.app._update_checking = False
        self.app._update_result = res
        has_card = hasattr(self.app, "_update_status_pill")
        if hasattr(self.app, "_update_check_btn"):
            theme.set_cfg(self.app._update_check_btn, state="normal", text="Check for updates")

        if res.status == "up_to_date":
            self._set_settings_update_dot(False)
            if has_card:
                theme.set_cfg(self.app._update_status_pill, fg_color=theme.CHIP_RUN_BG)
                theme.set_cfg(
                    self.app._update_status_pill_lbl, text="● Up to date", text_color=theme.CHIP_RUN_FG
                )
                if self.app._update_detail_panel.winfo_manager():
                    self.app._update_detail_panel.pack_forget()
            if manual:
                self.app.show_toast(res.message or f"You're up to date (v{res.current_app_version})", kind="ok")
            return

        if res.status == "error":
            self._set_settings_update_dot(False)
            if has_card:
                theme.set_cfg(self.app._update_status_pill, fg_color=theme.CHIP_LCH_BG)
                theme.set_cfg(
                    self.app._update_status_pill_lbl, text="Check failed", text_color=theme.CHIP_LCH_FG
                )
                if self.app._update_detail_panel.winfo_manager():
                    self.app._update_detail_panel.pack_forget()
            if manual:
                self.app.show_toast(f"Update check failed: {res.message}", kind="warn", duration_ms=5000)
                self.app._append_log(f"[Updater] Warning: {res.message}")
            return

        manifest = res.manifest
        if manifest is None:
            return

        self._set_settings_update_dot(True)
        is_frozen = bool(getattr(sys, "frozen", False))

        if has_card:
            if res.status == "patch_available":
                kb = max(1, round(manifest.patch_size / 1024)) if manifest.patch_size else 0
                size_txt = f" ({kb} KB)" if kb else ""
                theme.set_cfg(self.app._update_status_pill, fg_color=theme.CHIP_BLUE_BG)
                theme.set_cfg(
                    self.app._update_status_pill_lbl,
                    text=f"v{manifest.app_version} available",
                    text_color=theme.BLUE_FG,
                )
                self.app._update_detail_title.configure(
                    text=f"Version {manifest.app_version} is ready to install{size_txt}"
                )
                btn_txt = "Update & Restart" if is_frozen else "View Release"
            else:
                size_txt = f" ({manifest.exe_size / (1024 * 1024):.1f} MB)" if manifest.exe_size else ""
                theme.set_cfg(self.app._update_status_pill, fg_color=theme.CHIP_LCH_BG)
                theme.set_cfg(
                    self.app._update_status_pill_lbl,
                    text="Full update required",
                    text_color=theme.CHIP_LCH_FG,
                )
                self.app._update_detail_title.configure(
                    text=f"Version {manifest.app_version} requires a full app update{size_txt}"
                )
                can_swap = is_frozen and bool(manifest.exe_url and manifest.exe_sha256)
                btn_txt = "Update & Restart" if can_swap else "View Release"

            notes = manifest.changelog or "Bug fixes and improvements."
            if not is_frozen:
                notes = f"{notes}\n\n(Dev build — pull the latest changes or open the release page to update.)"
            self.app._update_changelog_lbl.configure(text=notes)
            theme.set_cfg(self.app._update_install_btn, text=btn_txt, state="normal")
            if not self.app._update_detail_panel.winfo_manager():
                self.app._update_detail_panel.pack(fill="x", padx=16, pady=(0, 14))

        if not manual:
            self.app.show_toast(
                f"Update available: v{manifest.app_version} — open Settings to update",
                kind="info",
                duration_ms=5500,
            )
            if hasattr(self.app, "notify_windows"):
                self.app.notify_windows(
                    "alerts_and_updates",
                    "App Update Available",
                    f"Version {manifest.app_version} is ready to install in Settings.",
                    kind="info",
                )
        else:
            self.app.show_toast(f"Update available: v{manifest.app_version}", kind="ok")

    def _on_install_update_clicked(self) -> None:
        if self.app._update_installing or self.app._update_result is None or self.app._update_result.manifest is None:
            return
        res = self.app._update_result
        manifest = res.manifest
        is_frozen = bool(getattr(sys, "frozen", False))

        if not is_frozen or (res.status == "exe_required" and not (manifest.exe_url and manifest.exe_sha256)):
            webbrowser.open(manifest.release_url or RELEASES_PAGE_URL)
            self.app._append_log(f"[Updater] Opened release page for v{manifest.app_version}.")
            return

        self.app._update_installing = True
        theme.set_cfg(self.app._update_install_btn, state="disabled", text="Updating…")
        theme.set_cfg(self.app._update_check_btn, state="disabled")
        self.app._update_progress_bar.set(0)
        self.app._update_progress_bar.pack(fill="x", pady=(0, 4))
        self.app._update_progress_lbl.configure(text="Starting download…")
        self.app._update_progress_lbl.pack(anchor="w")

        def _on_prog(done: int, total: int) -> None:
            self.app.post("update_progress", done, total)

        def _worker() -> None:
            try:
                udir = app_updater.get_updates_dir()
                staging = udir / "staging"
                if res.status == "patch_available":
                    zip_dest = staging / f"app_patch_{manifest.app_version}.zip"
                    app_updater.download_and_verify(
                        manifest.patch_url,
                        zip_dest,
                        manifest.patch_sha256,
                        on_progress=_on_prog,
                    )
                    app_updater.apply_python_patch(zip_dest, manifest.app_version, updates_dir=udir)
                    zip_dest.unlink(missing_ok=True)
                    self.app.post("update_ready", "patch", manifest.app_version, None)
                else:
                    exe_dest = staging / f"RobloxMultiManager_{manifest.app_version}.exe"
                    app_updater.download_and_verify(
                        manifest.exe_url,
                        exe_dest,
                        manifest.exe_sha256,
                        on_progress=_on_prog,
                        timeout=120.0,
                    )
                    swap_script = app_updater.stage_exe_update(
                        exe_dest,
                        Path(sys.executable),
                        manifest.exe_sha256,
                        updates_dir=udir,
                    )
                    self.app.post("update_ready", "exe", manifest.app_version, str(swap_script))
            except Exception as exc:
                self.app.post("update_error", str(exc))

        threading.Thread(target=_worker, name="UpdateInstall", daemon=True).start()

    def _finish_update_and_restart(self, kind: str, version: str, swap_script: str | None) -> None:
        self.app._update_installing = False
        self.app._append_log(f"[Updater] Installed v{version} ({kind}); restarting…")
        self.app.show_toast(f"Updated to v{version} — restarting…", kind="ok")

        def _relaunch() -> None:
            try:
                if kind == "exe" and swap_script:
                    app_updater.launch_exe_swapper(Path(swap_script))
                else:
                    app_updater.relaunch_current_app(
                        main_script=Path(__file__).resolve().parent / "main.py"
                    )
            except Exception as exc:
                self.app._append_log(f"[Updater] Failed to relaunch: {exc}")
                return
            if self.app._close_handler is not None:
                self.app._close_handler()
            else:
                if hasattr(self.app, "shutdown_notifier"):
                    self.app.shutdown_notifier()
                self.app.farm.shutdown()
                self.app.root.destroy()

        self.app.root.after(400, _relaunch)
