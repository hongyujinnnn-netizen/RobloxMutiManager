"""Modern CustomTkinter UI for managing and launching multiple Roblox accounts.

Worker threads never touch widgets; they push messages onto self.q, and the
Tk main loop drains it every 100 ms via root.after.
"""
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
import webbrowser

import customtkinter as ctk

import launcher
import roblox_api
import theme
import theme_xmas
from core.hotkey_registry import HOTKEY_ACTION_MAP, HOTKEY_ACTIONS, HotkeyConfig
from core.keybinds import (
    KeyConflict,
    MODIFIER_KEYS,
    display_binding,
    format_binding,
    normalize_binding,
    tk_event_modifiers,
    tk_keysym_to_name,
)
from core.respawn import RespawnService
from core import updater as app_updater
from core.window_manager import get_client_rect_screen, get_foreground_roblox_pid
from farm_controller import FarmController
from farm_view import FarmView
from storage import Account, SavedGame, SavedServer, Storage
from version import APP_VERSION, RELEASES_PAGE_URL, get_runtime_version

_PROFILE_ENABLED = os.environ.get("RMM_PROFILE", "").strip() == "1"
_PROFILE_THRESHOLD_MS = 16.0
_MAX_MSGS_PER_TICK = 200


def _profile_log(label: str, start_ts: float) -> None:
    if not _PROFILE_ENABLED:
        return
    elapsed_ms = (time.perf_counter() - start_ts) * 1000.0
    if elapsed_ms > _PROFILE_THRESHOLD_MS:
        print(f"[RMM_PROFILE] {label}: {elapsed_ms:.1f} ms", flush=True)

LAUNCH_DELAY = 10  # seconds between client starts
IDLE, LAUNCHING, RUNNING, ERROR, EXPIRED = "Idle", "Launching", "Running", "Error", "Cookie expired"

MODE_AUTO = "Auto (Default)"
MODE_RANDOM = "Random Server"
MODE_LOWEST = "Lowest Players"
MODE_SAME = "Same Server"

_SEG_TO_MODE = {
    "Auto": MODE_AUTO,
    "Random": MODE_RANDOM,
    "Lowest": MODE_LOWEST,
    "Same": MODE_SAME,
}
_MODE_TO_SEG = {v: k for k, v in _SEG_TO_MODE.items()}


def _format_count(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k" if n < 100_000 else f"{n // 1_000}k"
    return str(n)


def _format_duration(seconds: float) -> str:
    mins = max(0, int(seconds // 60))
    if mins < 1:
        return "<1m"
    if mins < 60:
        return f"{mins}m"
    hrs, rem = divmod(mins, 60)
    return f"{hrs}h {rem:02d}m"


def _format_countdown(seconds: float) -> str:
    """Game-style countdown: '3m 35s', '45s', '1h 02m'."""
    s = max(0, int(seconds))
    if s >= 3600:
        h, rem = divmod(s, 3600)
        return f"{h}h {rem // 60:02d}m"
    m, sec = divmod(s, 60)
    if m == 0:
        return f"{sec}s"
    if sec == 0:
        return f"{m}m"
    return f"{m}m {sec}s"


def _select_all(widget: tk.Widget) -> None:
    widget.focus_set()
    widget.select_range(0, "end")
    widget.icursor("end")


def _show_text_context_menu(event: tk.Event) -> str | None:
    """Show a Cut / Copy / Paste / Select All context menu for editable text inputs."""
    widget = event.widget
    try:
        if str(widget.cget("state")) in ("disabled", "readonly"):
            return None
    except Exception:
        return None

    widget.focus_set()
    try:
        has_sel = bool(widget.selection_present())
        has_text = bool(widget.get())
    except Exception:
        return None
    try:
        has_clip = bool(widget.clipboard_get())
    except tk.TclError:
        has_clip = False

    prev_menu = getattr(widget, "_text_ctx_menu", None)
    if prev_menu is not None:
        prev_menu.destroy()

    menu = tk.Menu(
        widget,
        tearoff=0,
        bg=theme.resolve(theme.CARD_2),
        fg=theme.resolve(theme.TEXT),
        activebackground=theme.BLUE,
        activeforeground="#FFFFFF",
        disabledforeground=theme.resolve(theme.TEXT_DIM),
        borderwidth=0,
    )
    widget._text_ctx_menu = menu

    menu.add_command(
        label="Cut",
        state="normal" if has_sel else "disabled",
        command=lambda: widget.event_generate("<<Cut>>"),
    )
    menu.add_command(
        label="Copy",
        state="normal" if has_sel else "disabled",
        command=lambda: widget.event_generate("<<Copy>>"),
    )
    menu.add_command(
        label="Paste",
        state="normal" if has_clip else "disabled",
        command=lambda: widget.event_generate("<<Paste>>"),
    )
    menu.add_separator()
    menu.add_command(
        label="Select All",
        state="normal" if has_text else "disabled",
        command=lambda: _select_all(widget),
    )
    try:
        menu.tk_popup(event.x_root, event.y_root)
    finally:
        menu.grab_release()
    return "break"


def _bind_text_context_menus(root: tk.Misc) -> None:
    for cls in ("Entry", "TEntry"):
        root.bind_class(cls, "<Button-3>", _show_text_context_menu, add="+")


class _Tooltip:
    """Lightweight delayed hover tooltip for icon buttons."""

    def __init__(self, widget: tk.Misc, text: str, font_family: str):
        self._widget = widget
        self._text = text
        self._font = font_family
        self._tip: tk.Toplevel | None = None
        self._after_id: str | None = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def set_text(self, text: str) -> None:
        self._text = text

    def _schedule(self, _e=None):
        self._cancel()
        self._after_id = self._widget.after(350, self._show)

    def _cancel(self):
        if self._after_id is not None:
            try:
                self._widget.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

    def _show(self):
        self._after_id = None
        if self._tip is not None or not self._widget.winfo_exists():
            return
        tip = tk.Toplevel(self._widget)
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        bg = theme.resolve(theme.CARD_2)
        fg = theme.resolve(theme.TEXT)
        border = theme.resolve(theme.BORDER)
        frame = tk.Frame(tip, bg=border, padx=1, pady=1)
        frame.pack()
        tk.Label(
            frame,
            text=self._text,
            bg=bg,
            fg=fg,
            font=(self._font, 9),
            padx=8,
            pady=4,
        ).pack()
        tip.update_idletasks()
        x = self._widget.winfo_rootx() + (self._widget.winfo_width() - tip.winfo_reqwidth()) // 2
        y = self._widget.winfo_rooty() - tip.winfo_reqheight() - 6
        if y < 4:
            y = self._widget.winfo_rooty() + self._widget.winfo_height() + 6
        tip.geometry(f"+{max(4, x)}+{y}")
        self._tip = tip

    def _hide(self, _e=None):
        self._cancel()
        if self._tip is not None:
            try:
                self._tip.destroy()
            except Exception:
                pass
            self._tip = None


class FloatingMenu(ctk.CTkToplevel):
    """Modern borderless rounded dropdown menu replacing the native Win32 tk.Menu."""

    _TRANSPARENT_KEY = "#010203"

    def __init__(
        self,
        parent: tk.Misc,
        font_family: str,
        items: list[dict],
        anchor: tk.Widget,
        align: str = "right",
        min_width: int = 196,
    ):
        super().__init__(parent)
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        try:
            self.configure(fg_color=self._TRANSPARENT_KEY)
            self.attributes("-transparentcolor", self._TRANSPARENT_KEY)
        except tk.TclError:
            self.configure(fg_color=theme.CARD)

        self._closed = False

        card = ctk.CTkFrame(
            self,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        card.pack(fill="both", expand=True)

        body = ctk.CTkFrame(card, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=6, pady=6)

        has_any_icon = any(bool(it.get("icon")) for it in items if it.get("kind", "item") == "item")

        for item in items:
            kind = item.get("kind", "item")
            if kind == "sep":
                ctk.CTkFrame(body, height=1, fg_color=theme.BORDER).pack(fill="x", padx=6, pady=5)
                continue
            if kind == "header":
                ctk.CTkLabel(
                    body,
                    text=item["label"],
                    font=(font_family, 11, "bold"),
                    text_color=theme.TEXT_DIM,
                    anchor="w",
                ).pack(fill="x", padx=10, pady=(4, 2))
                continue

            danger = bool(item.get("danger", False))
            disabled = bool(item.get("disabled", False))
            cmd = item.get("command")
            icon_spec = item.get("icon", "")

            if disabled:
                txt_color = theme.TEXT_DIM
                hov_color = theme.CARD
                ico_color = theme.TEXT_DIM
            elif danger:
                txt_color = theme.CHIP_ERR_FG
                hov_color = theme.CHIP_ERR_BG
                ico_color = theme.CHIP_ERR_FG
            else:
                txt_color = theme.TEXT
                hov_color = theme.CARD_2
                ico_color = item.get("icon_color", theme.TEXT_DIM)

            icon_img: ctk.CTkImage | None = None
            if isinstance(icon_spec, ctk.CTkImage):
                icon_img = icon_spec
            elif icon_spec:
                icon_img = theme.make_icon(icon_spec, ico_color, size=15)
            elif has_any_icon:
                icon_img = theme.make_icon("blank", "#000000", size=15)

            text = f"  {item['label']}"

            def _invoke(fn=cmd):
                self.close()
                if fn:
                    fn()

            btn = ctk.CTkButton(
                body,
                text=text,
                image=icon_img,
                compound="left",
                width=min_width,
                height=32,
                corner_radius=8,
                anchor="w",
                fg_color="transparent",
                hover_color=hov_color,
                text_color=txt_color,
                state="disabled" if disabled else "normal",
                font=(font_family, 12, "bold" if danger else "normal"),
                command=_invoke,
            )
            btn.pack(fill="x", pady=1)

        self.update_idletasks()
        mw, mh = self.winfo_reqwidth(), self.winfo_reqheight()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()

        ax = anchor.winfo_rootx()
        ay = anchor.winfo_rooty()
        aw = anchor.winfo_width()
        ah = anchor.winfo_height()

        x = (ax + aw - mw) if align == "right" else ax
        y = ay + ah + 6
        if y + mh > sh - 12:
            y = ay - mh - 6
        x = max(8, min(x, sw - mw - 8))
        y = max(8, y)

        self.geometry(f"{mw}x{mh}+{x}+{y}")
        self.bind("<Escape>", lambda _e: self.close())
        self.bind("<FocusOut>", self._on_focus_out)
        self.after(10, self._focus_self)

    def _focus_self(self):
        if not self._closed and self.winfo_exists():
            self.focus_force()

    def _on_focus_out(self, _e=None):
        self.after(20, self._check_focus)

    def _check_focus(self):
        if self._closed or not self.winfo_exists():
            return
        try:
            focused = self.focus_get()
            if focused is None or focused.winfo_toplevel() != self:
                self.close()
        except Exception:
            self.close()

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.destroy()
        except Exception:
            pass


class AccountDialog(ctk.CTkToplevel):
    def __init__(self, parent: tk.Misc, title: str, font_family: str, account: Account | None = None):
        super().__init__(parent, fg_color=theme.CARD)
        self.title(title)
        self.resizable(False, False)
        self.transient(parent)
        self.result: tuple[str, str] | None = None
        self._editing = account is not None

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=20)

        ctk.CTkLabel(
            body, text=title, font=(font_family, 16, "bold"), text_color=theme.TEXT
        ).pack(anchor="w", pady=(0, 14))

        ctk.CTkLabel(
            body, text="Account label", font=(font_family, 12, "bold"), text_color=theme.TEXT_DIM
        ).pack(anchor="w", pady=(0, 4))
        self.label_var = tk.StringVar(value=account.label if account else "")
        label_entry = ctk.CTkEntry(
            body,
            textvariable=self.label_var,
            width=400,
            height=36,
            corner_radius=8,
            fg_color=theme.CARD_2,
            border_color=theme.BORDER,
            font=(font_family, 13),
        )
        label_entry.pack(fill="x", pady=(0, 12))

        ctk.CTkLabel(
            body, text=".ROBLOSECURITY cookie", font=(font_family, 12, "bold"), text_color=theme.TEXT_DIM
        ).pack(anchor="w", pady=(0, 4))
        self.cookie_var = tk.StringVar()
        cookie_entry = ctk.CTkEntry(
            body,
            textvariable=self.cookie_var,
            width=400,
            height=36,
            corner_radius=8,
            show="*",
            fg_color=theme.CARD_2,
            border_color=theme.BORDER,
            font=(font_family, 13),
        )
        cookie_entry.pack(fill="x")

        if self._editing:
            ctk.CTkLabel(
                body,
                text="Leave empty to keep the existing cookie.",
                font=(font_family, 12),
                text_color=theme.TEXT_DIM,
            ).pack(anchor="w", pady=(6, 0))

        btns = ctk.CTkFrame(body, fg_color="transparent")
        btns.pack(fill="x", pady=(20, 0))
        ctk.CTkButton(
            btns,
            text="Save",
            width=96,
            height=34,
            corner_radius=8,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            font=(font_family, 13, "bold"),
            command=self._ok,
        ).pack(side="right")
        ctk.CTkButton(
            btns,
            text="Cancel",
            width=88,
            height=34,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            text_color=theme.TEXT,
            font=(font_family, 13),
            command=self.destroy,
        ).pack(side="right", padx=(0, 8))

        self.bind("<Return>", lambda _e: self._ok())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.after(20, lambda: theme.dark_title_bar(self, dark=(theme.CURRENT_MODE == "dark")))
        self.update_idletasks()
        # Center over parent
        px = parent.winfo_rootx() + (parent.winfo_width() - self.winfo_reqwidth()) // 2
        py = parent.winfo_rooty() + (parent.winfo_height() - self.winfo_reqheight()) // 2
        self.geometry(f"+{max(0, px)}+{max(0, py)}")
        (cookie_entry if self._editing else label_entry).focus_set()
        self.wait_visibility()
        self.grab_set()
        self.wait_window()

    def _ok(self):
        label, cookie = self.label_var.get().strip(), self.cookie_var.get().strip()
        if not label:
            messagebox.showwarning("Missing label", "Please enter a label.", parent=self)
            return
        if not cookie and not self._editing:
            messagebox.showwarning("Missing cookie", "Please paste the .ROBLOSECURITY cookie.", parent=self)
            return
        self.result = (label, cookie)
        self.destroy()


class SaveServerDialog(ctk.CTkToplevel):
    def __init__(
        self,
        parent: tk.Misc,
        font_family: str,
        place_id: str = "",
        job_id: str = "",
        default_name: str = "",
    ):
        super().__init__(parent, fg_color=theme.CARD)
        self.title("Save Server")
        self.resizable(False, False)
        self.transient(parent)
        self.result: tuple[str, str, str] | None = None

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=20)

        ctk.CTkLabel(
            body, text="Save Server", font=(font_family, 16, "bold"), text_color=theme.TEXT
        ).pack(anchor="w", pady=(0, 14))

        ctk.CTkLabel(
            body, text="Server name", font=(font_family, 12, "bold"), text_color=theme.TEXT_DIM
        ).pack(anchor="w", pady=(0, 4))
        self.name_var = tk.StringVar(value=default_name)
        name_entry = ctk.CTkEntry(
            body,
            textvariable=self.name_var,
            width=400,
            height=36,
            corner_radius=8,
            fg_color=theme.CARD_2,
            border_color=theme.BORDER,
            font=(font_family, 13),
        )
        name_entry.pack(fill="x", pady=(0, 12))

        ctk.CTkLabel(
            body, text="Place ID or Game URL", font=(font_family, 12, "bold"), text_color=theme.TEXT_DIM
        ).pack(anchor="w", pady=(0, 4))
        self.place_var = tk.StringVar(value=place_id)
        ctk.CTkEntry(
            body,
            textvariable=self.place_var,
            width=400,
            height=36,
            corner_radius=8,
            fg_color=theme.CARD_2,
            border_color=theme.BORDER,
            font=(font_family, 13),
        ).pack(fill="x", pady=(0, 12))

        ctk.CTkLabel(
            body, text="Server Job ID", font=(font_family, 12, "bold"), text_color=theme.TEXT_DIM
        ).pack(anchor="w", pady=(0, 4))
        self.job_var = tk.StringVar(value=job_id)
        ctk.CTkEntry(
            body,
            textvariable=self.job_var,
            width=400,
            height=36,
            corner_radius=8,
            fg_color=theme.CARD_2,
            border_color=theme.BORDER,
            font=(font_family, 13),
        ).pack(fill="x")

        if not job_id:
            ctk.CTkLabel(
                body,
                text="Tip: Join using Random / Lowest / Same / Hop to auto-fill Job ID.",
                font=(font_family, 12),
                text_color=theme.TEXT_DIM,
            ).pack(anchor="w", pady=(6, 0))

        btns = ctk.CTkFrame(body, fg_color="transparent")
        btns.pack(fill="x", pady=(20, 0))
        ctk.CTkButton(
            btns,
            text="Save",
            width=96,
            height=34,
            corner_radius=8,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            font=(font_family, 13, "bold"),
            command=self._ok,
        ).pack(side="right")
        ctk.CTkButton(
            btns,
            text="Cancel",
            width=88,
            height=34,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            text_color=theme.TEXT,
            font=(font_family, 13),
            command=self.destroy,
        ).pack(side="right", padx=(0, 8))

        self.bind("<Return>", lambda _e: self._ok())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.after(20, lambda: theme.dark_title_bar(self, dark=(theme.CURRENT_MODE == "dark")))
        self.update_idletasks()
        px = parent.winfo_rootx() + (parent.winfo_width() - self.winfo_reqwidth()) // 2
        py = parent.winfo_rooty() + (parent.winfo_height() - self.winfo_reqheight()) // 2
        self.geometry(f"+{max(0, px)}+{max(0, py)}")
        name_entry.focus_set()
        self.wait_visibility()
        self.grab_set()
        self.wait_window()

    def _ok(self):
        name = self.name_var.get().strip()
        place_id = launcher.parse_place_id(self.place_var.get())
        job_id = self.job_var.get().strip()
        if not name:
            messagebox.showwarning("Missing name", "Please enter a name for this server.", parent=self)
            return
        if not place_id:
            messagebox.showwarning("Invalid Place ID", "Enter a numeric Place ID or game URL.", parent=self)
            return
        if not job_id:
            messagebox.showwarning("Missing Job ID", "Enter a Server Job ID.", parent=self)
            return
        self.result = (name, place_id, job_id)
        self.destroy()


class GameDialog(ctk.CTkToplevel):
    def __init__(self, parent: tk.Misc, font_family: str, game: SavedGame | None = None):
        super().__init__(parent, fg_color=theme.CARD)
        title = "Edit Game" if game else "Add Game"
        self.title(title)
        self.resizable(False, False)
        self.transient(parent)
        self.result: tuple[str, str] | None = None  # (name_or_empty, place_id)

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=20)

        ctk.CTkLabel(
            body, text=title, font=(font_family, 16, "bold"), text_color=theme.TEXT
        ).pack(anchor="w", pady=(0, 14))

        ctk.CTkLabel(
            body, text="Place ID or Roblox Game URL", font=(font_family, 12, "bold"), text_color=theme.TEXT_DIM
        ).pack(anchor="w", pady=(0, 4))
        self.place_var = tk.StringVar(value=game.place_id if game else "")
        place_entry = ctk.CTkEntry(
            body,
            textvariable=self.place_var,
            width=400,
            height=36,
            corner_radius=8,
            fg_color=theme.CARD_2,
            border_color=theme.BORDER,
            font=(font_family, 13),
        )
        place_entry.pack(fill="x", pady=(0, 12))

        ctk.CTkLabel(
            body, text="Game name (optional)", font=(font_family, 12, "bold"), text_color=theme.TEXT_DIM
        ).pack(anchor="w", pady=(0, 4))
        self.name_var = tk.StringVar(value=game.name if game else "")
        ctk.CTkEntry(
            body,
            textvariable=self.name_var,
            width=400,
            height=36,
            corner_radius=8,
            fg_color=theme.CARD_2,
            border_color=theme.BORDER,
            font=(font_family, 13),
        ).pack(fill="x")

        ctk.CTkLabel(
            body,
            text="Leave name blank to automatically fetch the official Roblox game name.",
            font=(font_family, 12),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(6, 0))

        btns = ctk.CTkFrame(body, fg_color="transparent")
        btns.pack(fill="x", pady=(20, 0))
        ctk.CTkButton(
            btns,
            text="Save",
            width=96,
            height=34,
            corner_radius=8,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            font=(font_family, 13, "bold"),
            command=self._ok,
        ).pack(side="right")
        ctk.CTkButton(
            btns,
            text="Cancel",
            width=88,
            height=34,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            text_color=theme.TEXT,
            font=(font_family, 13),
            command=self.destroy,
        ).pack(side="right", padx=(0, 8))

        self.bind("<Return>", lambda _e: self._ok())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.after(20, lambda: theme.dark_title_bar(self, dark=(theme.CURRENT_MODE == "dark")))
        self.update_idletasks()
        px = parent.winfo_rootx() + (parent.winfo_width() - self.winfo_reqwidth()) // 2
        py = parent.winfo_rooty() + (parent.winfo_height() - self.winfo_reqheight()) // 2
        self.geometry(f"+{max(0, px)}+{max(0, py)}")
        place_entry.focus_set()
        self.wait_visibility()
        self.grab_set()
        self.wait_window()

    def _ok(self):
        place_id = launcher.parse_place_id(self.place_var.get())
        if not place_id:
            messagebox.showwarning(
                "Invalid Place ID", "Enter a numeric Place ID or a roblox.com/games/<id> URL.", parent=self
            )
            return
        name = self.name_var.get().strip()
        self.result = (name, place_id)
        self.destroy()


class App:
    def __init__(self, root: ctk.CTk, storage: Storage):
        self.root = root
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

    # ---------- layout ----------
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

    def _build_command_bar(self, row_idx: int = 0):
        """Top command bar: game icon + Place ID/preview + segmented server mode + Launch split button."""
        wrap = ctk.CTkFrame(self.content, fg_color="transparent")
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
            self._add_frost_corners(card, corners=("tl", "tr", "bl", "br"), size=22, below=inner)

        # Game icon (48x48)
        self.game_icon_lbl = ctk.CTkLabel(inner, text="", image=self._game_icon_img)
        self.game_icon_lbl.pack(side="left", padx=(2 if theme.is_xmas() else 0, 12), pady=1)

        # Game name + Change button + clean stats line (no raw Place ID input box)
        place_col = ctk.CTkFrame(inner, fg_color="transparent")
        place_col.pack(side="left", fill="x", expand=True, padx=(0, 12))

        initial_pid = (
            self.storage.active_place_id
            or (self.storage.saved_games[0].place_id if self.storage.saved_games else "")
            or (self.storage.recent_places[0] if self.storage.recent_places else "")
        )
        self.place_var = tk.StringVar(value=initial_pid)
        self.place_var.trace_add("write", lambda *_: self._schedule_game_preview(immediate=True))

        title_row = ctk.CTkFrame(place_col, fg_color="transparent")
        title_row.pack(fill="x")

        self.game_name_lbl = ctk.CTkLabel(
            title_row,
            text=self._game_display_name(initial_pid) or "No game selected",
            font=(self.font, 15, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        )
        self.game_name_lbl.pack(side="left")
        self.game_name_lbl.bind("<Button-1>", lambda _e: self._show_game_picker_menu())

        self.btn_change_game = ctk.CTkButton(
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
        self.btn_change_game.pack(side="left", padx=(8, 0))

        self.game_meta_lbl = ctk.CTkLabel(
            place_col,
            text="Add a game in Settings to get started" if not initial_pid else "Loading game info…",
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
            anchor="w",
        )
        self.game_meta_lbl.pack(fill="x", pady=(3, 0))

        # Segmented server mode control (Idea #3)
        seg_wrap = ctk.CTkFrame(inner, fg_color="transparent")
        seg_wrap.pack(side="left", padx=(0, 12))
        self.server_seg_var = tk.StringVar(value="Auto")
        self.server_seg = ctk.CTkSegmentedButton(
            seg_wrap,
            values=["Auto", "Random", "Lowest", "Same"],
            variable=self.server_seg_var,
            command=self._on_server_mode_changed,
            height=34,
            corner_radius=8,
            fg_color=theme.XMAS_SEG_BG if theme.is_xmas() else theme.CARD_2,
            selected_color=theme.accent("segment_selected"),
            selected_hover_color=theme.accent_hover("segment_selected"),
            unselected_color=theme.XMAS_SEG_BG if theme.is_xmas() else theme.CARD_2,
            unselected_hover_color=theme.HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12, "bold"),
        )
        self.server_seg.pack(pady=(9, 0) if theme.is_xmas() else (0, 0))
        if theme.is_xmas():
            self._xmas_seg_bow = ctk.CTkLabel(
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
            seg_wrap.bind("<Configure>", lambda _e: self.root.after_idle(self._sync_xmas_server_seg), add="+")
            self._sync_xmas_server_seg()
            self.root.after(60, self._sync_xmas_server_seg)

        # Primary Split Button: "▶ Launch all" + "▾" (Idea #4)
        launch_bg = theme.accent("launch")
        launch_hov = theme.accent_hover("launch")
        split = ctk.CTkFrame(inner, fg_color=launch_bg, corner_radius=8)
        split.pack(side="right", padx=(0, 2 if theme.is_xmas() else 0))

        btn_pady = (7, 3) if theme.is_xmas() else 2
        self.btn_launch_all = ctk.CTkButton(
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
            font=(self.font, 13, "bold"),
            command=self.launch_all,
        )
        self.btn_launch_all.pack(side="left", padx=(2, 0), pady=btn_pady)
        if theme.is_xmas():
            spk = ctk.CTkLabel(
                self.btn_launch_all,
                text="",
                width=14,
                height=14,
                fg_color=launch_bg,
                image=theme_xmas.make_sparkle_icon(14, theme_xmas.XMAS_GOLD_LIGHT),
            )
            spk.place(relx=1.0, rely=0.50, anchor="e", x=-8)
            theme_xmas.bind_passthrough(spk, self.btn_launch_all)

        ctk.CTkFrame(
            split,
            width=1,
            height=18,
            fg_color="#236140" if theme.is_xmas() else "#16A34A",
        ).pack(side="left", pady=(10, 6) if theme.is_xmas() else 8)

        self.btn_launch_menu = ctk.CTkButton(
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
        self.btn_launch_menu.pack(side="left", padx=(0, 2), pady=btn_pady)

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
            self._xmas_launch_cap_w = 168

            def _sync_launch_cap(ev=None) -> None:
                try:
                    scale = ctk.ScalingTracker.get_widget_scaling(split) or 1.0
                    raw_w = getattr(ev, "width", 0) or split.winfo_width()
                    sw = int(round(raw_w / scale))
                except Exception:
                    return
                if sw < 60 or abs(sw - self._xmas_launch_cap_w) < 1:
                    return
                self._xmas_launch_cap_w = sw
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
                    w_now = int(split.winfo_width() or self._xmas_launch_cap_w)
                    scale = ctk.ScalingTracker.get_widget_scaling(split) or 1.0
                    menu_zone = int(round(34 * scale))
                    if ev.x >= max(0, w_now - menu_zone):
                        self._show_launch_split_menu()
                    else:
                        self.launch_all()
                except Exception:
                    pass

            split.bind("<Configure>", _sync_launch_cap, add="+")
            snow_btn.bind("<Button-1>", _on_launch_cap_click)
            self.root.after_idle(_sync_launch_cap)

    def _build_accounts_view(self):
        view = ctk.CTkFrame(self.views_container, fg_color="transparent")
        view.grid_columnconfigure(0, weight=1)
        view.grid_rowconfigure(1, weight=1)
        self._views["accounts"] = view

        # Toolbar: Title + Search + Hop / Rejoin / Add account
        toolbar = ctk.CTkFrame(view, fg_color="transparent")
        toolbar.grid(row=0, column=0, sticky="ew", padx=20, pady=(0, 10))

        ctk.CTkLabel(
            toolbar, text="Accounts", font=(self.font, 16, "bold"), text_color=theme.TEXT
        ).pack(side="left")

        self.search_entry = ctk.CTkEntry(
            toolbar,
            placeholder_text="Search accounts…",
            width=220,
            height=32,
            corner_radius=8,
            fg_color=theme.CARD_2,
            border_color=theme.BORDER,
            border_width=1,
            font=(self.font, 12),
        )
        self.search_entry.pack(side="left", padx=(16, 0))
        self.search_entry.bind("<KeyRelease>", self._on_accounts_search_key)
        if theme.is_xmas():
            sf = ctk.CTkLabel(
                self.search_entry,
                text="",
                width=16,
                height=16,
                fg_color=theme.CARD_2,
                image=theme_xmas.make_snowflake_icon(14, theme.XMAS_ICE_FG),
            )
            sf.place(relx=1.0, rely=0.5, anchor="e", x=-8)
            sf.bind("<Button-1>", lambda _e: self.search_entry.focus_set())

        self.btn_add = ctk.CTkButton(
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
            font=(self.font, 13, "bold"),
            command=self.add_account,
        )
        self.btn_add.pack(side="right")
        if theme.is_xmas():
            add_cap = ctk.CTkLabel(
                self.btn_add,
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
            theme_xmas.bind_passthrough(add_cap, self.btn_add)

        self.btn_rejoin = ctk.CTkButton(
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
            font=(self.font, 13, "bold"),
            command=self.rejoin,
        )
        self.btn_rejoin.pack(side="right", padx=(0, 8))
        self._rejoin_tooltip = _Tooltip(self.btn_rejoin, "Rejoin last server", self.font)

        self.btn_hop = ctk.CTkButton(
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
            font=(self.font, 13, "bold"),
            command=self.hop_server,
        )
        self.btn_hop.pack(side="right", padx=(0, 8))
        self._hop_tooltip = _Tooltip(self.btn_hop, "Hop selected", self.font)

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
            self._table_hdr = ctk.CTkFrame(list_card, fg_color=hdr_bg_hex, corner_radius=0, height=hdr_h)
            self._table_hdr.grid(row=0, column=0, sticky="ew")
            self._table_hdr.grid_propagate(False)
            self._table_hdr.grid_rowconfigure(0, weight=1)
            # Match row column alignment (accounts_scroll padx=4 + row padx=6 = 10px left, +16 scrollbar = 26px right)
            self._table_hdr.grid_columnconfigure(0, minsize=46, weight=0)
            self._table_hdr.grid_columnconfigure(1, minsize=200, weight=1)
            self._table_hdr.grid_columnconfigure(2, minsize=150, weight=0)
            self._table_hdr.grid_columnconfigure(3, minsize=86, weight=0)
            self._table_hdr.grid_columnconfigure(4, minsize=142, weight=0)
            self._table_hdr.grid_columnconfigure(5, minsize=182, weight=0)

            self._xmas_tbl_hdr_w = 880
            hdr_bg_lbl = ctk.CTkLabel(
                self._table_hdr,
                text="",
                height=hdr_h,
                fg_color="transparent",
                image=theme_xmas.make_frosted_table_header(
                    self._xmas_tbl_hdr_w,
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
                    scale = ctk.ScalingTracker.get_widget_scaling(self._table_hdr) or 1.0
                    raw_w = getattr(ev, "width", 0) or self._table_hdr.winfo_width()
                    hw = int(round(raw_w / scale))
                except Exception:
                    return
                if hw < 120 or abs(hw - self._xmas_tbl_hdr_w) < 2:
                    return
                self._xmas_tbl_hdr_w = hw
                img = theme_xmas.make_frosted_table_header(
                    hw,
                    hdr_h,
                    header_bg=hdr_bg_hex,
                    outer_bg=theme.resolve(theme.BG),
                    border_color=theme.resolve(theme.BORDER),
                    radius=12,
                )
                theme.set_cfg(hdr_bg_lbl, width=hw, image=img)

            self._table_hdr.bind("<Configure>", _sync_tbl_hdr_bg, add="+")
            self.root.after_idle(_sync_tbl_hdr_bg)

            self.select_all_var = tk.BooleanVar(value=False)
            cb_all = ctk.CTkCheckBox(
                self._table_hdr,
                text="",
                width=20,
                height=20,
                checkbox_width=18,
                checkbox_height=18,
                corner_radius=4,
                variable=self.select_all_var,
                command=self._toggle_select_all,
                bg_color=hdr_bg_hex,
                fg_color=theme.BLUE,
                hover_color=theme.BLUE_HOVER,
                border_color="#98ACA5",
            )
            cb_all.grid(row=0, column=0, sticky="w", padx=(16, 8))
            cb_all.lift()

            self._hdr_labels: dict[int, ctk.CTkLabel] = {}
            for col_idx, col_name in ((1, "Account"), (2, "Server"), (3, "Session"), (4, "Status")):
                lbl = ctk.CTkLabel(
                    self._table_hdr,
                    text=col_name,
                    font=(self.font, 12, "bold"),
                    text_color="#B2C6BE",
                    fg_color=hdr_bg_hex,
                    anchor="w",
                )
                lbl.grid(row=0, column=col_idx, sticky="w", padx=4)
                lbl.lift()
                self._hdr_labels[col_idx] = lbl

            self.accounts_scroll = ctk.CTkScrollableFrame(
                list_card, fg_color="transparent", corner_radius=0
            )
            self.accounts_scroll.grid(row=2, column=0, sticky="nsew", padx=4, pady=4)
            self.accounts_scroll.grid_columnconfigure(0, weight=1)
            theme.enable_smooth_scroll(self.accounts_scroll)
            self._add_frost_corners(list_card, corners=("bl", "br"), size=24, below=self.accounts_scroll)
        else:
            self._table_hdr = ctk.CTkFrame(list_card, fg_color="transparent", height=36)
            self._table_hdr.grid(row=0, column=0, sticky="ew", padx=(10, 26), pady=(6, 4))
            self._apply_table_cols(self._table_hdr)

            self.select_all_var = tk.BooleanVar(value=False)
            ctk.CTkCheckBox(
                self._table_hdr,
                text="",
                width=20,
                checkbox_width=18,
                checkbox_height=18,
                corner_radius=4,
                variable=self.select_all_var,
                command=self._toggle_select_all,
                fg_color=theme.BLUE,
                hover_color=theme.BLUE_HOVER,
            ).grid(row=0, column=0, sticky="w", padx=(6, 8))

            self._hdr_labels: dict[int, ctk.CTkLabel] = {}
            for col_idx, col_name in ((1, "Account"), (2, "Server"), (3, "Session"), (4, "Status")):
                lbl = ctk.CTkLabel(
                    self._table_hdr,
                    text=col_name,
                    font=(self.font, 12, "bold"),
                    text_color=theme.TEXT_DIM,
                    anchor="w",
                )
                lbl.grid(row=0, column=col_idx, sticky="w", padx=4)
                self._hdr_labels[col_idx] = lbl

            ctk.CTkFrame(
                list_card,
                height=1,
                corner_radius=0,
                fg_color=theme.BORDER,
            ).grid(row=1, column=0, sticky="ew", padx=1)

            self.accounts_scroll = ctk.CTkScrollableFrame(
                list_card, fg_color="transparent", corner_radius=0
            )
            self.accounts_scroll.grid(row=2, column=0, sticky="nsew", padx=4, pady=4)
            self.accounts_scroll.grid_columnconfigure(0, weight=1)
            theme.enable_smooth_scroll(self.accounts_scroll)

    def _build_friends_view(self):
        view = ctk.CTkFrame(self.views_container, fg_color="transparent")
        view.grid_columnconfigure(0, weight=1)
        view.grid_rowconfigure(2, weight=1)
        self._views["friends"] = view

        hdr = ctk.CTkFrame(view, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=20, pady=(0, 10))
        ctk.CTkLabel(
            hdr, text="Join friends", font=(self.font, 16, "bold"), text_color=theme.TEXT
        ).pack(side="left")

        right_hdr = ctk.CTkFrame(hdr, fg_color="transparent")
        right_hdr.pack(side="right")

        ctk.CTkLabel(
            right_hdr, text="Account:", font=(self.font, 12), text_color=theme.TEXT_DIM
        ).pack(side="left", padx=(0, 6))

        self.friends_acc_var = tk.StringVar(value="No accounts")
        self.friends_acc_menu = ctk.CTkOptionMenu(
            right_hdr,
            values=["No accounts"],
            variable=self.friends_acc_var,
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
            font=(self.font, 12, "bold"),
        )
        self.friends_acc_menu.pack(side="left", padx=(0, 8))

        self.btn_refresh_friends = ctk.CTkButton(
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
            font=(self.font, 13, "bold"),
            command=self.refresh_friends,
        )
        self.btn_refresh_friends.pack(side="left")

        # Filter + target hint toolbar
        flt = ctk.CTkFrame(view, fg_color="transparent")
        flt.grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 10))

        self.friends_search_var = tk.StringVar()
        self.friends_search_entry = ctk.CTkEntry(
            flt,
            textvariable=self.friends_search_var,
            placeholder_text="Search friends or game…",
            width=240,
            height=32,
            corner_radius=8,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            text_color=theme.TEXT,
            placeholder_text_color=theme.TEXT_DIM,
            font=(self.font, 12),
        )
        self.friends_search_entry.pack(side="left", padx=(0, 12))
        self.friends_search_entry.bind("<KeyRelease>", self._on_friends_search_key)

        self.friends_ingame_only_var = tk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            flt,
            text="In-Game only",
            variable=self.friends_ingame_only_var,
            command=self._refresh_friends_view,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=5,
            border_width=2,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        ).pack(side="left")

        self.friends_target_lbl = ctk.CTkLabel(
            flt,
            text="",
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
        )
        self.friends_target_lbl.pack(side="right")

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

        self.friends_scroll = ctk.CTkScrollableFrame(card, fg_color="transparent", corner_radius=0)
        self.friends_scroll.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
        self.friends_scroll.grid_columnconfigure(0, weight=1)
        theme.enable_smooth_scroll(self.friends_scroll)
        self._add_frost_corners(card, size=20)

    def _build_saved_servers_view(self):
        view = ctk.CTkFrame(self.views_container, fg_color="transparent")
        view.grid_columnconfigure(0, weight=1)
        view.grid_rowconfigure(1, weight=1)
        self._views["saved"] = view

        hdr = ctk.CTkFrame(view, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=20, pady=(0, 12))
        ctk.CTkLabel(
            hdr, text="Saved servers", font=(self.font, 16, "bold"), text_color=theme.TEXT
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
            font=(self.font, 13, "bold"),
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

        self.saved_scroll = ctk.CTkScrollableFrame(card, fg_color="transparent", corner_radius=0)
        self.saved_scroll.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
        self.saved_scroll.grid_columnconfigure(0, weight=1)
        theme.enable_smooth_scroll(self.saved_scroll)
        self._add_frost_corners(card, size=20)

    def _build_activity_view(self):
        view = ctk.CTkFrame(self.views_container, fg_color="transparent")
        view.grid_columnconfigure(0, weight=1)
        view.grid_rowconfigure(1, weight=1)
        self._views["activity"] = view

        hdr = ctk.CTkFrame(view, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=20, pady=(0, 12))
        ctk.CTkLabel(
            hdr, text="Activity log", font=(self.font, 16, "bold"), text_color=theme.TEXT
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
            font=(self.font, 12, "bold"),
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

        self.full_log_box = tk.Text(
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
        scroll = ctk.CTkScrollbar(card, command=self.full_log_box.yview)
        self.full_log_box.configure(yscrollcommand=scroll.set)
        self.full_log_box.grid(row=0, column=0, sticky="nsew", padx=(4, 0), pady=4)
        scroll.grid(row=0, column=1, sticky="ns", padx=(0, 4), pady=4)
        self._add_frost_corners(card, size=20)

    def _build_settings_view(self):
        view = ctk.CTkFrame(self.views_container, fg_color="transparent")
        view.grid_columnconfigure(0, weight=1)
        view.grid_rowconfigure(1, weight=1)
        self._views["settings"] = view

        hdr = ctk.CTkFrame(view, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=20, pady=(0, 12))
        ctk.CTkLabel(
            hdr, text="Settings", font=(self.font, 16, "bold"), text_color=theme.TEXT
        ).pack(side="left")

        scroll = ctk.CTkScrollableFrame(view, fg_color="transparent", corner_radius=0)
        scroll.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 12))
        scroll.grid_columnconfigure(0, weight=1)
        theme.enable_smooth_scroll(scroll)
        self._settings_scroll = scroll

        # Main Card 0: Hotkey Config Center (top of Settings)
        hotkey_card = self._build_hotkey_config_card(scroll)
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
            g_left, text="Games", font=(self.font, 13, "bold"), text_color=theme.TEXT
        ).pack(anchor="w")
        ctk.CTkLabel(
            g_left,
            text="Add Roblox games here to switch between them from the top bar.",
            font=(self.font, 12),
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
            font=(self.font, 13, "bold"),
            command=self.add_game,
        ).pack(side="right")

        ctk.CTkFrame(games_card, height=1, fg_color=theme.BORDER).pack(fill="x", padx=16)

        self.games_list_frame = ctk.CTkFrame(games_card, fg_color="transparent")
        self.games_list_frame.pack(fill="x", padx=12, pady=(8, 12))

        # Farm Target Window Card
        next_row = 2
        if "farm" in self._views:
            farm_target_card = self._views["farm"].build_target_card(scroll)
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
        self._add_frost_corners(card, size=18)
        next_row += 1

        row1 = ctk.CTkFrame(card, fg_color="transparent")
        row1.pack(fill="x", padx=16, pady=(14, 10))
        left1 = ctk.CTkFrame(row1, fg_color="transparent")
        left1.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            left1, text="Appearance", font=(self.font, 13, "bold"), text_color=theme.TEXT
        ).pack(anchor="w")
        ctk.CTkLabel(
            left1,
            text="Switch between Light, Dark, and Christmas themes.",
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w")

        cur_theme_choice = (
            "🎄 Christmas"
            if self.storage.skin == "christmas"
            else ("Dark" if self.storage.theme == "dark" else "Light")
        )
        self.theme_seg_var = tk.StringVar(value=cur_theme_choice)
        ctk.CTkSegmentedButton(
            row1,
            values=["Light", "Dark", "🎄 Christmas"],
            variable=self.theme_seg_var,
            command=self._on_theme_selected,
            height=32,
            corner_radius=8,
            fg_color=theme.CARD_2,
            selected_color=theme.accent("primary"),
            selected_hover_color=theme.accent_hover("primary"),
            unselected_color=theme.CARD_2,
            unselected_hover_color=theme.HOVER,
            font=(self.font, 12, "bold"),
        ).pack(side="right")

        twinkle_row = ctk.CTkFrame(card, fg_color="transparent")
        twinkle_row.pack(fill="x", padx=16, pady=(0, 14))
        self.xmas_twinkle_var = tk.BooleanVar(value=bool(self.storage.xmas_twinkle))
        self.xmas_twinkle_cb = ctk.CTkCheckBox(
            twinkle_row,
            text="Twinkling lights (Christmas only)",
            variable=self.xmas_twinkle_var,
            command=self._on_xmas_twinkle_toggled,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=5,
            border_width=2,
            fg_color=theme.accent("primary"),
            hover_color=theme.accent_hover("primary"),
            border_color=theme.BORDER,
            text_color=theme.TEXT if theme.is_xmas() else theme.TEXT_DIM,
            font=(self.font, 12),
            state="normal" if theme.is_xmas() else "disabled",
        )
        self.xmas_twinkle_cb.pack(side="left")

        # App Update Card (Hybrid in-app version updater)
        update_card = self._build_app_update_card(scroll)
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
            left2, text="Account validation", font=(self.font, 13, "bold"), text_color=theme.TEXT
        ).pack(anchor="w")
        ctk.CTkLabel(
            left2,
            text="Verify stored cookies and refresh usernames & Roblox avatars.",
            font=(self.font, 12),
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
            font=(self.font, 13, "bold"),
            command=self.validate_all,
        ).pack(side="right")

        ctk.CTkFrame(card2, height=1, fg_color=theme.BORDER).pack(fill="x", padx=16)

        row3 = ctk.CTkFrame(card2, fg_color="transparent")
        row3.pack(fill="x", padx=16, pady=14)
        left3 = ctk.CTkFrame(row3, fg_color="transparent")
        left3.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            left3, text="Running clients", font=(self.font, 13, "bold"), text_color=theme.TEXT
        ).pack(anchor="w")
        ctk.CTkLabel(
            left3,
            text="Force-close every running RobloxPlayerBeta.exe process and cancel active queues.",
            font=(self.font, 12),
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
            font=(self.font, 13, "bold"),
            command=self.close_all,
        ).pack(side="right")

    # ---------- App Update Card (Settings) ----------
    def _build_app_update_card(self, parent: tk.Misc) -> ctk.CTkFrame:
        card = ctk.CTkFrame(
            parent,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        self._update_card = card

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
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
        ).pack(side="left", padx=(0, 10))

        self._update_status_pill = ctk.CTkFrame(
            title_row, fg_color=theme.CHIP_IDL_BG, corner_radius=999
        )
        self._update_status_pill.pack(side="left")
        self._update_status_pill_lbl = ctk.CTkLabel(
            self._update_status_pill,
            text=f"v{APP_VERSION}",
            font=(self.font, 11, "bold"),
            text_color=theme.CHIP_IDL_FG,
            padx=9,
            pady=1,
        )
        self._update_status_pill_lbl.pack()

        mode_tag = "EXE runtime" if getattr(sys, "frozen", False) else "Source mode"
        ctk.CTkLabel(
            hdr_left,
            text=f"App v{APP_VERSION}  ·  Runtime v{get_runtime_version()} ({mode_tag})",
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(2, 0))

        self._update_check_btn = ctk.CTkButton(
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
            font=(self.font, 12, "bold"),
            command=lambda: self.check_for_updates(manual=True),
        )
        self._update_check_btn.pack(side="right")

        ctk.CTkFrame(card, height=1, fg_color=theme.BORDER).pack(fill="x", padx=16)

        # Auto-check toggle row
        row_auto = ctk.CTkFrame(card, fg_color="transparent")
        row_auto.pack(fill="x", padx=16, pady=12)
        auto_left = ctk.CTkFrame(row_auto, fg_color="transparent")
        auto_left.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            auto_left,
            text="Auto-check for updates on startup",
            font=(self.font, 13),
            text_color=theme.TEXT,
        ).pack(anchor="w")
        ctk.CTkLabel(
            auto_left,
            text="Fast Python patches (~150 KB) update in seconds without rebuilding the .exe.",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w")

        self._auto_update_var = tk.BooleanVar(value=bool(self.storage.auto_check_updates))
        ctk.CTkSwitch(
            row_auto,
            text="",
            width=44,
            variable=self._auto_update_var,
            command=self._on_auto_update_toggled,
            progress_color=theme.BLUE,
            button_color="#FFFFFF",
            button_hover_color="#F3F4F6",
            fg_color=theme.BORDER,
        ).pack(side="right")

        # Dynamic update details / install panel (shown only when an update or progress is active)
        self._update_detail_panel = ctk.CTkFrame(
            card,
            fg_color=theme.CARD_2,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=10,
        )
        self._update_detail_title = ctk.CTkLabel(
            self._update_detail_panel,
            text="",
            font=(self.font, 12, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        )
        self._update_detail_title.pack(fill="x", padx=12, pady=(10, 4))

        self._update_changelog_lbl = ctk.CTkLabel(
            self._update_detail_panel,
            text="",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
            justify="left",
            wraplength=700,
        )
        self._update_changelog_lbl.pack(fill="x", padx=12, pady=(0, 8))

        action_row = ctk.CTkFrame(self._update_detail_panel, fg_color="transparent")
        action_row.pack(fill="x", padx=12, pady=(0, 10))

        prog_wrap = ctk.CTkFrame(action_row, fg_color="transparent")
        prog_wrap.pack(side="left", fill="x", expand=True, padx=(0, 12))
        self._update_progress_bar = ctk.CTkProgressBar(
            prog_wrap,
            height=8,
            corner_radius=999,
            fg_color=theme.CARD,
            progress_color=theme.BLUE,
        )
        self._update_progress_bar.set(0)
        self._update_progress_lbl = ctk.CTkLabel(
            prog_wrap,
            text="",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
        )

        self._update_install_btn = ctk.CTkButton(
            action_row,
            text="Update & Restart",
            height=32,
            width=150,
            corner_radius=8,
            fg_color=theme.GREEN,
            hover_color=theme.GREEN_HOVER,
            text_color="#FFFFFF",
            font=(self.font, 12, "bold"),
            command=self._on_install_update_clicked,
        )
        self._update_install_btn.pack(side="right")

        return card

    def _open_app_update_settings(self) -> None:
        """Jump straight to Settings and scroll the App Update card into view."""
        self._switch_nav("settings")

        def _scroll_to_card() -> None:
            scroll = getattr(self, "_settings_scroll", None)
            card = getattr(self, "_update_card", None)
            if scroll is None or card is None:
                return
            try:
                self.root.update_idletasks()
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

        self.root.after(25, _scroll_to_card)

    def _set_settings_update_dot(self, visible: bool) -> None:
        if hasattr(self, "_brand_version_btn"):
            if visible:
                theme.set_cfg(
                    self._brand_version_btn,
                    fg_color=theme.CHIP_BLUE_BG,
                    hover_color=theme.BLUE,
                    border_color=theme.BLUE,
                    text_color=theme.BLUE_FG,
                    text=f"↑ v{APP_VERSION}",
                )
            else:
                theme.set_cfg(
                    self._brand_version_btn,
                    fg_color=theme.CHIP_IDL_BG,
                    hover_color=theme.HOVER,
                    border_color=theme.BORDER,
                    text_color=theme.CHIP_IDL_FG,
                    text=f"v{APP_VERSION}",
                )
        if not hasattr(self, "_nav_update_dot"):
            return
        if visible:
            theme.set_cfg(
                self._nav_update_dot,
                fg_color=theme.CARD_2 if self._active_nav == "settings" else theme.SIDE,
            )
            if not self._nav_update_dot.winfo_manager():
                self._nav_update_dot.place(relx=0.92, rely=0.5, anchor="e")
        else:
            if self._nav_update_dot.winfo_manager():
                self._nav_update_dot.place_forget()

    def _on_auto_update_toggled(self) -> None:
        self.storage.auto_check_updates = bool(self._auto_update_var.get())
        try:
            self.storage.save()
        except Exception as exc:
            self._append_log(f"[Updater] Could not save auto-check setting: {exc}")

    def _check_rollback_notice_on_startup(self) -> None:
        try:
            notice = app_updater.pop_last_rollback_notice()
        except Exception:
            notice = ""
        if notice:
            self._append_log(f"[Updater] WARNING: {notice}")
            self.show_toast(notice, kind="warn", duration_ms=6500)

    def _maybe_auto_check_updates(self) -> None:
        if self.storage.auto_check_updates:
            self.check_for_updates(manual=False)

    def check_for_updates(self, *, manual: bool = False) -> None:
        if self._update_checking or self._update_installing:
            return
        self._update_checking = True
        if hasattr(self, "_update_check_btn"):
            theme.set_cfg(self._update_check_btn, state="disabled", text="Checking…")
            theme.set_cfg(self._update_status_pill, fg_color=theme.CHIP_IDL_BG)
            theme.set_cfg(self._update_status_pill_lbl, text="Checking…", text_color=theme.CHIP_IDL_FG)

        def _worker() -> None:
            res = app_updater.check_for_updates()
            self.post("update_checked", res, manual)

        threading.Thread(target=_worker, name="UpdateCheck", daemon=True).start()

    def _render_update_result(self, res: app_updater.UpdateCheckResult, manual: bool) -> None:
        self._update_checking = False
        self._update_result = res
        if hasattr(self, "_update_check_btn"):
            theme.set_cfg(self._update_check_btn, state="normal", text="Check for updates")

        if res.status == "up_to_date":
            self._set_settings_update_dot(False)
            theme.set_cfg(self._update_status_pill, fg_color=theme.CHIP_RUN_BG)
            theme.set_cfg(
                self._update_status_pill_lbl, text="● Up to date", text_color=theme.CHIP_RUN_FG
            )
            if self._update_detail_panel.winfo_manager():
                self._update_detail_panel.pack_forget()
            if manual:
                self.show_toast(res.message or f"You're up to date (v{res.current_app_version})", kind="ok")
            return

        if res.status == "error":
            self._set_settings_update_dot(False)
            theme.set_cfg(self._update_status_pill, fg_color=theme.CHIP_LCH_BG)
            theme.set_cfg(
                self._update_status_pill_lbl, text="Check failed", text_color=theme.CHIP_LCH_FG
            )
            if self._update_detail_panel.winfo_manager():
                self._update_detail_panel.pack_forget()
            if manual:
                self.show_toast(f"Update check failed: {res.message}", kind="warn", duration_ms=5000)
                self._append_log(f"[Updater] Warning: {res.message}")
            return

        manifest = res.manifest
        if manifest is None:
            return

        self._set_settings_update_dot(True)
        is_frozen = bool(getattr(sys, "frozen", False))

        if res.status == "patch_available":
            kb = max(1, round(manifest.patch_size / 1024)) if manifest.patch_size else 0
            size_txt = f"{kb} KB fast patch" if kb else "fast Python patch"
            theme.set_cfg(self._update_status_pill, fg_color=theme.CHIP_BLUE_BG)
            theme.set_cfg(
                self._update_status_pill_lbl,
                text=f"v{manifest.app_version} available",
                text_color=theme.BLUE_FG,
            )
            self._update_detail_title.configure(
                text=f"✨ v{manifest.app_version} available ({size_txt} — no .exe rebuild needed)"
            )
            btn_txt = "Update & Restart" if is_frozen else "Open Release Page"
        else:
            mb = f"{manifest.exe_size / (1024 * 1024):.1f} MB" if manifest.exe_size else "full .exe"
            theme.set_cfg(self._update_status_pill, fg_color=theme.CHIP_LCH_BG)
            theme.set_cfg(
                self._update_status_pill_lbl,
                text=f"Runtime v{manifest.min_runtime_version} needed",
                text_color=theme.CHIP_LCH_FG,
            )
            self._update_detail_title.configure(
                text=f"⬆ v{manifest.app_version} requires new .exe runtime ({mb})"
            )
            can_swap = is_frozen and bool(manifest.exe_url and manifest.exe_sha256)
            btn_txt = "Download .exe & Restart" if can_swap else "Open Release Page"

        notes = manifest.changelog or "Bug fixes and improvements."
        if not is_frozen:
            notes = f"{notes}\n\n(Running from source — run 'git pull' or open the GitHub Release page.)"
        self._update_changelog_lbl.configure(text=notes)
        theme.set_cfg(self._update_install_btn, text=btn_txt, state="normal")
        if not self._update_detail_panel.winfo_manager():
            self._update_detail_panel.pack(fill="x", padx=16, pady=(0, 14))

        if not manual:
            self.show_toast(
                f"Update available: v{manifest.app_version} — open Settings to update",
                kind="info",
                duration_ms=5500,
            )
        else:
            self.show_toast(f"Update available: v{manifest.app_version}", kind="ok")

    def _on_install_update_clicked(self) -> None:
        if self._update_installing or self._update_result is None or self._update_result.manifest is None:
            return
        res = self._update_result
        manifest = res.manifest
        is_frozen = bool(getattr(sys, "frozen", False))

        if not is_frozen or (res.status == "exe_required" and not (manifest.exe_url and manifest.exe_sha256)):
            webbrowser.open(manifest.release_url or RELEASES_PAGE_URL)
            self._append_log(f"[Updater] Opened release page for v{manifest.app_version}.")
            return

        self._update_installing = True
        theme.set_cfg(self._update_install_btn, state="disabled", text="Updating…")
        theme.set_cfg(self._update_check_btn, state="disabled")
        self._update_progress_bar.set(0)
        self._update_progress_bar.pack(fill="x", pady=(0, 4))
        self._update_progress_lbl.configure(text="Starting download…")
        self._update_progress_lbl.pack(anchor="w")

        def _on_prog(done: int, total: int) -> None:
            self.post("update_progress", done, total)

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
                    self.post("update_ready", "patch", manifest.app_version, None)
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
                    self.post("update_ready", "exe", manifest.app_version, str(swap_script))
            except Exception as exc:
                self.post("update_error", str(exc))

        threading.Thread(target=_worker, name="UpdateInstall", daemon=True).start()

    def _finish_update_and_restart(self, kind: str, version: str, swap_script: str | None) -> None:
        self._update_installing = False
        self._append_log(f"[Updater] Installed v{version} ({kind}); restarting…")
        self.show_toast(f"Updated to v{version} — restarting…", kind="ok")

        def _relaunch() -> None:
            try:
                if kind == "exe" and swap_script:
                    app_updater.launch_exe_swapper(Path(swap_script))
                else:
                    flags = getattr(subprocess, "DETACHED_PROCESS", 0)
                    subprocess.Popen([sys.executable], creationflags=flags, close_fds=True)
            except Exception as exc:
                self._append_log(f"[Updater] Failed to relaunch: {exc}")
                return
            if self._close_handler is not None:
                self._close_handler()
            else:
                self.farm.shutdown()
                self.root.destroy()

        self.root.after(400, _relaunch)

    # ---------- Hotkey Config Center (Settings Card) ----------
    def _build_hotkey_config_card(self, parent: tk.Misc) -> ctk.CTkFrame:
        card = ctk.CTkFrame(
            parent,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        self._hotkey_card = card
        self._hotkey_rows = {}

        # Header
        hdr = ctk.CTkFrame(card, fg_color="transparent")
        hdr.pack(fill="x", padx=16, pady=(14, 10))
        hdr_left = ctk.CTkFrame(hdr, fg_color="transparent")
        hdr_left.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            hdr_left,
            text="⌨  Hotkey Config",
            font=(self.font, 14, "bold"),
            text_color=theme.TEXT,
        ).pack(anchor="w")
        ctk.CTkLabel(
            hdr_left,
            text="Global keyboard shortcuts. Click a key to rebind; Esc cancels, Backspace unbinds.",
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w")

        ctk.CTkButton(
            hdr,
            text="Reset all",
            height=32,
            width=90,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.font, 12, "bold"),
            command=self._reset_all_hotkeys,
        ).pack(side="right")

        ctk.CTkFrame(card, height=1, fg_color=theme.BORDER).pack(fill="x", padx=16)

        # Table header
        col_hdr = ctk.CTkFrame(card, fg_color="transparent")
        col_hdr.pack(fill="x", padx=16, pady=(8, 4))
        self._configure_hotkey_row_grid(col_hdr)
        for col_idx, title in enumerate(("ACTION", "KEY", "TRIGGER", "SCOPE", "ON", "")):
            if not title:
                continue
            ctk.CTkLabel(
                col_hdr,
                text=title,
                font=(self.font, 10, "bold"),
                text_color=theme.TEXT_DIM,
                anchor="w",
            ).grid(row=0, column=col_idx, sticky="w", padx=(0, 8))

        ctk.CTkFrame(card, height=1, fg_color=theme.BORDER).pack(fill="x", padx=16)

        # Action rows
        rows_container = ctk.CTkFrame(card, fg_color="transparent")
        rows_container.pack(fill="x", padx=16, pady=(4, 8))

        for idx, adef in enumerate(HOTKEY_ACTIONS):
            if idx > 0:
                ctk.CTkFrame(rows_container, height=1, fg_color=theme.BORDER).pack(fill="x")
            self._build_hotkey_action_row(rows_container, adef)

        # Consolidated conflict warning banner (packed dynamically when conflicts exist)
        self._hotkey_conflict_banner = ctk.CTkFrame(
            card,
            fg_color=theme.CHIP_ERR_BG,
            border_color=theme.RED,
            border_width=1,
            corner_radius=8,
        )
        self._hotkey_conflict_lbl = ctk.CTkLabel(
            self._hotkey_conflict_banner,
            text="",
            font=(self.font, 12, "bold"),
            text_color=theme.CHIP_ERR_FG,
            anchor="w",
            justify="left",
            wraplength=760,
        )
        self._hotkey_conflict_lbl.pack(fill="x", padx=12, pady=8)

        self._refresh_hotkey_card_ui()
        return card

    @staticmethod
    def _configure_hotkey_row_grid(frame: ctk.CTkFrame) -> None:
        frame.grid_columnconfigure(0, weight=1, minsize=170)
        frame.grid_columnconfigure(1, minsize=186)
        frame.grid_columnconfigure(2, minsize=136)
        frame.grid_columnconfigure(3, minsize=112)
        frame.grid_columnconfigure(4, minsize=62)
        frame.grid_columnconfigure(5, minsize=30)

    def _build_hotkey_action_row(self, parent: tk.Misc, adef) -> None:
        aid = adef.id
        binding = self.storage.hotkeys.get(aid)
        has_options = aid in ("respawn", "hop_server", "rejoin")

        outer = ctk.CTkFrame(parent, fg_color="transparent")
        outer.pack(fill="x", pady=4)

        row = ctk.CTkFrame(outer, fg_color="transparent")
        row.pack(fill="x", pady=4)
        self._configure_hotkey_row_grid(row)

        # Col 0: Icon + Action label
        act_lbl = ctk.CTkLabel(
            row,
            text=f"{adef.icon}  {adef.label}",
            font=(self.font, 13, "bold" if aid == "hop_server" else "normal"),
            text_color=theme.TEXT,
            anchor="w",
        )
        act_lbl.grid(row=0, column=0, sticky="w", padx=(0, 8))

        # Col 1: Key chip button + edit icon cue
        key_wrap = ctk.CTkFrame(row, fg_color="transparent")
        key_wrap.grid(row=0, column=1, sticky="w", padx=(0, 8))
        key_btn = ctk.CTkButton(
            key_wrap,
            text=display_binding(binding.key),
            height=30,
            width=128,
            corner_radius=8,
            fg_color=theme.CHIP_BLUE_BG,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BLUE,
            text_color=theme.BLUE_FG,
            font=(self.font, 12, "bold"),
            command=lambda a=aid: self._toggle_hotkey_capture(a),
        )
        key_btn.pack(side="left", padx=(0, 4))

        edit_btn = ctk.CTkButton(
            key_wrap,
            text="✎",
            height=30,
            width=30,
            corner_radius=8,
            fg_color="transparent",
            hover_color=theme.HOVER,
            text_color=theme.TEXT_DIM,
            font=(self.font, 13),
            command=lambda a=aid: self._toggle_hotkey_capture(a),
        )
        edit_btn.pack(side="left")

        # Col 2: Trigger (Press / Tap alone / Double-press checkbox)
        double_var: tk.BooleanVar | None = None
        if adef.supports_double_press:
            double_var = tk.BooleanVar(value=bool(binding.double_press))
            ctk.CTkCheckBox(
                row,
                text="Double-press",
                variable=double_var,
                command=lambda a=aid: self._on_hotkey_double_press_toggled(a),
                checkbox_width=16,
                checkbox_height=16,
                corner_radius=4,
                fg_color=theme.BLUE,
                hover_color=theme.BLUE_HOVER,
                text_color=theme.TEXT,
                font=(self.font, 12),
            ).grid(row=0, column=2, sticky="w", padx=(0, 8))
        else:
            trig_txt = "Tap alone" if adef.trigger == "tap" else "Press"
            ctk.CTkLabel(
                row,
                text=trig_txt,
                font=(self.font, 12),
                text_color=theme.TEXT_DIM,
                anchor="w",
            ).grid(row=0, column=2, sticky="w", padx=(0, 8))

        # Col 3: Scope pill
        is_global = adef.scope == "global"
        scope_pill = ctk.CTkFrame(
            row,
            fg_color=theme.CHIP_IDL_BG if is_global else theme.CHIP_PURPLE_BG,
            corner_radius=999,
        )
        scope_pill.grid(row=0, column=3, sticky="w", padx=(0, 8))
        ctk.CTkLabel(
            scope_pill,
            text="Global" if is_global else "Roblox focused",
            font=(self.font, 11, "bold"),
            text_color=theme.CHIP_IDL_FG if is_global else theme.PURPLE_FG,
            padx=9,
            pady=2,
        ).pack()

        # Col 4: Enable switch (or lock icon for Emergency Stop)
        enabled_var: tk.BooleanVar | None = None
        switch: ctk.CTkSwitch | None = None
        if adef.can_disable:
            enabled_var = tk.BooleanVar(value=bool(binding.enabled))
            switch = ctk.CTkSwitch(
                row,
                text="",
                width=42,
                variable=enabled_var,
                command=lambda a=aid: self._on_hotkey_enabled_toggled(a),
                progress_color=theme.BLUE,
                button_color="#FFFFFF",
                button_hover_color="#F3F4F6",
                fg_color=theme.BORDER,
            )
            switch.grid(row=0, column=4, sticky="w", padx=(0, 4))
        else:
            lock_lbl = ctk.CTkLabel(
                row,
                text="🔒",
                font=(self.font, 13),
                text_color=theme.TEXT_DIM,
                width=42,
                anchor="center",
            )
            lock_lbl.grid(row=0, column=4, sticky="w", padx=(0, 4))
            _Tooltip(lock_lbl, "Emergency Stop is always enabled for safety.", self.font)

        # Col 5: Optional expandable options button
        exp_btn: ctk.CTkButton | None = None
        opts_frame: ctk.CTkFrame | None = None
        extra_widgets: dict[str, object] = {}
        if has_options:
            exp_btn = ctk.CTkButton(
                row,
                text="▸",
                width=26,
                height=26,
                corner_radius=6,
                fg_color="transparent",
                hover_color=theme.HOVER,
                text_color=theme.TEXT_DIM,
                font=(self.font, 13, "bold"),
                command=lambda a=aid: self._toggle_hotkey_options(a),
            )
            exp_btn.grid(row=0, column=5, sticky="e")

            opts_frame = ctk.CTkFrame(
                outer,
                fg_color=theme.CARD_2,
                corner_radius=8,
            )
            extra_widgets = self._populate_hotkey_options_panel(opts_frame, aid, binding)

        self._hotkey_rows[aid] = {
            "def": adef,
            "key_btn": key_btn,
            "edit_btn": edit_btn,
            "double_var": double_var,
            "enabled_var": enabled_var,
            "switch": switch,
            "exp_btn": exp_btn,
            "opts_frame": opts_frame,
            "extra": extra_widgets,
        }

    def _populate_hotkey_options_panel(
        self,
        panel: ctk.CTkFrame,
        action_id: str,
        binding,
    ) -> dict[str, object]:
        extra: dict[str, object] = {}
        inner = ctk.CTkFrame(panel, fg_color="transparent")
        inner.pack(fill="x", padx=12, pady=8)

        def _add_num_input(
            parent_f: tk.Misc,
            label: str,
            var: tk.StringVar,
            unit: str,
            commit_cb,
            width: int = 58,
        ) -> None:
            blk = ctk.CTkFrame(parent_f, fg_color="transparent")
            blk.pack(side="left", padx=(0, 16))
            ctk.CTkLabel(
                blk, text=label, font=(self.font, 12), text_color=theme.TEXT_DIM
            ).pack(side="left", padx=(0, 6))
            ent = ctk.CTkEntry(
                blk,
                textvariable=var,
                width=width,
                height=28,
                corner_radius=6,
                fg_color=theme.CARD,
                border_color=theme.BORDER,
                text_color=theme.TEXT,
                font=(self.font, 12),
                justify="center",
            )
            ent.pack(side="left")
            ent.bind("<Return>", commit_cb)
            ent.bind("<FocusOut>", commit_cb)
            ctk.CTkLabel(
                blk, text=unit, font=(self.font, 12), text_color=theme.TEXT_DIM
            ).pack(side="left", padx=(4, 0))

        if action_id == "respawn":
            opts = binding.options
            menu_var = tk.StringVar(value=str(int(opts.get("menu_delay_ms", 120))))
            confirm_var = tk.StringVar(value=str(int(opts.get("confirm_delay_ms", 80))))
            cd_var = tk.StringVar(value=f"{float(opts.get('cooldown_sec', 1.0)):.1f}")
            cb = lambda _e=None: self._commit_hotkey_options("respawn")
            _add_num_input(inner, "Menu delay", menu_var, "ms", cb)
            _add_num_input(inner, "Confirm delay", confirm_var, "ms", cb)
            _add_num_input(inner, "Cooldown", cd_var, "s", cb)
            extra.update({"menu_var": menu_var, "confirm_var": confirm_var, "cd_var": cd_var})

            shift_tip = ctk.CTkLabel(
                panel,
                text="Tip: disable Shift Lock in Roblox settings or pick another key. If Esc menu is open, Esc closes it instead.",
                font=(self.font, 11),
                text_color=theme.TEXT_DIM,
                anchor="w",
            )
            shift_tip.pack(fill="x", padx=12, pady=(0, 8))
            extra["shift_tip"] = shift_tip

        elif action_id in ("hop_server", "rejoin"):
            opts = binding.options
            target_lbl_map = {"focused": "Focused window", "selected": "Selected / running"}
            cur_target = str(opts.get("target", "focused"))
            target_var = tk.StringVar(value=target_lbl_map.get(cur_target, "Focused window"))

            ctk.CTkLabel(
                inner,
                text="Hop target" if action_id == "hop_server" else "Rejoin target",
                font=(self.font, 12),
                text_color=theme.TEXT_DIM,
            ).pack(side="left", padx=(0, 6))
            ctk.CTkOptionMenu(
                inner,
                values=["Focused window", "Selected / running"],
                variable=target_var,
                command=lambda _choice, a=action_id: self._commit_hotkey_options(a),
                width=165,
                height=28,
                corner_radius=6,
                fg_color=theme.CARD,
                button_color=theme.HOVER,
                button_hover_color=theme.BORDER,
                dropdown_fg_color=theme.CARD,
                dropdown_hover_color=theme.HOVER,
                dropdown_text_color=theme.TEXT,
                text_color=theme.TEXT,
                font=(self.font, 12),
            ).pack(side="left", padx=(0, 18))

            cd_var = tk.StringVar(value=f"{float(opts.get('cooldown_sec', 4.0)):.0f}")
            _add_num_input(
                inner,
                "Cooldown",
                cd_var,
                "s",
                lambda _e=None, a=action_id: self._commit_hotkey_options(a),
            )
            extra.update({"target_var": target_var, "cd_var": cd_var})

        return extra

    def _toggle_hotkey_options(self, action_id: str) -> None:
        row_info = self._hotkey_rows.get(action_id)
        if not row_info or row_info["opts_frame"] is None:
            return
        if action_id in self._hotkey_expanded:
            self._hotkey_expanded.discard(action_id)
            row_info["opts_frame"].pack_forget()
            row_info["exp_btn"].configure(text="▸")
        else:
            self._hotkey_expanded.add(action_id)
            row_info["opts_frame"].pack(fill="x", padx=(16, 4), pady=(2, 6))
            row_info["exp_btn"].configure(text="▾")

    def _commit_hotkey_options(self, action_id: str) -> None:
        row_info = self._hotkey_rows.get(action_id)
        if not row_info:
            return
        b = self.storage.hotkeys.get(action_id)
        extra = row_info["extra"]
        changed = False

        if action_id == "respawn":
            opts = b.options
            try:
                menu_ms = max(30, min(1000, int(extra["menu_var"].get().strip())))
            except ValueError:
                menu_ms = int(opts.get("menu_delay_ms", 120))
            try:
                confirm_ms = max(30, min(1000, int(extra["confirm_var"].get().strip())))
            except ValueError:
                confirm_ms = int(opts.get("confirm_delay_ms", 80))
            try:
                cd = round(max(0.3, min(10.0, float(extra["cd_var"].get().strip()))), 2)
            except ValueError:
                cd = float(opts.get("cooldown_sec", 1.0))
            extra["menu_var"].set(str(menu_ms))
            extra["confirm_var"].set(str(confirm_ms))
            extra["cd_var"].set(f"{cd:.1f}")
            if (
                menu_ms != opts.get("menu_delay_ms")
                or confirm_ms != opts.get("confirm_delay_ms")
                or cd != opts.get("cooldown_sec")
            ):
                opts["menu_delay_ms"] = menu_ms
                opts["confirm_delay_ms"] = confirm_ms
                opts["cooldown_sec"] = cd
                changed = True

        elif action_id in ("hop_server", "rejoin"):
            opts = b.options
            raw_t = extra["target_var"].get()
            target_val = "selected" if "Selected" in raw_t else "focused"
            try:
                cd = round(max(2.0, min(60.0, float(extra["cd_var"].get().strip()))), 1)
            except ValueError:
                cd = float(opts.get("cooldown_sec", 4.0))
            extra["cd_var"].set(f"{cd:.0f}" if cd == int(cd) else f"{cd:.1f}")
            if target_val != opts.get("target") or cd != opts.get("cooldown_sec"):
                opts["target"] = target_val
                opts["cooldown_sec"] = cd
                changed = True

        if changed:
            try:
                self.storage.save()
            except Exception as exc:
                self._append_log(f"[Hotkey] Could not save options: {exc}")
            self._sync_hotkeys_to_controller(emit_conflicts=False)

    def _sync_hotkeys_to_controller(self, *, emit_conflicts: bool = False) -> None:
        conflicts = self.farm.update_hotkeys(self.storage.hotkeys, emit_conflicts=emit_conflicts)
        self._hotkey_conflicts = conflicts
        # Re-apply temporary disarms for any unresolved candidate errors still shown on screen
        for cand_aid in list(self._hotkey_conflict_candidates.keys()):
            self.farm.disable_hotkey_for_conflict(cand_aid)
        self._refresh_hotkey_card_ui()
        self._refresh_dynamic_hotkey_labels()

    def _refresh_hotkey_card_ui(self) -> None:
        if not hasattr(self, "_hotkey_card") or not self._hotkey_rows:
            return

        banner_lines: list[str] = []
        any_conflict = False

        for adef in HOTKEY_ACTIONS:
            aid = adef.id
            row_info = self._hotkey_rows.get(aid)
            if not row_info:
                continue
            b = self.storage.hotkeys.get(aid)
            key_btn = row_info["key_btn"]
            enabled_var = row_info["enabled_var"]
            switch = row_info["switch"]
            double_var = row_info["double_var"]

            if double_var is not None:
                double_var.set(bool(b.double_press))

            # Determine active conflict (either from unsaved candidate or saved conflict)
            cand_entry = self._hotkey_conflict_candidates.get(aid)
            saved_conflicts = self._hotkey_conflicts.get(aid, [])
            if cand_entry is not None:
                shown_key, row_conflicts = cand_entry
            else:
                shown_key, row_conflicts = b.key, saved_conflicts

            is_capturing = self._hotkey_capture_action == aid
            if is_capturing:
                if self._hotkey_capture_pending_mod:
                    preview = f"{display_binding(self._hotkey_capture_pending_mod)} + …"
                else:
                    preview = "Press keys… (Esc)"
                theme.set_cfg(
                    key_btn,
                    text=preview,
                    width=148,
                    fg_color=theme.BLUE,
                    hover_color=theme.BLUE_HOVER,
                    border_color=theme.BLUE,
                    text_color="#FFFFFF",
                )
            elif row_conflicts:
                any_conflict = True
                theme.set_cfg(
                    key_btn,
                    text=display_binding(shown_key),
                    width=128,
                    fg_color=theme.CHIP_ERR_BG,
                    hover_color=theme.CHIP_ERR_BG,
                    border_color=theme.RED,
                    text_color=theme.CHIP_ERR_FG,
                )
                sources = "; ".join(c.source_label for c in row_conflicts)
                banner_lines.append(
                    f'⚠ {adef.label} ("{display_binding(shown_key)}"): {sources}.'
                )
            elif not b.key or (adef.can_disable and not b.enabled):
                idle_txt = f"{display_binding(b.key)} (OFF)" if b.key else "—"
                theme.set_cfg(
                    key_btn,
                    text=idle_txt,
                    width=128,
                    fg_color=theme.CHIP_IDL_BG,
                    hover_color=theme.HOVER,
                    border_color=theme.BORDER,
                    text_color=theme.CHIP_IDL_FG,
                )
            else:
                theme.set_cfg(
                    key_btn,
                    text=display_binding(b.key),
                    width=128,
                    fg_color=theme.CHIP_BLUE_BG,
                    hover_color=theme.HOVER,
                    border_color=theme.BLUE,
                    text_color=theme.BLUE_FG,
                )

            if enabled_var is not None and switch is not None:
                if row_conflicts:
                    enabled_var.set(False)
                    theme.set_cfg(switch, state="disabled")
                else:
                    enabled_var.set(bool(b.enabled))
                    theme.set_cfg(switch, state="normal")

        if any_conflict and banner_lines:
            banner_lines.append("Conflicting hotkey(s) are DISABLED until changed.")
            self._hotkey_conflict_lbl.configure(text="\n".join(banner_lines))
            if not self._hotkey_conflict_banner.winfo_manager():
                self._hotkey_conflict_banner.pack(fill="x", padx=16, pady=(4, 12))
            if not self._hotkey_capture_action:
                theme.set_cfg(self._hotkey_card, border_color=theme.RED)
        else:
            if self._hotkey_conflict_banner.winfo_manager():
                self._hotkey_conflict_banner.pack_forget()
            if self._hotkey_capture_action:
                theme.set_cfg(self._hotkey_card, border_color=theme.BLUE)
            else:
                theme.set_cfg(self._hotkey_card, border_color=theme.BORDER)

    def _refresh_dynamic_hotkey_labels(self) -> None:
        if "farm" in self._views and hasattr(self._views["farm"], "refresh_hotkey_labels"):
            self._views["farm"].refresh_hotkey_labels()
        if hasattr(self, "_hop_tooltip"):
            b = self.storage.hotkeys.get("hop_server")
            if b.enabled and b.key and "hop_server" not in self._hotkey_conflicts:
                self._hop_tooltip.set_text(f"Hop selected ({display_binding(b.key)} in game)")
            else:
                self._hop_tooltip.set_text("Hop selected")
        if hasattr(self, "_rejoin_tooltip"):
            b = self.storage.hotkeys.get("rejoin")
            if b.enabled and b.key and "rejoin" not in self._hotkey_conflicts:
                self._rejoin_tooltip.set_text(f"Rejoin ({display_binding(b.key)} in game)")
            else:
                self._rejoin_tooltip.set_text("Rejoin last server")

    def _on_hotkey_enabled_toggled(self, action_id: str) -> None:
        adef = HOTKEY_ACTION_MAP[action_id]
        row_info = self._hotkey_rows.get(action_id)
        if not row_info or row_info["enabled_var"] is None:
            return
        if action_id in self._hotkey_conflict_candidates or action_id in self._hotkey_conflicts:
            row_info["enabled_var"].set(False)
            return
        b = self.storage.hotkeys.get(action_id)
        new_en = bool(row_info["enabled_var"].get())
        if new_en and not b.key:
            row_info["enabled_var"].set(False)
            self.show_toast(f"Assign a key for {adef.label} first.", kind="info")
            return
        b.enabled = new_en
        try:
            self.storage.save()
        except Exception as exc:
            self._append_log(f"[Hotkey] Could not save hotkey toggle: {exc}")
        self._sync_hotkeys_to_controller(emit_conflicts=False)
        state_txt = f"enabled ({display_binding(b.key)})" if b.enabled else "disabled"
        self.show_toast(f"{adef.label} {state_txt}", kind="ok" if b.enabled else "info")

    def _on_hotkey_double_press_toggled(self, action_id: str) -> None:
        row_info = self._hotkey_rows.get(action_id)
        if not row_info or row_info["double_var"] is None:
            return
        b = self.storage.hotkeys.get(action_id)
        b.double_press = bool(row_info["double_var"].get())
        try:
            self.storage.save()
        except Exception as exc:
            self._append_log(f"[Hotkey] Could not save double-press setting: {exc}")
        self._sync_hotkeys_to_controller(emit_conflicts=False)

    def _toggle_hotkey_capture(self, action_id: str) -> None:
        if self._hotkey_capture_action == action_id:
            self._cancel_hotkey_capture()
        else:
            self._start_hotkey_capture(action_id)

    def _start_hotkey_capture(self, action_id: str) -> None:
        if self._hotkey_capture_action is not None:
            self._end_hotkey_capture(restore_suppressed=False)
        self._hotkey_capture_action = action_id
        self._hotkey_capture_pending_mod = None
        self.farm.set_hotkey_capture_suppressed(True)
        try:
            self.root.focus_set()
        except Exception:
            pass
        self._hotkey_capture_press_id = self.root.bind(
            "<KeyPress>", self._on_hotkey_capture_keypress, add="+"
        )
        self._hotkey_capture_release_id = self.root.bind(
            "<KeyRelease>", self._on_hotkey_capture_keyrelease, add="+"
        )
        self._hotkey_capture_focus_id = self.root.bind(
            "<FocusOut>", self._on_hotkey_capture_focus_out, add="+"
        )
        self._hotkey_capture_after_id = self.root.after(10_000, self._cancel_hotkey_capture)
        self._refresh_hotkey_card_ui()

    def _on_hotkey_capture_focus_out(self, event) -> None:
        """Cancel capture if the entire Manager window loses focus (e.g. user Alt+Tabs away)."""
        if self._hotkey_capture_action is None:
            return
        if getattr(event, "widget", None) is self.root:
            self._cancel_hotkey_capture()

    def _end_hotkey_capture(self, *, restore_suppressed: bool = True) -> None:
        self._hotkey_capture_action = None
        self._hotkey_capture_pending_mod = None
        if self._hotkey_capture_after_id is not None:
            try:
                self.root.after_cancel(self._hotkey_capture_after_id)
            except Exception:
                pass
            self._hotkey_capture_after_id = None
        if self._hotkey_capture_press_id is not None:
            try:
                self.root.unbind("<KeyPress>", self._hotkey_capture_press_id)
            except Exception:
                pass
            self._hotkey_capture_press_id = None
        if self._hotkey_capture_release_id is not None:
            try:
                self.root.unbind("<KeyRelease>", self._hotkey_capture_release_id)
            except Exception:
                pass
            self._hotkey_capture_release_id = None
        if self._hotkey_capture_focus_id is not None:
            try:
                self.root.unbind("<FocusOut>", self._hotkey_capture_focus_id)
            except Exception:
                pass
            self._hotkey_capture_focus_id = None
        if restore_suppressed:
            self.root.after(150, lambda: self.farm.set_hotkey_capture_suppressed(False))
        self._refresh_hotkey_card_ui()

    def _cancel_hotkey_capture(self) -> None:
        if self._hotkey_capture_action is None:
            return
        self._end_hotkey_capture(restore_suppressed=True)

    def _on_hotkey_capture_keypress(self, event) -> str:
        aid = self._hotkey_capture_action
        if aid is None:
            return ""
        adef = HOTKEY_ACTION_MAP[aid]
        key_name = tk_keysym_to_name(event)
        mods = set(tk_event_modifiers(event))
        if self._hotkey_capture_pending_mod and self._hotkey_capture_pending_mod != key_name:
            mods.add(self._hotkey_capture_pending_mod)
        if key_name:
            mods.discard(key_name)

        if not key_name:
            return "break"

        # Esc (without modifiers) cancels capture
        if key_name == "esc" and not mods:
            self._cancel_hotkey_capture()
            return "break"

        # Backspace / Delete (without modifiers) unbinds the action
        if key_name in ("backspace", "delete") and not mods:
            self._end_hotkey_capture(restore_suppressed=True)
            self._apply_hotkey_candidate(aid, "")
            return "break"

        # For chord-capable actions, holding a modifier starts a chord preview;
        # releasing it without another key binds the bare modifier.
        if key_name in MODIFIER_KEYS and adef.allow_chord and not mods:
            self._hotkey_capture_pending_mod = key_name
            self._refresh_hotkey_card_ui()
            return "break"

        candidate = format_binding(mods, key_name)
        self._end_hotkey_capture(restore_suppressed=True)
        self._apply_hotkey_candidate(aid, candidate)
        return "break"

    def _on_hotkey_capture_keyrelease(self, event) -> str:
        aid = self._hotkey_capture_action
        if aid is None or self._hotkey_capture_pending_mod is None:
            return ""
        key_name = tk_keysym_to_name(event)
        if key_name == self._hotkey_capture_pending_mod:
            candidate = key_name
            self._end_hotkey_capture(restore_suppressed=True)
            self._apply_hotkey_candidate(aid, candidate)
            return "break"
        return ""

    def _apply_hotkey_candidate(self, action_id: str, candidate: str) -> None:
        adef = HOTKEY_ACTION_MAP[action_id]
        norm = normalize_binding(candidate)

        # Unbind request
        if not norm:
            if not adef.can_disable:
                conflicts = self.farm.check_hotkey_conflict(action_id, "")
                self._hotkey_conflict_candidates[action_id] = ("", conflicts)
                self._refresh_hotkey_card_ui()
                self.show_toast(f"{adef.label} cannot be unbound.", kind="warn")
                return
            self._hotkey_conflict_candidates.pop(action_id, None)
            b = self.storage.hotkeys.get(action_id)
            b.key = ""
            b.enabled = False
            try:
                self.storage.save()
            except Exception as exc:
                self._append_log(f"[Hotkey] Could not save unbound hotkey: {exc}")
            self._sync_hotkeys_to_controller(emit_conflicts=False)
            self.show_toast(f"{adef.label} unbound", kind="info")
            return

        conflicts = self.farm.check_hotkey_conflict(action_id, norm)
        if conflicts:
            # Show red chip + banner, do NOT persist, disarm conflicting action(s)
            self._hotkey_conflict_candidates[action_id] = (norm, conflicts)
            self.farm.disable_hotkey_for_conflict(action_id)
            self._refresh_hotkey_card_ui()
            sources = "; ".join(c.source_label for c in conflicts)
            self.show_toast(
                f'"{display_binding(norm)}" conflicts with {conflicts[0].source_label}. Choose another key.',
                kind="warn",
                duration_ms=5000,
            )
            self._append_log(
                f"[Hotkey] Blocked '{display_binding(norm)}' for {adef.label}: {sources}"
            )
            return

        # Valid binding: clear candidate error, auto-enable, save, and re-arm live
        self._hotkey_conflict_candidates.pop(action_id, None)
        b = self.storage.hotkeys.get(action_id)
        b.key = norm
        b.enabled = True
        try:
            self.storage.save()
        except Exception as exc:
            self._append_log(f"[Hotkey] Could not save hotkey: {exc}")
        self._sync_hotkeys_to_controller(emit_conflicts=False)
        self.show_toast(f"{adef.label} set to {display_binding(norm)}", kind="ok")
        self._append_log(f"[Hotkey] {adef.label} bound to {display_binding(norm)} (enabled).")

    def _reset_all_hotkeys(self, *, confirm: bool = True) -> None:
        if self._hotkey_capture_action is not None:
            self._cancel_hotkey_capture()
        if confirm and not messagebox.askyesno(
            "Reset Hotkeys",
            "Reset all hotkeys and timing options to their default values?",
            parent=self.root,
        ):
            return
        self._hotkey_conflict_candidates.clear()
        self.storage.hotkeys = HotkeyConfig.defaults()
        try:
            self.storage.save()
        except Exception as exc:
            self._append_log(f"[Hotkey] Could not save default hotkeys: {exc}")
        self._sync_hotkeys_to_controller(emit_conflicts=False)
        # Sync option panel inputs back to defaults
        for aid, row_info in self._hotkey_rows.items():
            extra = row_info["extra"]
            b = self.storage.hotkeys.get(aid)
            if aid == "respawn" and extra:
                extra["menu_var"].set(str(b.options.get("menu_delay_ms", 120)))
                extra["confirm_var"].set(str(b.options.get("confirm_delay_ms", 80)))
                extra["cd_var"].set(f"{float(b.options.get('cooldown_sec', 1.0)):.1f}")
            elif aid in ("hop_server", "rejoin") and extra:
                extra["target_var"].set("Focused window")
                extra["cd_var"].set(f"{float(b.options.get('cooldown_sec', 4.0)):.0f}")
        self.show_toast("All hotkeys reset to defaults", kind="ok")
        self._append_log("[Hotkey] Reset all hotkeys to defaults.")

    def _check_hotkeys_on_startup(self) -> None:
        if self._hotkey_capture_action is not None or self._hotkey_conflict_candidates:
            return
        conflicts = self.farm.update_hotkeys(self.storage.hotkeys, emit_conflicts=False)
        self._hotkey_conflicts = conflicts
        self._refresh_hotkey_card_ui()
        self._refresh_dynamic_hotkey_labels()
        if conflicts:
            first_aid = next(iter(conflicts))
            adef = HOTKEY_ACTION_MAP.get(first_aid)
            lbl = adef.label if adef else first_aid
            key_txt = display_binding(self.storage.hotkeys.get(first_aid).key)
            first_src = conflicts[first_aid][0].source_label
            self.show_toast(
                f"{lbl} hotkey disabled: {key_txt} overlaps with {first_src}",
                kind="warn",
                duration_ms=6000,
            )
            for aid, cs in conflicts.items():
                a_lbl = HOTKEY_ACTION_MAP[aid].label if aid in HOTKEY_ACTION_MAP else aid
                sources = "; ".join(c.source_label for c in cs)
                self._append_log(
                    f"[Hotkey] Warning: {a_lbl} disabled on startup due to overlap: {sources}"
                )

    def show_ingame_hud(
        self,
        message: str,
        *,
        kind: str = "info",
        duration_ms: int = 2400,
    ) -> None:
        """Display a non-focus-stealing topmost HUD pill over the active Roblox window."""
        try:
            import ctypes

            u32 = ctypes.windll.user32
            fg_hwnd = int(u32.GetForegroundWindow() or 0)

            if self._hud_after_id is not None:
                try:
                    self.root.after_cancel(self._hud_after_id)
                except Exception:
                    pass
                self._hud_after_id = None
            if self._hud_win is not None:
                try:
                    self._hud_win.destroy()
                except Exception:
                    pass
                self._hud_win = None

            accent_map = {
                "ok": "#22C55E",
                "warn": "#F59E0B",
                "err": "#EF4444",
                "hop": "#8B5CF6",
                "info": "#3B82F6",
            }
            accent = accent_map.get(kind, "#3B82F6")

            hud = tk.Toplevel(self.root)
            hud.withdraw()
            hud.overrideredirect(True)
            border = tk.Frame(hud, bg=accent, padx=2, pady=2)
            border.pack(fill="both", expand=True)
            hud_bg = theme.resolve(theme.SIDE)
            hud_fg = theme.resolve(theme.TEXT)
            body = tk.Frame(border, bg=hud_bg, padx=14, pady=7)
            body.pack(fill="both", expand=True)
            tk.Label(
                body,
                text=message,
                bg=hud_bg,
                fg=hud_fg,
                font=(self.font, 11, "bold"),
            ).pack()

            hud.update_idletasks()
            w = max(180, hud.winfo_reqwidth())
            h = max(34, hud.winfo_reqheight())

            x = (self.root.winfo_screenwidth() - w) // 2
            y = 56
            if fg_hwnd:
                rect = get_client_rect_screen(fg_hwnd)
                if rect.is_valid():
                    x = rect.x + max(0, (rect.width - w) // 2)
                    y = rect.y + 48

            top_hwnd = int(u32.GetParent(hud.winfo_id()) or hud.winfo_id())
            GWL_EXSTYLE = -20
            WS_EX_TOPMOST = 0x00000008
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_TOOLWINDOW = 0x00000080
            WS_EX_NOACTIVATE = 0x08000000
            SW_SHOWNOACTIVATE = 4
            SWP_NOACTIVATE = 0x0010
            SWP_SHOWWINDOW = 0x0040

            get_long = getattr(u32, "GetWindowLongPtrW", u32.GetWindowLongW)
            set_long = getattr(u32, "SetWindowLongPtrW", u32.SetWindowLongW)
            cur_ex = int(get_long(top_hwnd, GWL_EXSTYLE))
            set_long(
                top_hwnd,
                GWL_EXSTYLE,
                cur_ex | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_TOPMOST,
            )
            hud.geometry(f"{w}x{h}+{max(8, x)}+{max(8, y)}")
            u32.ShowWindow(top_hwnd, SW_SHOWNOACTIVATE)
            u32.SetWindowPos(top_hwnd, -1, max(8, x), max(8, y), w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW)

            self._hud_win = hud
            self._hud_after_id = self.root.after(max(600, int(duration_ms)), self._hide_ingame_hud)
        except Exception:
            pass

    def _hide_ingame_hud(self) -> None:
        self._hud_after_id = None
        if self._hud_win is not None:
            try:
                self._hud_win.destroy()
            except Exception:
                pass
            self._hud_win = None

    def _account_for_pid(self, pid: int) -> Account | None:
        with self._pids_lock:
            acc_id = next((aid for aid, p in self.pids.items() if p == pid), None)
        return self._find(acc_id) if acc_id else None

    def _adopt_foreground_client(
        self,
        acc: Account,
        fg_pid: int,
        log_session: dict[str, object] | None,
    ) -> None:
        """Associate an untracked foreground Roblox PID and active server info with `acc`."""
        changed_ui = False
        with self._pids_lock:
            owned_by_other = any(p == fg_pid and aid != acc.id for aid, p in self.pids.items())
            cur_pid = self.pids.get(acc.id)
            if not owned_by_other and (cur_pid is None or not launcher.is_pid_running(cur_pid)):
                self.pids[acc.id] = fg_pid
                changed_ui = True
        if changed_ui and self.status.get(acc.id) != LAUNCHING:
            self.status[acc.id] = RUNNING
            self._dirty_accounts.add(acc.id)
            self._dirty_summary = True
        if log_session:
            jid = log_session.get("job_id")
            pid_val = log_session.get("place_id")
            if jid and not self.job_ids.get(acc.id):
                self.job_ids[acc.id] = str(jid)
            if pid_val and not self.place_ids.get(acc.id):
                self.place_ids[acc.id] = str(pid_val)

    def _resolve_focused_account(
        self,
        fg_pid: int,
        log_session: dict[str, object] | None,
    ) -> Account | None:
        """Resolve which Account owns `fg_pid`, self-healing PID tracking via Roblox logs or single-client fallback."""
        acc = self._account_for_pid(fg_pid)
        if acc is not None:
            self._adopt_foreground_client(acc, fg_pid, log_session)
            return acc

        with self._pids_lock:
            tracked_pids = dict(self.pids)

        # 1. Match active Roblox Player log userId against saved accounts
        if log_session and log_session.get("user_id"):
            log_uid = log_session["user_id"]
            matched = next((a for a in self.storage.accounts if a.user_id == log_uid), None)
            if matched is not None:
                self._adopt_foreground_client(matched, fg_pid, log_session)
                return matched

        # 2. Single running account when only 1 Roblox game process is alive
        running_accs = [a for a in self.storage.accounts if self.status.get(a.id) == RUNNING]
        if len(running_accs) == 1 and len(launcher.get_player_pids()) <= 1:
            self._adopt_foreground_client(running_accs[0], fg_pid, log_session)
            return running_accs[0]

        # 3. Single checked/selected account not currently tracked under another live PID
        selected = self._selected_accounts()
        if len(selected) == 1:
            sel_pid = tracked_pids.get(selected[0].id)
            if sel_pid is None or not launcher.is_pid_running(sel_pid):
                self._adopt_foreground_client(selected[0], fg_pid, log_session)
                return selected[0]

        # 4. Single configured account in total
        if len(self.storage.accounts) == 1:
            self._adopt_foreground_client(self.storage.accounts[0], fg_pid, log_session)
            return self.storage.accounts[0]

        return None

    def _hotkey_hop(self, action_id: str, phase: str) -> None:
        b = self.storage.hotkeys.get(action_id)
        if not b.enabled or not b.key or action_id in self._hotkey_conflicts:
            return

        fg_pid = get_foreground_roblox_pid()
        if fg_pid is None:
            return

        verb = "hop" if action_id == "hop_server" else "rejoin"
        adef = HOTKEY_ACTION_MAP[action_id]
        key_lbl = display_binding(b.key)

        if phase == "armed":
            msg = f"⇄ Press {key_lbl} again to {verb}"
            self.show_toast(msg, kind="info", duration_ms=1500)
            self.show_ingame_hud(msg, kind="hop", duration_ms=1400)
            return

        cooldown = float(b.options.get("cooldown_sec", 4.0))
        now = time.monotonic()
        last_at = self._last_hop_hotkey_at.get(action_id)
        if last_at is not None and (now - last_at) < cooldown:
            rem = int(math.ceil(cooldown - (now - last_at)))
            msg = f"{adef.label} cooldown ({rem}s remaining)"
            self.show_toast(msg, kind="warn")
            self.show_ingame_hud(f"⏳ {msg}", kind="warn", duration_ms=1800)
            return

        if self.busy:
            msg = "Busy — launch or hop already in progress."
            self.show_toast(msg, kind="warn")
            self.show_ingame_hud(f"⏳ {msg}", kind="warn", duration_ms=2000)
            return

        if not self.storage.accounts:
            msg = "Add an account in Manager first."
            self.show_toast(msg, kind="warn")
            self.show_ingame_hud(f"⚠ {msg}", kind="warn", duration_ms=2400)
            return

        log_session = launcher.detect_latest_roblox_session()
        target_mode = str(b.options.get("target", "focused"))

        if target_mode == "focused":
            acc = self._resolve_focused_account(fg_pid, log_session)
            if acc is None:
                msg = "Could not match this Roblox window to an account. Select an account first."
                self.show_toast(msg, kind="warn")
                self.show_ingame_hud(f"⚠ {msg}", kind="warn", duration_ms=2800)
                self._append_log(
                    f"[Hotkey] {adef.label} ignored: foreground Roblox PID {fg_pid} could not be matched to an account."
                )
                return
            accs = [acc]
        else:
            accs = self._target_accounts()
            if not accs:
                msg = "Add an account first."
                self.show_toast(msg, kind="warn")
                self.show_ingame_hud(f"⚠ {msg}", kind="warn", duration_ms=2200)
                return
            if len(accs) == 1:
                self._adopt_foreground_client(accs[0], fg_pid, log_session)

        # Ensure a valid Place ID is set without popping a modal messagebox behind Roblox
        place_id = launcher.parse_place_id(self.place_var.get())
        if not place_id:
            place_id = (
                self.place_ids.get(accs[0].id)
                or (str(log_session["place_id"]) if log_session and log_session.get("place_id") else "")
                or launcher.parse_place_id(self.storage.active_place_id or "")
                or (self.storage.saved_games[0].place_id if self.storage.saved_games else "")
                or (self.storage.recent_places[0] if self.storage.recent_places else "")
            )
            if place_id:
                self.place_var.set(place_id)
        if not place_id:
            msg = "No game selected — select a game in Manager first."
            self.show_toast(msg, kind="warn")
            self.show_ingame_hud(f"⚠ {msg}", kind="warn", duration_ms=2600)
            return

        with self._pids_lock:
            running_count = len(self.pids)
        if self.farm.is_running():
            farm_pid = self.farm.get_target_pid()
            if target_mode != "focused" or farm_pid is None or farm_pid == fg_pid or running_count <= 1:
                self.farm.stop()
                self._append_log(f"[Hotkey] Stopped farm before {verb}.")

        self._last_hop_hotkey_at[action_id] = now
        self._start_launch(accs, action=verb)

        if len(accs) == 1:
            acc_name = accs[0].label or accs[0].username or accs[0].id
            msg = (
                f"Hopping {acc_name} to a new server…"
                if verb == "hop"
                else f"Rejoining {acc_name}…"
            )
        else:
            msg = (
                f"Hopping {len(accs)} account(s) to a new server…"
                if verb == "hop"
                else f"Rejoining {len(accs)} account(s)…"
            )
        self.show_toast(msg, kind="info")
        self.show_ingame_hud(f"⇄ {msg}", kind="hop", duration_ms=3200)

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

    # ---------- theme ----------
    def _restart_app(self) -> None:
        """Cleanly release mutex/farm and relaunch the application (frozen or source mode)."""
        def _relaunch() -> None:
            try:
                flags = getattr(subprocess, "DETACHED_PROCESS", 0)
                if getattr(sys, "frozen", False):
                    cmd = [sys.executable]
                else:
                    main_py = Path(__file__).resolve().parent / "main.py"
                    cmd = [sys.executable, str(main_py)]
                subprocess.Popen(cmd, creationflags=flags, close_fds=True)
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

    def _style_log_tags(self):
        self.full_log_box.tag_configure("time", foreground=theme.resolve(theme.TIME_TEXT))
        self.full_log_box.tag_configure("ok", foreground=theme.GREEN)
        self.full_log_box.tag_configure("warn", foreground=theme.AMBER)
        self.full_log_box.tag_configure("err", foreground=theme.RED)
        self.full_log_box.tag_configure("info", foreground=theme.resolve(theme.TEXT_DIM))

    # ---------- toast notifications (Idea #9) ----------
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

    # ---------- game preview & saved games ----------
    def _game_display_name(self, place_id: str) -> str:
        if not place_id:
            return ""
        saved = next((g for g in self.storage.saved_games if g.place_id == place_id), None)
        if saved and saved.name and not saved.name.startswith("Place "):
            return saved.name
        cached = self._game_cache.get(place_id)
        if cached and cached.get("name"):
            return cached["name"]
        if saved and saved.name:
            return saved.name
        return f"Place {place_id}"

    def _fetch_missing_game_names(self):
        for g in self.storage.saved_games:
            if g.place_id not in self._game_cache and g.name == f"Place {g.place_id}":
                threading.Thread(
                    target=self._game_preview_worker, args=(g.place_id,), daemon=True
                ).start()

    def _schedule_game_preview(self, immediate: bool = False):
        if self._preview_after_id is not None:
            try:
                self.root.after_cancel(self._preview_after_id)
            except Exception:
                pass
            self._preview_after_id = None
        delay = 50 if immediate else 450
        self._preview_after_id = self.root.after(delay, self._trigger_game_preview)

    def _trigger_game_preview(self):
        self._preview_after_id = None
        place_id = launcher.parse_place_id(self.place_var.get())
        if not place_id:
            self._last_preview_place = ""
            self._game_icon_img = theme.make_game_icon(None, size=48)
            self.game_icon_lbl.configure(image=self._game_icon_img)
            self.game_name_lbl.configure(text="No game selected")
            self.game_meta_lbl.configure(text="Add a game in Settings to get started")
            return
        self.game_name_lbl.configure(text=self._game_display_name(place_id))
        if place_id == self._last_preview_place and place_id in self._game_cache:
            self._apply_game_info(self._game_cache[place_id])
            return
        self._last_preview_place = place_id
        if place_id in self._game_cache:
            self._apply_game_info(self._game_cache[place_id])
            return
        self.game_meta_lbl.configure(text="Loading game info…")
        threading.Thread(target=self._game_preview_worker, args=(place_id,), daemon=True).start()

    def _game_preview_worker(self, place_id: str):
        info = roblox_api.get_game_info(place_id)
        self.post("game_info", place_id, info)

    def _apply_game_info(self, info: dict):
        self._game_icon_img = theme.make_game_icon(info.get("icon_bytes"), size=48)
        self.game_icon_lbl.configure(image=self._game_icon_img)
        pid = info["place_id"]
        saved = next((g for g in self.storage.saved_games if g.place_id == pid), None)
        display_name = (
            saved.name
            if (saved and saved.name and not saved.name.startswith("Place "))
            else info["name"]
        )
        self.game_name_lbl.configure(text=display_name)
        parts: list[str] = []
        playing = info.get("playing", 0)
        if playing:
            parts.append(f"{_format_count(playing)} playing")
        if info.get("like_pct") is not None:
            parts.append(f"{info['like_pct']}% liked")
        self.game_meta_lbl.configure(text=" · ".join(parts) if parts else "Ready to launch")

    def select_game(self, place_id: str):
        self.storage.active_place_id = place_id
        try:
            self.storage.save()
        except Exception:
            pass
        theme.set_cfg(self.game_name_lbl, text=self._game_display_name(place_id) or "No game selected")
        self.place_var.set(place_id)
        if self._active_nav == "settings":
            self._refresh_games_settings()
        else:
            self._dirty_games = True

    def _build_game_row(self, game: SavedGame) -> dict:
        row = ctk.CTkFrame(
            self.games_list_frame,
            fg_color="transparent",
            corner_radius=8,
        )

        left = ctk.CTkFrame(row, fg_color="transparent")
        left.pack(side="left", fill="x", expand=True, padx=12, pady=8)
        name_lbl = ctk.CTkLabel(
            left, text=game.name, font=(self.font, 13, "bold"), text_color=theme.TEXT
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
        _Tooltip(del_b, "Remove game", self.font)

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
        _Tooltip(edit_b, "Edit game", self.font)

        active_pill = ctk.CTkFrame(right, fg_color=theme.CHIP_RUN_BG, corner_radius=999)
        ctk.CTkLabel(
            active_pill, text="●  Active", font=(self.font, 11, "bold"), text_color=theme.CHIP_RUN_FG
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
            font=(self.font, 12, "bold"),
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
        use_btn.configure(command=lambda r=refs: self.select_game(r["game"].place_id))
        edit_b.configure(command=lambda r=refs: self.edit_game(r["game"]))
        del_b.configure(command=lambda r=refs: self.remove_game(r["game"]))
        self._games_row_widgets[game.place_id] = refs
        return refs

    def _refresh_games_settings(self):
        if not hasattr(self, "games_list_frame"):
            return
        self._dirty_games = False

        valid_pids = {g.place_id for g in self.storage.saved_games}
        for pid in [k for k in list(self._games_row_widgets.keys()) if k not in valid_pids]:
            refs = self._games_row_widgets.pop(pid, None)
            if refs is not None:
                try:
                    refs["row"].destroy()
                except Exception:
                    pass

        if not self.storage.saved_games:
            for refs in self._games_row_widgets.values():
                refs["row"].pack_forget()
            self._games_visible_order = []
            if self._games_empty_lbl is None:
                self._games_empty_lbl = ctk.CTkLabel(
                    self.games_list_frame,
                    text="No games configured yet — click '+ Add game' to add your first game.",
                    font=(self.font, 12),
                    text_color=theme.TEXT_DIM,
                )
            self._games_empty_lbl.pack(anchor="w", padx=8, pady=12)
            return

        if self._games_empty_lbl is not None:
            self._games_empty_lbl.pack_forget()

        new_order = [g.place_id for g in self.storage.saved_games]
        order_changed = new_order != self._games_visible_order
        for g in self.storage.saved_games:
            if g.place_id not in self._games_row_widgets:
                self._build_game_row(g)
                order_changed = True

        if order_changed:
            for refs in self._games_row_widgets.values():
                refs["row"].pack_forget()
            for pid in new_order:
                self._games_row_widgets[pid]["row"].pack(fill="x", pady=2)
            self._games_visible_order = new_order

        active_pid = self.place_var.get().strip()
        for g in self.storage.saved_games:
            refs = self._games_row_widgets[g.place_id]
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
        dlg = GameDialog(self.root, self.font)
        if not dlg.result:
            return
        name, place_id = dlg.result
        existing = next((g for g in self.storage.saved_games if g.place_id == place_id), None)
        if existing:
            if name:
                existing.name = name
            game = existing
        else:
            cached = self._game_cache.get(place_id)
            resolved_name = name or (cached["name"] if cached else f"Place {place_id}")
            game = SavedGame(name=resolved_name, place_id=place_id)
            self.storage.saved_games.insert(0, game)
        self.storage.active_place_id = place_id
        self.storage.save()
        self.place_var.set(place_id)
        self._refresh_games_settings()
        self.log(f"Added game '{game.name}' (Place {place_id}).")
        self.show_toast(f"Switched to {game.name}", kind="ok")

    def edit_game(self, game: SavedGame):
        dlg = GameDialog(self.root, self.font, game=game)
        if not dlg.result:
            return
        name, place_id = dlg.result
        was_active = self.place_var.get().strip() == game.place_id
        game.place_id = place_id
        game.name = name or f"Place {place_id}"
        if was_active:
            self.storage.active_place_id = place_id
        self.storage.save()
        if was_active:
            self.place_var.set(place_id)
            self._schedule_game_preview(immediate=True)
        self._refresh_games_settings()
        self.show_toast(f"Updated game '{game.name}'", kind="ok")

    def remove_game(self, game: SavedGame):
        if not messagebox.askyesno("Remove Game", f"Remove '{game.name}'?", parent=self.root):
            return
        was_active = self.place_var.get().strip() == game.place_id
        if game in self.storage.saved_games:
            self.storage.saved_games.remove(game)
        if was_active:
            next_pid = self.storage.saved_games[0].place_id if self.storage.saved_games else ""
            self.storage.active_place_id = next_pid
            self.place_var.set(next_pid)
        self.storage.save()
        self._refresh_games_settings()
        self.log(f"Removed game '{game.name}'.")

    # ---------- avatars ----------
    def _fetch_missing_avatars(self):
        for acc in self.storage.accounts:
            if acc.user_id and acc.user_id not in self._avatar_bytes and acc.user_id not in self._avatar_fetching:
                self._avatar_fetching.add(acc.user_id)
                threading.Thread(
                    target=self._avatar_worker, args=(acc.user_id,), daemon=True
                ).start()

    def _avatar_worker(self, user_id: int):
        data = roblox_api.get_avatar_headshot(user_id)
        self.post("avatar", user_id, data)

    def _get_avatar_image(self, acc: Account) -> ctk.CTkImage:
        uid = acc.user_id
        raw = self._avatar_bytes.get(uid) if uid else None
        cache_key = f"{acc.id}:{bool(raw)}:{acc.label[:1]}"
        if cache_key not in self._avatar_imgs:
            self._avatar_imgs[cache_key] = theme.make_avatar_image(
                raw, acc.label, theme.avatar_color(acc.id), size=36, seed=acc.id
            )
        return self._avatar_imgs[cache_key]

    # ---------- dropdown menus ----------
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

    def _show_game_picker_menu(self):
        items: list[dict] = [{"kind": "header", "label": "SELECT GAME"}]
        active_pid = self.place_var.get().strip()
        if not self.storage.saved_games:
            items.append({"label": "No games added yet", "disabled": True})
        else:
            for g in self.storage.saved_games:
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
                "command": self.add_game,
            }
        )
        items.append(
            {
                "icon": "settings",
                "icon_color": theme.TEXT_DIM,
                "label": "Manage games in Settings",
                "command": lambda: self._switch_nav("settings"),
            }
        )
        self._open_menu(items, anchor=self.btn_change_game, align="left", min_width=230)

    def _show_launch_split_menu(self):
        items: list[dict] = [
            {
                "icon": "play",
                "icon_color": theme.CHIP_RUN_FG,
                "label": "Launch selected",
                "disabled": self.busy,
                "command": self.launch_selected,
            },
        ]
        if self.storage.saved_servers:
            items.append({"kind": "sep"})
            items.append({"kind": "header", "label": "JOIN SAVED SERVER"})
            for srv in self.storage.saved_servers[:6]:
                items.append(
                    {
                        "icon": "star",
                        "icon_color": theme.CHIP_LCH_FG,
                        "label": f"{srv.name}  ({srv.job_id[:8]})",
                        "disabled": self.busy,
                        "command": lambda s=srv: self.join_saved_server(s),
                    }
                )
        items.append({"kind": "sep"})
        items.append(
            {
                "icon": "close",
                "label": "Close all clients",
                "danger": True,
                "command": self.close_all,
            }
        )
        self._open_menu(items, anchor=self.btn_launch_menu, align="right", min_width=220)

    def _show_account_overflow_menu(self, acc: Account, anchor_widget: tk.Widget):
        is_running = self.status.get(acc.id) == RUNNING
        items: list[dict] = []
        if is_running:
            items.append(
                {
                    "icon": "star",
                    "icon_color": theme.CHIP_LCH_FG,
                    "label": "Save current server",
                    "command": lambda: self.save_current_server(acc),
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
                    "disabled": self.busy,
                    "command": lambda: self._start_launch([acc], "hop"),
                }
            )
            items.append(
                {
                    "icon": "rejoin",
                    "icon_color": theme.CYAN_FG,
                    "label": "Rejoin last server",
                    "disabled": self.busy,
                    "command": lambda: self._start_launch([acc], "rejoin"),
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
                "disabled": self.busy,
                "command": lambda: self.edit_account(acc),
            }
        )
        items.append(
            {
                "icon": "trash",
                "label": "Remove account",
                "danger": True,
                "disabled": self.busy,
                "command": lambda: self.remove_accounts([acc]),
            }
        )
        self._open_menu(items, anchor=anchor_widget, align="right", min_width=196)

    # ---------- accounts list rendering (Ideas #5 & #6) ----------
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
        q = self.search_entry.get().strip().lower() if hasattr(self, "search_entry") else ""
        if q == self._last_accounts_query:
            if self._accounts_search_after_id is not None:
                try:
                    self.root.after_cancel(self._accounts_search_after_id)
                except Exception:
                    pass
                self._accounts_search_after_id = None
            return
        if self._accounts_search_after_id is not None:
            try:
                self.root.after_cancel(self._accounts_search_after_id)
            except Exception:
                pass
        self._accounts_search_after_id = self.root.after(150, self._apply_accounts_search)

    def _apply_accounts_search(self):
        self._accounts_search_after_id = None
        q = self.search_entry.get().strip().lower() if hasattr(self, "search_entry") else ""
        if q == self._last_accounts_query:
            return
        self._last_accounts_query = q
        self._refresh_accounts()

    def _on_friends_search_key(self, _event=None):
        q = self.friends_search_var.get().strip().lower() if hasattr(self, "friends_search_var") else ""
        if q == self._last_friends_query:
            if self._friends_search_after_id is not None:
                try:
                    self.root.after_cancel(self._friends_search_after_id)
                except Exception:
                    pass
                self._friends_search_after_id = None
            return
        if self._friends_search_after_id is not None:
            try:
                self.root.after_cancel(self._friends_search_after_id)
            except Exception:
                pass
        self._friends_search_after_id = self.root.after(150, self._apply_friends_search)

    def _apply_friends_search(self):
        self._friends_search_after_id = None
        q = self.friends_search_var.get().strip().lower() if hasattr(self, "friends_search_var") else ""
        if q == self._last_friends_query:
            return
        self._last_friends_query = q
        self._refresh_friends_view()

    def _toggle_select_all(self):
        if self.select_all_var.get():
            self.selected_ids = {a.id for a in self._filtered_accounts()}
        else:
            self.selected_ids.clear()
        for acc_id, refs in self._row_widgets.items():
            want = acc_id in self.selected_ids
            var = refs["sel_var"]
            if bool(var.get()) != want:
                var.set(want)
        self._update_friends_target_hint()

    def _toggle_row_select(self, acc_id: str, var: tk.BooleanVar):
        if var.get():
            self.selected_ids.add(acc_id)
        else:
            self.selected_ids.discard(acc_id)
        filtered = self._filtered_accounts()
        want_all = bool(filtered) and all(a.id in self.selected_ids for a in filtered)
        if bool(self.select_all_var.get()) != want_all:
            self.select_all_var.set(want_all)
        self._update_friends_target_hint()

    def _filtered_accounts(self) -> list[Account]:
        q = self.search_entry.get().strip().lower() if hasattr(self, "search_entry") else ""
        if not q:
            return list(self.storage.accounts)
        return [
            a for a in self.storage.accounts
            if q in a.label.lower() or q in (a.username or "").lower()
        ]

    def _refresh_accounts(self):
        t0 = time.perf_counter() if _PROFILE_ENABLED else 0.0
        # Prune stale selection IDs and destroy removed account rows only
        valid_ids = {a.id for a in self.storage.accounts}
        self.selected_ids &= valid_ids

        removed_ids = [aid for aid in list(self._row_widgets.keys()) if aid not in valid_ids]
        for aid in removed_ids:
            refs = self._row_widgets.pop(aid, None)
            if refs is not None:
                try:
                    refs["wrapper"].destroy()
                except Exception:
                    pass
        if removed_ids:
            self._accounts_visible_order = [
                aid for aid in self._accounts_visible_order if aid in valid_ids
            ]

        filtered = self._filtered_accounts()
        new_order = [a.id for a in filtered]

        if not filtered:
            for aid in self._accounts_visible_order:
                refs = self._row_widgets.get(aid)
                if refs is not None:
                    refs["wrapper"].grid_remove()
                    refs["grid_row"] = None
            self._accounts_visible_order = []
            msg = (
                "No accounts match your search."
                if self.storage.accounts
                else "No accounts yet — click '+ Add account' to get started."
            )
            if self._accounts_empty_lbl is None:
                self._accounts_empty_lbl = ctk.CTkLabel(
                    self.accounts_scroll,
                    text=msg,
                    font=(self.font, 13),
                    text_color=theme.TEXT_DIM,
                )
            else:
                theme.set_cfg(self._accounts_empty_lbl, text=msg)
            self._accounts_empty_lbl.grid(row=0, column=0, pady=36)
        else:
            if self._accounts_empty_lbl is not None:
                self._accounts_empty_lbl.grid_remove()

            for acc in filtered:
                if acc.id not in self._row_widgets:
                    self._build_account_row(acc)

            order_changed = new_order != self._accounts_visible_order
            if order_changed:
                new_set = set(new_order)
                for old_id in self._accounts_visible_order:
                    if old_id not in new_set:
                        refs = self._row_widgets.get(old_id)
                        if refs is not None:
                            refs["wrapper"].grid_remove()
                            refs["grid_row"] = None

                last_idx = len(filtered) - 1
                for idx, acc in enumerate(filtered):
                    refs = self._row_widgets[acc.id]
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
                self._accounts_visible_order = new_order

            for acc in filtered:
                self._update_account_row(acc)

        want_all = bool(filtered) and all(a.id in self.selected_ids for a in filtered)
        if bool(self.select_all_var.get()) != want_all:
            self.select_all_var.set(want_all)
        self._update_summary()
        _profile_log("_refresh_accounts", t0)

    def _update_account_row_by_id(self, acc_id: str, update_summary: bool = True) -> None:
        acc = self._find(acc_id)
        if acc is None:
            return
        if acc_id not in self._row_widgets:
            self._refresh_accounts()
            return
        self._update_account_row(acc)
        if update_summary:
            self._update_summary()

    def _row_action(self, acc_id: str, action: str, anchor: tk.Widget | None = None) -> None:
        acc = self._find(acc_id)
        if acc is None:
            return
        if action == "hop":
            self._start_launch([acc], "hop")
        elif action == "rejoin":
            self._start_launch([acc], "rejoin")
        elif action == "close":
            self._close_single_account(acc)
        elif action == "launch":
            self._start_launch([acc], "launch")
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
        wrapper = ctk.CTkFrame(self.accounts_scroll, fg_color="transparent", corner_radius=0)
        wrapper.grid_columnconfigure(0, weight=1)

        row = ctk.CTkFrame(wrapper, fg_color="transparent", corner_radius=8)
        row.grid(row=0, column=0, sticky="ew", padx=6, pady=2)
        self._apply_table_cols(row)

        # Col 0: Checkbox
        sel_var = tk.BooleanVar(value=(acc.id in self.selected_ids))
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
            txt, text="", height=18, font=(self.font, 13, "bold"), text_color=theme.TEXT, anchor="w"
        )
        name_lbl.pack(anchor="w")
        sub_lbl = ctk.CTkLabel(
            txt, text="", height=16, font=(self.font, 12), text_color=theme.TEXT_DIM, anchor="w"
        )
        sub_lbl.pack(anchor="w")

        # Col 2: Server
        srv_lbl = ctk.CTkLabel(row, text="—", font=(self.font, 12), text_color=theme.TEXT_DIM, anchor="w")
        srv_lbl.grid(row=0, column=2, sticky="w", padx=4)

        # Col 3: Session time
        sess_lbl = ctk.CTkLabel(
            row, text="—", font=(self.font, 12), text_color=theme.TEXT_DIM, anchor="w"
        )
        sess_lbl.grid(row=0, column=3, sticky="w", padx=4)

        # Col 4: Status pill chip
        chip = ctk.CTkFrame(row, fg_color=theme.CHIP_IDL_BG, corner_radius=999)
        chip.grid(row=0, column=4, sticky="w", padx=4)
        chip_lbl = ctk.CTkLabel(
            chip, text=IDLE, font=(self.font, 12, "bold"), text_color=theme.CHIP_IDL_FG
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
        _Tooltip(more_btn, "More actions", self.font)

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
            _Tooltip(b, tip, self.font)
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
        self._row_widgets[acc.id] = refs
        return refs

    def _update_account_row(self, acc: Account) -> None:
        refs = self._row_widgets.get(acc.id)
        if refs is None:
            return

        status = self.status.get(acc.id, IDLE)
        is_running = status == RUNNING

        want_sel = acc.id in self.selected_ids
        if bool(refs["sel_var"].get()) != want_sel:
            refs["sel_var"].set(want_sel)

        av_img = self._get_avatar_image(acc)
        theme.set_cfg(refs["av_lbl"], image=av_img)
        theme.set_cfg(refs["name_lbl"], text=acc.label)
        sub = f"@{acc.username}" if acc.username else acc.masked_cookie
        theme.set_cfg(refs["sub_lbl"], text=sub)

        jid = self.job_ids.get(acc.id)
        cnt = self.server_counts.get(acc.id)
        if jid:
            srv_text = f"{jid[:8]} · {cnt}" if cnt else jid[:8]
            srv_font = ("Consolas", 11)
            srv_color = theme.TEXT
        elif is_running:
            srv_text = "Auto"
            srv_font = (self.font, 12)
            srv_color = theme.TEXT_DIM
        else:
            srv_text = "—"
            srv_font = (self.font, 12)
            srv_color = theme.TEXT_DIM
        theme.set_cfg(refs["srv_lbl"], text=srv_text, font=srv_font, text_color=srv_color)

        started = self.started_at.get(acc.id)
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

        if refs["busy"] != self.busy:
            busy_state = "disabled" if self.busy else "normal"
            group = refs["busy_btns_running"] if is_running else refs["busy_btns_idle"]
            for btn, icon_name, normal_color in group:
                img_color = theme.TEXT_DIM if self.busy else normal_color
                theme.set_cfg(
                    btn,
                    state=busy_state,
                    image=theme.make_icon(icon_name, img_color, size=15),
                )
            refs["busy"] = self.busy

    def _tick_sessions(self):
        if not self.root.winfo_exists():
            return
        now = time.time()
        for acc_id, refs in list(self._row_widgets.items()):
            started = self.started_at.get(acc_id)
            if self.status.get(acc_id) == RUNNING and started:
                try:
                    theme.set_cfg(refs["sess_lbl"], text=_format_duration(now - started))
                except Exception:
                    pass
        self.root.after(30_000, self._tick_sessions)

    # ---------- event countdown timer ----------
    def _build_event_timer_card(self):
        card = ctk.CTkFrame(
            self.sidebar,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        card.pack(side="bottom", fill="x", padx=12, pady=(0, 0))

        head = ctk.CTkFrame(card, fg_color="transparent")
        head.pack(fill="x", padx=12, pady=(17 if theme.is_xmas() else 10, 0))
        ctk.CTkLabel(
            head,
            text=" All eggs reset",
            image=theme.make_icon("clock", theme.XMAS_ICE_FG if theme.is_xmas() else theme.BLUE_FG, size=14),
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
        if theme.is_xmas():
            ctk.CTkLabel(
                time_row,
                text="",
                image=theme_xmas.make_snowflake_icon(18, theme.XMAS_ICE_FG),
                fg_color="transparent",
            ).pack(side="right")

        if theme.is_xmas():
            self._xmas_event_bar_w = 164
            self._xmas_event_bar = ctk.CTkLabel(
                card,
                text="",
                height=10,
                fg_color="transparent",
                image=theme_xmas.make_candy_cane_bar(
                    self._xmas_event_bar_w,
                    10,
                    0.0,
                    track_color=theme.resolve(theme.CARD_2),
                    bg_color=theme.resolve(theme.CARD),
                ),
            )
            self._xmas_event_bar.pack(fill="x", padx=12, pady=(4, 12))
            self.event_progress = None

            def _sync_event_bar_w(ev=None) -> None:
                try:
                    scale = ctk.ScalingTracker.get_widget_scaling(card) or 1.0
                    cw = int(round((getattr(ev, "width", 0) or card.winfo_width()) / scale))
                except Exception:
                    return
                inner_w = max(80, cw - 26)
                if cw < 60 or abs(inner_w - self._xmas_event_bar_w) < 2:
                    return
                self._xmas_event_bar_w = inner_w
                self._xmas_event_pct = -1  # force redraw at exact width
                period = max(10, int(self.storage.event_period or 300))
                rem = self._event_remaining()
                frac_now = max(0.0, min(1.0, 1.0 - (rem / period)))
                bar_img = theme_xmas.make_candy_cane_bar(
                    self._xmas_event_bar_w,
                    10,
                    frac_now,
                    track_color=theme.resolve(theme.CARD_2),
                    bg_color=theme.resolve(theme.CARD),
                )
                theme.set_cfg(self._xmas_event_bar, width=self._xmas_event_bar_w, image=bar_img)

            card.bind("<Configure>", _sync_event_bar_w, add="+")
            self.root.after_idle(_sync_event_bar_w)
            card_bg = theme.resolve(theme.CARD)
            side_bg = theme.resolve(theme.SIDE)
            bdr_col = theme.resolve(theme.BORDER)
            cap_e_l = ctk.CTkLabel(
                card,
                text="",
                width=74,
                height=15,
                fg_color="transparent",
                image=theme_xmas.make_snow_cap(
                    74,
                    15,
                    corner="tl",
                    bg_color=card_bg,
                    outer_bg=side_bg,
                    border_color=bdr_col,
                    radius=12,
                ),
            )
            cap_e_l.place(relx=0.0, rely=0.0, anchor="nw", x=0, y=0)
            cap_e_r = ctk.CTkLabel(
                card,
                text="",
                width=60,
                height=14,
                fg_color="transparent",
                image=theme_xmas.make_snow_cap(
                    60,
                    14,
                    corner="tr",
                    bg_color=card_bg,
                    outer_bg=side_bg,
                    border_color=bdr_col,
                    radius=12,
                ),
            )
            cap_e_r.place(relx=1.0, rely=0.0, anchor="ne", x=0, y=0)
        else:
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
            theme.set_cfg(
                self.event_time_lbl,
                text=f"in {_format_countdown(remaining)}",
                text_color=(theme.XMAS_GOLD if theme.is_xmas() else theme.AMBER) if urgent else theme.TEXT,
            )
            if self._xmas_event_bar is not None:
                pct = int(round(frac * 100))
                if pct != self._xmas_event_pct:
                    self._xmas_event_pct = pct
                    bar_w = getattr(self, "_xmas_event_bar_w", 164)
                    bar_img = theme_xmas.make_candy_cane_bar(
                        bar_w,
                        10,
                        frac,
                        track_color=theme.resolve(theme.CARD_2),
                        bg_color=theme.resolve(theme.CARD),
                    )
                    theme.set_cfg(self._xmas_event_bar, image=bar_img)
            elif self.event_progress is not None:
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
            try:
                self.show_toast("Event is happening now!", kind="info")
            except Exception:
                pass
        self._event_last_remaining = remaining
        # Re-align to the next whole second.
        delay = int((1.0 - (time.time() % 1.0)) * 1000) + 15
        self.root.after(max(50, delay), self._tick_event_timer)

    def _update_summary(self):
        total = len(self.storage.accounts)
        running = sum(1 for a in self.storage.accounts if self.status.get(a.id) == RUNNING)
        theme.set_cfg(self.summary_running_lbl, text=f"{running} of {total} clients running")
        theme.set_progress(self.summary_progress, (running / total) if total > 0 else 0.0)
        if "accounts" in self._nav_badges:
            theme.set_cfg(self._nav_badges["accounts"], text=str(total))
        if "friends" in self._nav_badges:
            ingame = sum(1 for f in self._friends_list if f.get("presence_type") == 2)
            theme.set_cfg(self._nav_badges["friends"], text=str(ingame))
        if "saved" in self._nav_badges:
            theme.set_cfg(self._nav_badges["saved"], text=str(len(self.storage.saved_servers)))
        self._update_friends_target_hint()

    # ---------- join friends view ----------
    def _friends_account_display(self, acc: Account) -> str:
        return f"{acc.label} (@{acc.username})" if acc.username else acc.label

    def _sync_friends_account_menu(self):
        if not hasattr(self, "friends_acc_menu"):
            return
        if not self.storage.accounts:
            self._friends_acc_map = {}
            self._friends_account_id = None
            self.friends_acc_menu.configure(values=["No accounts"], state="disabled")
            self.friends_acc_var.set("No accounts")
            return

        new_map: dict[str, str] = {}
        values: list[str] = []
        selected_display: str | None = None
        for idx, acc in enumerate(self.storage.accounts):
            base = self._friends_account_display(acc)
            disp = base if base not in new_map else f"{base} #{idx + 1}"
            new_map[disp] = acc.id
            values.append(disp)
            if acc.id == self._friends_account_id:
                selected_display = disp

        self._friends_acc_map = new_map
        if selected_display is None:
            selected_display = values[0]
            self._friends_account_id = new_map[selected_display]
        self.friends_acc_menu.configure(values=values, state="normal")
        self.friends_acc_var.set(selected_display)

    def _update_friends_target_hint(self):
        if not hasattr(self, "friends_target_lbl"):
            return
        if not self.storage.accounts:
            theme.set_cfg(self.friends_target_lbl, text="")
            return
        sel = self._selected_accounts()
        if sel:
            hint = f"Joining with: {len(sel)} selected account(s)"
        else:
            running = [a for a in self.storage.accounts if self.status.get(a.id) == RUNNING]
            if running:
                hint = f"Joining with: {len(running)} running account(s)"
            else:
                hint = f"Joining with: all {len(self.storage.accounts)} account(s)"
        theme.set_cfg(self.friends_target_lbl, text=hint)

    def _on_friends_account_changed(self, choice: str):
        acc_id = self._friends_acc_map.get(choice)
        if acc_id and acc_id != self._friends_account_id:
            self._friends_account_id = acc_id
            self.refresh_friends()

    def refresh_friends(self):
        if self._friends_loading:
            return
        if not self.storage.accounts:
            self._friends_list = []
            self._friends_error = None
            self._refresh_friends_view()
            return
        self._sync_friends_account_menu()
        acc = self._find(self._friends_account_id) if self._friends_account_id else self.storage.accounts[0]
        if not acc:
            return
        self._friends_account_id = acc.id
        self._friends_loading = True
        self._friends_loaded_once = True
        self._friends_error = None
        self._friends_req_id += 1
        req_id = self._friends_req_id
        self.btn_refresh_friends.configure(state="disabled", text=" Loading…")
        self._refresh_friends_view()
        threading.Thread(target=self._friends_worker, args=(req_id, acc), daemon=True).start()

    def _friends_worker(self, req_id: int, acc: Account):
        try:
            cookie = acc.cookie
            resolved_uid, friends = roblox_api.get_friends_with_presence(cookie, user_id=acc.user_id)
            self.post("friends_loaded", req_id, acc.id, resolved_uid, friends)
            # Fetch avatars for in-game and online friends (up to 40) in background
            to_fetch = [
                f["user_id"]
                for f in friends
                if f.get("presence_type") in (1, 2, 3) and f["user_id"] not in self._avatar_bytes
            ][:40]
            if to_fetch:
                avatars = roblox_api.get_avatar_headshots_batch(to_fetch)
                if avatars:
                    self.post("friends_avatars", avatars)
        except roblox_api.InvalidCookieError as e:
            self.post("status", acc.id, EXPIRED)
            self.post("friends_error", req_id, str(e))
            self.log(f"'{acc.label}' (Join friends): {e}", acc_id=acc.id)
        except roblox_api.RobloxApiError as e:
            self.post("friends_error", req_id, str(e))
            self.log(f"Join friends error: {e}", acc_id=acc.id)
        except Exception as e:
            self.post("friends_error", req_id, f"Could not load friends: {e}")
            self.log(f"Join friends error: {e.__class__.__name__}: {e}", acc_id=acc.id)

    def _show_friends_empty(self, text: str, text_color=None, wraplength: int = 0) -> None:
        for fid in self._friends_visible_order:
            refs = self._friends_row_widgets.get(fid)
            if refs is not None:
                refs["card"].grid_remove()
                refs["grid_row"] = None
        self._friends_visible_order = []
        color = text_color if text_color is not None else theme.TEXT_DIM
        if self._friends_empty_lbl is None:
            self._friends_empty_lbl = ctk.CTkLabel(
                self.friends_scroll,
                text=text,
                font=(self.font, 13),
                text_color=color,
                wraplength=wraplength,
            )
        else:
            theme.set_cfg(
                self._friends_empty_lbl,
                text=text,
                text_color=color,
                wraplength=wraplength,
            )
        self._friends_empty_lbl.grid(row=0, column=0, pady=36)

    def _build_friend_row(self, friend: dict) -> dict:
        fid = friend["user_id"]
        card = ctk.CTkFrame(
            self.friends_scroll,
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
            name_row, text="", font=(self.font, 13, "bold"), text_color=theme.TEXT
        )
        dname_lbl.pack(side="left")
        uname_lbl = ctk.CTkLabel(
            name_row, text="", font=(self.font, 12), text_color=theme.TEXT_DIM
        )

        meta_row = ctk.CTkFrame(info, fg_color="transparent")
        meta_row.pack(anchor="w", pady=(2, 0))
        chip = ctk.CTkFrame(meta_row, fg_color=theme.CHIP_IDL_BG, corner_radius=999)
        chip.pack(side="left", padx=(0, 8))
        chip_lbl = ctk.CTkLabel(
            chip, text="Offline", font=(self.font, 11, "bold"), text_color=theme.CHIP_IDL_FG
        )
        chip_lbl.pack(padx=8, pady=1)

        loc_lbl = ctk.CTkLabel(
            meta_row, text="", font=(self.font, 12), text_color=theme.TEXT_DIM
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
            font=(self.font, 12, "bold"),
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
        self._friends_row_widgets[fid] = refs
        return refs

    def _update_friend_row(self, friend: dict, busy_state: str) -> None:
        fid = friend["user_id"]
        refs = self._friends_row_widgets[fid]
        refs["friend"] = friend

        ptype = friend.get("presence_type", 0)
        dname = friend.get("display_name") or friend.get("username") or str(fid)
        uname = friend.get("username") or ""
        loc = friend.get("last_location") or "Offline"
        gid = friend.get("game_id")

        av_img = self._friends_avatar_imgs.get(fid)
        if av_img is None:
            av_img = theme.make_avatar_image(
                self._avatar_bytes.get(fid),
                dname,
                theme.avatar_color(uname or str(fid)),
                size=36,
                seed=str(fid),
            )
            self._friends_avatar_imgs[fid] = av_img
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
        if not hasattr(self, "friends_scroll"):
            return
        self._dirty_friends = False

        if not self.storage.accounts:
            self._show_friends_empty("Add an account in the Accounts tab first to see your friends.")
            self._update_summary()
            return

        if self._friends_loading:
            self._show_friends_empty("Loading friends list…")
            self._update_summary()
            return

        if self._friends_error:
            self._show_friends_empty(self._friends_error, text_color=theme.CHIP_ERR_FG, wraplength=600)
            self._update_summary()
            return

        if not self._friends_loaded_once:
            self._show_friends_empty("Click 'Refresh' to load friends currently in-game.")
            self._update_summary()
            return

        # Prune rows for users no longer in the friend list
        valid_fids = {f["user_id"] for f in self._friends_list}
        removed_fids = [fid for fid in list(self._friends_row_widgets.keys()) if fid not in valid_fids]
        for fid in removed_fids:
            refs = self._friends_row_widgets.pop(fid, None)
            if refs is not None:
                try:
                    refs["card"].destroy()
                except Exception:
                    pass
            self._friends_avatar_imgs.pop(fid, None)
        if removed_fids:
            self._friends_visible_order = [
                fid for fid in self._friends_visible_order if fid in valid_fids
            ]

        query = self.friends_search_var.get().strip().lower() if hasattr(self, "friends_search_var") else ""
        ingame_only = self.friends_ingame_only_var.get() if hasattr(self, "friends_ingame_only_var") else True

        filtered = []
        for f in self._friends_list:
            if ingame_only and f.get("presence_type") != 2:
                continue
            if query:
                hay = f"{f.get('display_name', '')} {f.get('username', '')} {f.get('last_location', '')}".lower()
                if query not in hay:
                    continue
            filtered.append(f)

        if not filtered:
            if not self._friends_list:
                empty_msg = "This account has no friends yet."
            elif ingame_only and not query:
                empty_msg = "No friends are currently in-game. Uncheck 'In-Game only' to see all friends."
            else:
                empty_msg = "No friends match your filter."
            self._show_friends_empty(empty_msg)
            self._update_summary()
            return

        if self._friends_empty_lbl is not None:
            self._friends_empty_lbl.grid_remove()

        new_order = [f["user_id"] for f in filtered]
        for friend in filtered:
            if friend["user_id"] not in self._friends_row_widgets:
                self._build_friend_row(friend)

        if new_order != self._friends_visible_order:
            new_set = set(new_order)
            for old_fid in self._friends_visible_order:
                if old_fid not in new_set:
                    refs = self._friends_row_widgets.get(old_fid)
                    if refs is not None:
                        refs["card"].grid_remove()
                        refs["grid_row"] = None
            for idx, fid in enumerate(new_order):
                refs = self._friends_row_widgets[fid]
                if refs["grid_row"] != idx:
                    refs["card"].grid(row=idx, column=0, sticky="ew", padx=6, pady=4)
                    refs["grid_row"] = idx
            self._friends_visible_order = new_order

        busy_state = "disabled" if self.busy else "normal"
        for friend in filtered:
            self._update_friend_row(friend, busy_state)

        self._update_summary()

    def join_friend(self, friend: dict):
        if not self.storage.accounts:
            messagebox.showinfo("Join Friends", "Add some accounts first.", parent=self.root)
            return
        if self.busy:
            return
        if friend.get("place_id"):
            self.place_var.set(friend["place_id"])
        self._switch_nav("accounts")
        self._start_launch(self._target_accounts(), action="join_friend", friend=friend)

    # ---------- saved servers view ----------
    @staticmethod
    def _saved_server_key(srv: SavedServer) -> str:
        return f"{srv.place_id}:{srv.job_id}"

    def _build_saved_server_row(self, srv: SavedServer) -> dict:
        key = self._saved_server_key(srv)
        card = ctk.CTkFrame(
            self.saved_scroll,
            fg_color=theme.CARD_2,
            corner_radius=10,
        )

        info = ctk.CTkFrame(card, fg_color="transparent")
        info.pack(side="left", fill="x", expand=True, padx=14, pady=10)
        name_lbl = ctk.CTkLabel(
            info, text=srv.name, font=(self.font, 13, "bold"), text_color=theme.TEXT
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
            font=(self.font, 12, "bold"),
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
        self._saved_row_widgets[key] = refs
        return refs

    def _refresh_saved_servers_view(self):
        self._dirty_saved = False
        valid_keys = {self._saved_server_key(s) for s in self.storage.saved_servers}
        removed_keys = [k for k in list(self._saved_row_widgets.keys()) if k not in valid_keys]
        for k in removed_keys:
            refs = self._saved_row_widgets.pop(k, None)
            if refs is not None:
                try:
                    refs["card"].destroy()
                except Exception:
                    pass
        if removed_keys:
            self._saved_visible_order = [
                k for k in self._saved_visible_order if k in valid_keys
            ]

        if not self.storage.saved_servers:
            for k in self._saved_visible_order:
                refs = self._saved_row_widgets.get(k)
                if refs is not None:
                    refs["card"].grid_remove()
                    refs["grid_row"] = None
            self._saved_visible_order = []
            if self._saved_empty_lbl is None:
                self._saved_empty_lbl = ctk.CTkLabel(
                    self.saved_scroll,
                    text="No saved servers yet — click 'Save Server' to bookmark a server.",
                    font=(self.font, 13),
                    text_color=theme.TEXT_DIM,
                )
            self._saved_empty_lbl.grid(row=0, column=0, pady=36)
        else:
            if self._saved_empty_lbl is not None:
                self._saved_empty_lbl.grid_remove()

            new_order = [self._saved_server_key(s) for s in self.storage.saved_servers]
            for srv in self.storage.saved_servers:
                k = self._saved_server_key(srv)
                if k not in self._saved_row_widgets:
                    self._build_saved_server_row(srv)

            if new_order != self._saved_visible_order:
                for idx, k in enumerate(new_order):
                    refs = self._saved_row_widgets[k]
                    if refs["grid_row"] != idx:
                        refs["card"].grid(row=idx, column=0, sticky="ew", padx=6, pady=4)
                        refs["grid_row"] = idx
                self._saved_visible_order = new_order

            busy_state = "disabled" if self.busy else "normal"
            for srv in self.storage.saved_servers:
                refs = self._saved_row_widgets[self._saved_server_key(srv)]
                refs["srv"] = srv
                theme.set_cfg(refs["name_lbl"], text=srv.name)
                theme.set_cfg(refs["sub_lbl"], text=f"Place {srv.place_id} · Job {srv.job_id[:12]}…")
                theme.set_cfg(refs["join_btn"], state=busy_state)

        self._update_summary()

    # ---------- thread-safe messaging ----------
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

    def _invalidate_account_avatar_cache(self, acc_id: str | None = None, user_id: int | None = None) -> list[str]:
        """Invalidate only avatar CTkImage cache entries for matching account(s), returning affected acc_ids."""
        affected: list[str] = []
        if acc_id is not None:
            affected.append(acc_id)
        if user_id is not None:
            for a in self.storage.accounts:
                if a.user_id == user_id and a.id not in affected:
                    affected.append(a.id)
        if affected:
            prefixes = tuple(f"{aid}:" for aid in affected)
            for k in [k for k in self._avatar_imgs if k.startswith(prefixes)]:
                self._avatar_imgs.pop(k, None)
        return affected

    def _update_friends_avatars(self, user_ids: list[int]) -> None:
        """Rebuild and apply avatar CTkImages only for affected friend rows."""
        by_uid = {f["user_id"]: f for f in self._friends_list}
        for uid in user_ids:
            self._friends_avatar_imgs.pop(uid, None)
            refs = self._friends_row_widgets.get(uid)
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
                self._avatar_bytes.get(uid),
                dname,
                theme.avatar_color(uname or str(uid)),
                size=36,
            )
            self._friends_avatar_imgs[uid] = av_img
            theme.set_cfg(refs["av_lbl"], image=av_img)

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
        elif kind == "farm_test":
            found, metrics = args[0], args[1]
            self._views["farm"].on_test_result(found, metrics)
        elif kind == "farm_mine_test":
            found, metrics = args[0], args[1]
            self._views["farm"].on_mine_test_result(found, metrics)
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
        self._logs.append((ts, msg, tag, acc_id))
        if len(self._logs) > 2000:
            del self._logs[:500]

        self._pending_logs.append((ts, msg, tag))
        if not self._in_drain:
            self._flush_logs()

    def _flush_logs(self):
        if not self._pending_logs:
            return
        batch = self._pending_logs
        self._pending_logs = []
        at_bottom = self.full_log_box.yview()[1] >= 0.999
        self.full_log_box.configure(state="normal")
        for ts, msg, tag in batch:
            self.full_log_box.insert("end", f"[{ts}] ", "time")
            self.full_log_box.insert("end", f"{msg}\n", tag)
        if int(self.full_log_box.index("end-1c").split(".")[0]) > 2000:
            self.full_log_box.delete("1.0", "500.0")
        if at_bottom:
            self.full_log_box.see("end")
        self.full_log_box.configure(state="disabled")

    def _clear_log(self):
        self._logs.clear()
        self._pending_logs.clear()
        self.full_log_box.configure(state="normal")
        self.full_log_box.delete("1.0", "end")
        self.full_log_box.configure(state="disabled")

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

    # ---------- account CRUD ----------
    def add_account(self):
        dlg = AccountDialog(self.root, "Add account", self.font)
        if not dlg.result:
            return
        acc: Account | None = None
        try:
            acc = Account.create(*dlg.result)
            self.storage.accounts.append(acc)
            self.status[acc.id] = IDLE
            self.storage.save()
        except Exception as e:
            if acc is not None and acc in self.storage.accounts:
                self.storage.accounts.remove(acc)
                self.status.pop(acc.id, None)
            messagebox.showerror("Add account failed", f"Could not save account:\n{e}", parent=self.root)
            self.log(f"Failed to add account: {e}")
            return
        self._refresh_accounts()
        self.log(f"Added account '{acc.label}'. Validating...")
        self.show_toast(f"Added '{acc.label}' — validating cookie…", kind="info")
        self._start_validate([acc])

    def edit_account(self, acc: Account | None = None):
        if self.busy:
            return
        if acc is None:
            accs = self._selected_accounts()
            if len(accs) != 1:
                messagebox.showinfo("Edit", "Select exactly one account to edit.", parent=self.root)
                return
            acc = accs[0]
        dlg = AccountDialog(self.root, "Edit account", self.font, acc)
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
            self.storage.save()
        except Exception as e:
            acc.label, acc._enc_cookie, acc._masked, acc.username, acc.user_id = (
                old_label, old_enc, old_masked, old_user, old_uid
            )
            messagebox.showerror("Edit account failed", f"Could not save account:\n{e}", parent=self.root)
            self.log(f"Failed to update account '{old_label}': {e}")
            return
        self._invalidate_account_avatar_cache(acc_id=acc.id)
        if self._last_accounts_query:
            self._refresh_accounts()
        else:
            self._update_account_row_by_id(acc.id)
        self.log(f"Updated account '{acc.label}'.")
        self.show_toast(f"Updated '{acc.label}'", kind="ok")
        if cookie:
            self._start_validate([acc])

    def remove_accounts(self, accs: list[Account] | None = None):
        if self.busy:
            return
        targets = accs if accs is not None else self._selected_accounts()
        if not targets:
            return
        names = ", ".join(a.label for a in targets)
        if not messagebox.askyesno("Remove", f"Remove {names}?", parent=self.root):
            return
        removed_pids: list[int] = []
        for a in targets:
            if a in self.storage.accounts:
                self.storage.accounts.remove(a)
            self.selected_ids.discard(a.id)
            self.status.pop(a.id, None)
            with self._pids_lock:
                removed_pid = self.pids.pop(a.id, None)
            if removed_pid is not None:
                removed_pids.append(removed_pid)
            self.job_ids.pop(a.id, None)
            self.server_counts.pop(a.id, None)
            self.place_ids.pop(a.id, None)
            self.started_at.pop(a.id, None)
        self.storage.save()
        self._refresh_accounts()
        for pid in removed_pids:
            self._handle_client_closed(pid)
        self.log(f"Removed: {names}")
        self.show_toast(f"Removed {names}", kind="info")

    # ---------- validation ----------
    def validate_all(self):
        if self.storage.accounts:
            self._start_validate(list(self.storage.accounts))
            self.show_toast(f"Validating {len(self.storage.accounts)} account(s)…", kind="info")

    def _start_validate(self, accs: list[Account]):
        threading.Thread(target=self._validate_worker, args=(accs,), daemon=True).start()

    def _validate_worker(self, accs: list[Account]):
        for acc in accs:
            try:
                user = roblox_api.get_authenticated_user(acc.cookie)
                self.post("username", acc.id, user.get("name", ""), user.get("id"))
                self.log(f"'{acc.label}' is valid: {user.get('name')} (id {user.get('id')})", acc_id=acc.id)
            except roblox_api.InvalidCookieError as e:
                self.post("status", acc.id, EXPIRED)
                self.log(f"'{acc.label}': {e}", acc_id=acc.id)
                self.post("toast", f"'{acc.label}': cookie expired (401)", "err")
            except roblox_api.RobloxApiError as e:
                self.post("status", acc.id, ERROR)
                self.log(f"'{acc.label}': {e}", acc_id=acc.id)
            except Exception as e:
                self.post("status", acc.id, ERROR)
                self.log(f"'{acc.label}': unexpected error: {e.__class__.__name__}: {e}", acc_id=acc.id)

    def _set_username(self, acc_id: str, name: str, user_id: int | None):
        acc = self._find(acc_id)
        if not acc:
            return
        acc.username = name
        if user_id is not None:
            try:
                acc.user_id = int(user_id)
            except (TypeError, ValueError):
                pass
        if self.status.get(acc_id) in (ERROR, EXPIRED):
            self.status[acc_id] = IDLE
        self.storage.save()
        if self._in_drain:
            if self._last_accounts_query:
                self._dirty_full_accounts = True
            else:
                self._dirty_accounts.add(acc_id)
        else:
            if self._last_accounts_query:
                self._refresh_accounts()
            else:
                self._update_account_row_by_id(acc_id)
        self._fetch_missing_avatars()

    # ---------- launching / server hop / rejoin ----------
    def _target_accounts(self) -> list[Account]:
        sel = self._selected_accounts()
        if sel:
            return sel
        running = [a for a in self.storage.accounts if self.status.get(a.id) == RUNNING]
        return running if running else list(self.storage.accounts)

    def launch_selected(self):
        accs = self._selected_accounts()
        if not accs:
            messagebox.showinfo("Launch", "Check one or more accounts first.", parent=self.root)
            return
        self._start_launch(accs, action="launch")

    def launch_all(self):
        if not self.storage.accounts:
            messagebox.showinfo("Launch", "Add some accounts first.", parent=self.root)
            return
        self._start_launch(list(self.storage.accounts), action="launch")

    def hop_server(self):
        if not self.storage.accounts:
            messagebox.showinfo("Server Hop", "Add some accounts first.", parent=self.root)
            return
        self._start_launch(self._target_accounts(), action="hop")

    def rejoin(self):
        if not self.storage.accounts:
            messagebox.showinfo("Rejoin", "Add some accounts first.", parent=self.root)
            return
        self._start_launch(self._target_accounts(), action="rejoin")

    # ---------- saved servers ----------
    def save_current_server(self, preferred_acc: Account | None = None):
        candidates = (
            [preferred_acc]
            if preferred_acc is not None
            else (self._selected_accounts() or list(self.storage.accounts))
        )
        acc_with_job = next((a for a in candidates if self.job_ids.get(a.id)), None)
        place_id = (
            self.place_ids.get(acc_with_job.id, "") if acc_with_job else ""
        ) or (launcher.parse_place_id(self.place_var.get()) or "")
        job_id = self.job_ids.get(acc_with_job.id, "") if acc_with_job else ""
        default_name = f"Server {job_id[:8]}" if job_id else ""

        dlg = SaveServerDialog(
            self.root, self.font, place_id=place_id, job_id=job_id, default_name=default_name
        )
        if not dlg.result:
            return
        name, pid_val, jid_val = dlg.result
        existing = next(
            (s for s in self.storage.saved_servers if s.place_id == pid_val and s.job_id == jid_val),
            None,
        )
        if existing:
            existing.name = name
            saved = existing
        else:
            saved = SavedServer(name=name, place_id=pid_val, job_id=jid_val)
            self.storage.saved_servers.insert(0, saved)
        self.storage.save()
        if self._active_nav == "saved":
            self._refresh_saved_servers_view()
        else:
            self._dirty_saved = True
            self._update_summary()
        self.log(f"Saved server '{saved.name}' (Place {saved.place_id}, {saved.job_id[:8]}…).")
        self.show_toast(f"Saved server '{saved.name}'", kind="ok")

    def remove_saved_server(self, saved: SavedServer):
        if not messagebox.askyesno(
            "Remove Saved Server", f"Remove saved server '{saved.name}'?", parent=self.root
        ):
            return
        if saved in self.storage.saved_servers:
            self.storage.saved_servers.remove(saved)
        self.storage.save()
        self._refresh_saved_servers_view()
        self.log(f"Removed saved server '{saved.name}'.")

    def join_saved_server(self, saved: SavedServer):
        if not self.storage.accounts:
            messagebox.showinfo("Join Saved", "Add some accounts first.", parent=self.root)
            return
        self.place_var.set(saved.place_id)
        self._switch_nav("accounts")
        self._start_launch(self._target_accounts(), action="join_saved", saved_server=saved)

    def _on_server_mode_changed(self, _choice: str) -> None:
        """Warm standby server pool when the user switches Server Mode while clients are running."""
        if theme.is_xmas():
            self._sync_xmas_server_seg()
        running_id = next((a.id for a in self.storage.accounts if self.status.get(a.id) == RUNNING), None)
        place_id = launcher.parse_place_id(self.place_var.get())
        if running_id and place_id:
            self._schedule_hop_prefetch(place_id, running_id)

    def _schedule_hop_prefetch(self, place_id: str, acc_id: str | None = None) -> None:
        """Pre-warm TLS/CSRF and pre-verify 1 standby server in the background for instant hops."""
        if not place_id or self.busy:
            return
        acc = self._find(acc_id) if acc_id else None
        if acc is None:
            acc = next((a for a in self.storage.accounts if self.status.get(a.id) == RUNNING), None)
        if acc is None:
            return
        cookie = self._safe_cookie(acc)
        if not cookie:
            return
        mode = _SEG_TO_MODE.get(self.server_seg_var.get(), MODE_AUTO)
        eff_mode = MODE_RANDOM if mode == MODE_AUTO else mode
        hard_exclude = set(self.job_ids.values())

        def _bg_warm() -> None:
            try:
                roblox_api.warm_auth_session(cookie)
                if eff_mode in (MODE_RANDOM, MODE_LOWEST):
                    roblox_api.server_pool.prefetch_next_server(
                        place_id, eff_mode, cookie, hard_exclude=hard_exclude
                    )
            except Exception:
                pass

        threading.Thread(target=_bg_warm, name="HopPrefetch", daemon=True).start()

    def _start_launch(
        self,
        accs: list[Account],
        action: str = "launch",
        saved_server: SavedServer | None = None,
        friend: dict | None = None,
    ):
        if self.busy:
            return
        if action == "join_friend" and friend:
            place_id = str(friend.get("place_id") or "")
        else:
            place_id = saved_server.place_id if saved_server else launcher.parse_place_id(self.place_var.get())
            if not place_id:
                messagebox.showwarning(
                    "No game selected",
                    "Select a game using 'Change ▾' or add one in Settings first.",
                    parent=self.root,
                )
                return
        if not launcher.is_roblox_installed():
            messagebox.showerror("Roblox not installed", str(launcher.RobloxNotInstalledError()), parent=self.root)
            return
        if place_id:
            self.place_var.set(place_id)
            self.storage.add_recent_place(place_id)
        mode = _SEG_TO_MODE.get(self.server_seg_var.get(), MODE_AUTO)
        hard_exclude = set(self.job_ids.values()) if action == "hop" else set()
        if action == "hop" and place_id:
            for jid in hard_exclude:
                roblox_api.server_pool.mark_visited(place_id, jid)
        prev_job_ids = dict(self.job_ids)
        self._cancel.clear()
        self._set_busy(True)
        threading.Thread(
            target=self._launch_worker,
            args=(list(accs), place_id, mode, action, saved_server, hard_exclude, prev_job_ids, friend),
            daemon=True,
        ).start()

    def _launch_worker(
        self,
        accs: list[Account],
        place_id: str,
        mode: str,
        action: str,
        saved_server: SavedServer | None = None,
        hard_exclude: set[str] | None = None,
        prev_job_ids: dict[str, str] | None = None,
        friend: dict | None = None,
    ):
        try:
            effective_mode = mode
            if action == "hop" and mode == MODE_AUTO:
                effective_mode = MODE_RANDOM

            friend_name = (
                (friend.get("display_name") or friend.get("username") or str(friend.get("user_id", "")))
                if friend
                else ""
            )
            label_map = {
                "launch": f"Launching {len(accs)} account(s) into place {place_id} [{effective_mode}]...",
                "hop": f"Server hopping {len(accs)} account(s) in place {place_id} [{effective_mode}]...",
                "rejoin": f"Rejoining / resetting {len(accs)} account(s) in place {place_id}...",
                "join_saved": (
                    f"Joining saved server '{saved_server.name}' "
                    f"({saved_server.job_id[:8]}…) with {len(accs)} account(s)..."
                    if saved_server else ""
                ),
                "join_friend": (
                    f"Joining friend '{friend_name}' with {len(accs)} account(s)..."
                    if friend else ""
                ),
            }
            self.log(label_map.get(action, label_map["launch"]))

            hard_excl: set[str] = set(hard_exclude) if hard_exclude else set()
            soft_excl: set[str] = set()
            bad_ids: set[str] = set()
            prev_jobs: dict[str, str] = prev_job_ids or {}
            shared_job_id: str | None = None
            shared_follow_uid: int | None = None
            shared_srv_count: str | None = None
            prep_lock = threading.Lock()

            if action == "join_friend" and friend:
                f_pid = friend.get("place_id")
                f_gid = friend.get("game_id")
                if f_pid and f_gid:
                    cookie = self._safe_cookie(accs[0])
                    joinable = roblox_api.is_server_joinable(f_pid, f_gid, cookie)
                    if joinable is True:
                        shared_job_id = f_gid
                        self.log(
                            f"Friend '{friend_name}' is in public server {f_gid[:8]}… — joining directly."
                        )
                    else:
                        shared_follow_uid = int(friend["user_id"])
                        self.log(
                            f"Following friend '{friend_name}' via RequestFollowUser."
                        )
                else:
                    shared_follow_uid = int(friend["user_id"])
                    self.log(f"Following friend '{friend_name}' via RequestFollowUser.")
            elif action == "join_saved" and saved_server:
                cookie = self._safe_cookie(accs[0])
                joinable = roblox_api.is_server_joinable(saved_server.place_id, saved_server.job_id, cookie)
                if joinable is False:
                    self.log(
                        f"Saved server '{saved_server.name}' ({saved_server.job_id[:8]}…) "
                        "is closed or unreachable."
                    )
                    self.post("toast", f"Saved server '{saved_server.name}' is closed", "warn")
                    return
                if joinable is None:
                    self.log(
                        f"Warning: could not verify saved server '{saved_server.name}' "
                        "(network error); attempting to join anyway."
                    )
                shared_job_id = saved_server.job_id
            elif action != "rejoin" and effective_mode == MODE_SAME:
                cookie = self._safe_cookie(accs[0])
                srv = roblox_api.server_pool.pick_fast_server(
                    place_id,
                    mode=MODE_RANDOM,
                    cookie=cookie,
                    hard_exclude=hard_excl | bad_ids,
                    min_free_slots=len(accs),
                    use_standby=False,
                    bad_ids=bad_ids,
                )
                if srv:
                    shared_job_id = srv["id"]
                    shared_srv_count = f"{srv.get('playing', 0)} / {srv.get('maxPlayers', '?')}"
                    self.log(f"Picked shared server {shared_job_id[:8]}… ({shared_srv_count} players).")
                else:
                    self.log("No public server found with enough free slots; falling back to default join.")

            def _resolve_target(acc: Account) -> tuple[str | None, int | None, str | None]:
                if action == "join_friend":
                    return shared_job_id, shared_follow_uid, None
                if action == "join_saved":
                    return shared_job_id, None, None
                if action == "rejoin":
                    prev_jid = prev_jobs.get(acc.id)
                    if prev_jid:
                        joinable = roblox_api.is_server_joinable(place_id, prev_jid, self._safe_cookie(acc))
                        if joinable is False:
                            self.log(
                                f"'{acc.label}': previous server {prev_jid[:8]}… is closed/unreachable; joining a new server.",
                                acc_id=acc.id,
                            )
                        else:
                            return prev_jid, None, None
                    return None, None, None
                if effective_mode == MODE_SAME:
                    return shared_job_id, None, shared_srv_count
                if effective_mode in (MODE_RANDOM, MODE_LOWEST):
                    with prep_lock:
                        cur_soft = set(soft_excl)
                        cur_hard = hard_excl | bad_ids
                    srv = roblox_api.server_pool.pick_fast_server(
                        place_id,
                        mode=effective_mode,
                        cookie=self._safe_cookie(acc),
                        hard_exclude=cur_hard,
                        soft_exclude=cur_soft,
                        min_free_slots=1,
                        use_standby=True,
                        bad_ids=bad_ids,
                    )
                    if srv:
                        jid = srv["id"]
                        with prep_lock:
                            soft_excl.add(jid)
                        sc = f"{srv.get('playing', 0)} / {srv.get('maxPlayers', '?')}"
                        self.log(
                            f"'{acc.label}': picked server {jid[:8]}… ({sc} players).",
                            acc_id=acc.id,
                        )
                        return jid, None, sc
                    msg = (
                        f"'{acc.label}': no other server available, using default join."
                        if action == "hop"
                        else f"'{acc.label}': no matching server found, using default join."
                    )
                    self.log(msg, acc_id=acc.id)
                return None, None, None

            def _prepare_account(acc: Account) -> tuple[str | None, str | None, int | None, str | None, float, Exception | None]:
                """Fetch auth ticket and pick target server in parallel."""
                t0 = time.monotonic()
                ticket: str | None = None
                ticket_err: Exception | None = None
                target_job_id: str | None = None
                target_follow_uid: int | None = None
                srv_count: str | None = None
                needs_server_lookup = (
                    (action == "rejoin" and bool(prev_jobs.get(acc.id)))
                    or (action not in ("join_friend", "join_saved", "rejoin") and effective_mode in (MODE_RANDOM, MODE_LOWEST))
                )

                def _fetch_ticket() -> str:
                    return roblox_api.get_auth_ticket(acc.cookie)

                if needs_server_lookup:
                    with ThreadPoolExecutor(max_workers=2) as ex:
                        fut_ticket = ex.submit(_fetch_ticket)
                        fut_target = ex.submit(_resolve_target, acc)
                        try:
                            target_job_id, target_follow_uid, srv_count = fut_target.result()
                        except Exception as exc:
                            # Cancel ticket error handling so outer worker reports server lookup error
                            fut_ticket.cancel()
                            raise exc
                        try:
                            ticket = fut_ticket.result()
                        except Exception as exc:
                            ticket_err = exc
                else:
                    target_job_id, target_follow_uid, srv_count = _resolve_target(acc)
                    try:
                        ticket = _fetch_ticket()
                    except Exception as exc:
                        ticket_err = exc

                prep_ms = max(0.0, (time.monotonic() - t0) * 1000.0)
                return ticket, target_job_id, target_follow_uid, srv_count, prep_ms, ticket_err

            last_launch_started_at: float | None = None
            prefetch_exec = ThreadPoolExecutor(max_workers=1) if len(accs) > 1 else None
            next_prep_fut = None
            try:
                for i, acc in enumerate(accs):
                    if self._cancel.is_set():
                        self.log("Launch queue cancelled.")
                        break

                    if i > 0 and last_launch_started_at is not None:
                        elapsed = time.monotonic() - last_launch_started_at
                        remaining = max(1.5, LAUNCH_DELAY - elapsed)
                        # Prefetch account i's ticket & server concurrently during the spacing delay
                        if prefetch_exec is not None and next_prep_fut is None:
                            next_prep_fut = prefetch_exec.submit(_prepare_account, acc)
                        self.log(f"Waiting {remaining:.1f}s before next account...")
                        if self._cancel.wait(remaining):
                            self.log("Launch queue cancelled.")
                            break

                    if next_prep_fut is not None:
                        ticket, target_job_id, target_follow_uid, srv_count, prep_ms, ticket_err = next_prep_fut.result()
                        next_prep_fut = None
                    else:
                        ticket, target_job_id, target_follow_uid, srv_count, prep_ms, ticket_err = _prepare_account(acc)

                    if self._cancel.is_set():
                        self.log("Launch queue cancelled.")
                        break

                    last_launch_started_at = time.monotonic()
                    self._launch_one(
                        acc,
                        place_id,
                        job_id=target_job_id,
                        follow_user_id=target_follow_uid,
                        srv_count=srv_count,
                        friend_name=friend_name if action == "join_friend" else None,
                        pre_fetched_ticket=ticket,
                        ticket_error=ticket_err,
                        prep_ms=prep_ms,
                    )
            finally:
                if prefetch_exec is not None:
                    prefetch_exec.shutdown(wait=False, cancel_futures=True)
        except roblox_api.RobloxApiError as e:
            self.log(f"Server lookup error: {e}")
            self.post("toast", str(e), "err")
        except Exception as e:
            self.log(f"Unexpected error: {e.__class__.__name__}: {e}")
        finally:
            self.log("Queue finished.")
            self.post("done")

    @staticmethod
    def _safe_cookie(acc: Account) -> str | None:
        try:
            return acc.cookie
        except Exception:
            return None

    def _launch_one(
        self,
        acc: Account,
        place_id: str,
        job_id: str | None = None,
        follow_user_id: int | None = None,
        srv_count: str | None = None,
        friend_name: str | None = None,
        pre_fetched_ticket: str | None = None,
        ticket_error: Exception | None = None,
        prep_ms: float | None = None,
    ):
        if self._cancel.is_set():
            return
        self.post("status", acc.id, LAUNCHING)
        try:
            with self._pids_lock:
                old_pid = self.pids.get(acc.id)

            if ticket_error is not None:
                raise ticket_error
            if pre_fetched_ticket:
                ticket = pre_fetched_ticket
            else:
                self.log(f"'{acc.label}': requesting auth ticket...", acc_id=acc.id)
                ticket = roblox_api.get_auth_ticket(acc.cookie)

            if self._cancel.is_set():
                self.post("status", acc.id, IDLE)
                return

            if old_pid is not None:
                self.log(f"'{acc.label}': closing existing client (PID {old_pid})...", acc_id=acc.id)
                self.post("closing", acc.id)
                if not launcher.close_client(old_pid):
                    self.log(f"'{acc.label}': previous PID {old_pid} had already exited.", acc_id=acc.id)

            if self._cancel.is_set():
                self.post("status", acc.id, IDLE)
                return

            before = launcher.get_player_pids()
            hinted_pid = launcher.launch(ticket, place_id, job_id=job_id, follow_user_id=follow_user_id)
            self.log(f"'{acc.label}': new client starting...", acc_id=acc.id)
            pid = launcher.wait_for_new_pid(before, hinted_pid=hinted_pid)
            if self._cancel.is_set():
                self.post("status", acc.id, IDLE)
                return
            if pid is None:
                self.post("status", acc.id, ERROR)
                self.log(
                    f"'{acc.label}': no new Roblox client detected. "
                    "If only one client ever runs, the mutex trick may be broken (see README).",
                    acc_id=acc.id,
                )
                return
            self.post("started", acc.id, pid, job_id, place_id, srv_count)
            prep_tag = f", prep {prep_ms:.0f} ms" if prep_ms is not None else ""
            if friend_name:
                srv_info = f", joined {friend_name}"
                toast_msg = f"{acc.label} joined {friend_name}"
            elif job_id:
                srv_info = f", server {job_id[:8]}…"
                toast_msg = f"{acc.label} joined server {job_id[:8]}"
            else:
                srv_info = ""
                toast_msg = f"{acc.label} is running"
            self.log(f"'{acc.label}': running (PID {pid}{srv_info}{prep_tag}).", acc_id=acc.id)
            self.post("toast", toast_msg, "ok")
        except roblox_api.InvalidCookieError as e:
            self.post("status", acc.id, EXPIRED)
            self.log(f"'{acc.label}': {e}", acc_id=acc.id)
            self.post("toast", f"{acc.label}: cookie expired (401)", "err")
        except (roblox_api.RobloxApiError, launcher.RobloxNotInstalledError) as e:
            self.post("status", acc.id, ERROR)
            self.log(f"'{acc.label}': {e}", acc_id=acc.id)
            self.post("toast", f"{acc.label}: {e}", "err")
        except Exception as e:
            self.post("status", acc.id, ERROR)
            self.log(f"'{acc.label}': unexpected error: {e.__class__.__name__}: {e}", acc_id=acc.id)

    def _close_single_account(self, acc: Account):
        with self._pids_lock:
            pid = self.pids.get(acc.id)
        if pid is None:
            return
        threading.Thread(target=self._close_single_worker, args=(acc, pid), daemon=True).start()

    def _close_single_worker(self, acc: Account, pid: int):
        self.post("closing", acc.id)
        closed = launcher.close_client(pid)
        self.post("status", acc.id, IDLE)
        if closed:
            self.log(f"'{acc.label}': closed client (PID {pid}).", acc_id=acc.id)
            self.post("toast", f"Closed {acc.label}", "info")
        else:
            self.log(f"'{acc.label}': client (PID {pid}) had already exited.", acc_id=acc.id)

    def close_all(self):
        if not messagebox.askyesno("Close all", "Force-close all running Roblox clients?", parent=self.root):
            return
        self.farm.stop()
        if self.farm.get_target_pid() is not None:
            self.farm.set_target_pid(None)
            if "farm" in self._views:
                self._views["farm"].refresh_targets()
        self._cancel.set()
        threading.Thread(target=self._close_worker, daemon=True).start()

    def _close_worker(self):
        n = launcher.close_all_clients()
        self.post("cleared")
        msg = f"Closed {n} Roblox client(s)." if n else "No Roblox clients were running."
        self.log(msg)
        self.post("toast", msg, "info")

    # ---------- process monitoring ----------
    def _monitor_clients(self):
        while True:
            time.sleep(3)
            try:
                alive = launcher.get_player_pids()
                with self._pids_lock:
                    tracked = set(self.pids.values())
                for pid in tracked - alive:
                    if launcher.is_pid_running(pid):
                        alive.add(pid)
                self.post("alive", alive)
            except Exception:
                pass

    def _handle_client_closed(self, closed_pid: int | None) -> None:
        if closed_pid is not None and self.farm.get_target_pid() == closed_pid:
            self.farm.stop()
            self.farm.set_target_pid(None)
            if "farm" in self._views:
                self._views["farm"].refresh_targets()
            self.show_toast("Target client closed. Farm stopped.", kind="warn")
        elif self._active_nav in ("farm", "settings") and "farm" in self._views:
            self._views["farm"].refresh_targets()

    def _update_alive(self, alive: set[int]):
        changed_ids: list[str] = []
        exited_pids: list[int] = []
        with self._pids_lock:
            items = list(self.pids.items())
        for acc_id, pid in items:
            if self.status.get(acc_id) == LAUNCHING:
                continue
            if pid not in alive:
                with self._pids_lock:
                    removed_pid = self.pids.pop(acc_id, None)
                if removed_pid is not None:
                    exited_pids.append(removed_pid)
                self.job_ids.pop(acc_id, None)
                self.server_counts.pop(acc_id, None)
                self.place_ids.pop(acc_id, None)
                self.started_at.pop(acc_id, None)
                if self.status.get(acc_id) == RUNNING:
                    self.status[acc_id] = IDLE
                    changed_ids.append(acc_id)
                acc = self._find(acc_id)
                self._append_log(f"'{acc.label if acc else acc_id}': client exited.", acc_id=acc_id)
        if changed_ids:
            if self._in_drain:
                self._dirty_accounts.update(changed_ids)
                self._dirty_summary = True
            else:
                for aid in changed_ids:
                    self._update_account_row_by_id(aid, update_summary=False)
                self._update_summary()
        if exited_pids:
            target_closed = False
            target_pid = self.farm.get_target_pid()
            if target_pid is not None and target_pid in exited_pids:
                target_closed = True
                self._handle_client_closed(target_pid)
            if not target_closed and self._active_nav in ("farm", "settings") and "farm" in self._views:
                self._views["farm"].refresh_targets()
