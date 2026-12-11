"""Modern CustomTkinter UI for managing and launching multiple Roblox accounts.

Worker threads never touch widgets; they push messages onto self.q, and the
Tk main loop drains it every 100 ms via root.after.
"""
import math
import queue
import re
import threading
import time
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

import launcher
import roblox_api
import theme
from farm_controller import FarmController
from farm_view import FarmView
from storage import Account, SavedGame, SavedServer, Storage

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
        self._drawer_filter: str = "all"  # "all" | "err"
        self._drawer_collapsed: bool = False
        self._active_nav: str = "accounts"

        # Toast state
        self._toast_frame: ctk.CTkFrame | None = None
        self._toast_after_id: str | None = None
        self._active_menu: FloatingMenu | None = None

        # Row widget references for smooth updates
        self._row_widgets: dict[str, dict] = {}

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
        self.font = theme.apply_theme(root, self.storage.theme)
        root.configure(fg_color=theme.BG)
        theme.apply_window_icon(root)
        _bind_text_context_menus(root)
        root.report_callback_exception = self._report_callback_exception

        self.farm = FarmController(self.post)

        self._build()
        self._refresh_accounts()
        self._sync_friends_account_menu()
        self._refresh_friends_view()
        self._refresh_saved_servers_view()
        self._refresh_games_settings()
        self._schedule_game_preview(immediate=True)
        self._fetch_missing_game_names()
        self._fetch_missing_avatars()

        self.root.after(100, self._drain_queue)
        self.root.after(30_000, self._tick_sessions)
        threading.Thread(target=self._monitor_clients, daemon=True).start()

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
        brand.pack(fill="x", padx=16, pady=(18, 20))
        self._brand_img = theme.make_brand_logo(size=34)
        ctk.CTkLabel(brand, text="", image=self._brand_img).pack(side="left", padx=(0, 10))
        btext = ctk.CTkFrame(brand, fg_color="transparent")
        btext.pack(side="left", fill="x")
        ctk.CTkLabel(
            btext, text="Multi Manager", height=18, font=(self.font, 14, "bold"), text_color=theme.TEXT
        ).pack(anchor="w")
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
            btn = ctk.CTkButton(
                row,
                text=f"  {label}",
                image=theme.make_icon(self._nav_icon_names[key], theme.TEXT_DIM, size=16),
                compound="left",
                anchor="w",
                height=36,
                corner_radius=8,
                fg_color="transparent",
                hover_color=theme.CARD_2,
                text_color=theme.TEXT_DIM,
                font=(self.font, 13, "bold"),
                command=lambda k=key: self._switch_nav(k),
            )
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

        # Bottom summary card (Idea #7)
        summary = ctk.CTkFrame(
            self.sidebar,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        summary.pack(side="bottom", fill="x", padx=12, pady=16)

        mutex_pill = ctk.CTkFrame(summary, fg_color=theme.CHIP_RUN_BG, corner_radius=999)
        mutex_pill.pack(anchor="w", padx=12, pady=(12, 8))
        ctk.CTkLabel(
            mutex_pill,
            text="●  Mutex held",
            font=(self.font, 12, "bold"),
            text_color=theme.CHIP_RUN_FG,
        ).pack(padx=10, pady=2)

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
            progress_color=theme.GREEN,
        )
        self.summary_progress.set(0)
        self.summary_progress.pack(fill="x", padx=12, pady=(0, 12))

        # Event countdown card (e.g. Steal An Egg 5-minute event cycle)
        self._build_event_timer_card()

        # ---- Right Main Area ----
        self.content = ctk.CTkFrame(shell, fg_color=theme.BG, corner_radius=0)
        self.content.grid(row=0, column=1, sticky="nsew")
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(1, weight=1)

        self._build_command_bar()

        # Stacked views container
        self.views_container = ctk.CTkFrame(self.content, fg_color="transparent")
        self.views_container.grid(row=1, column=0, sticky="nsew")
        self.views_container.grid_columnconfigure(0, weight=1)
        self.views_container.grid_rowconfigure(0, weight=1)

        self._views: dict[str, ctk.CTkFrame] = {}
        self._build_accounts_view()
        self._views["farm"] = FarmView(self.views_container, self, self.farm)
        self._build_friends_view()
        self._build_saved_servers_view()
        self._build_activity_view()
        self._build_settings_view()

        self._switch_nav("accounts")

    def _build_command_bar(self):
        """Top command bar: game icon + Place ID/preview + segmented server mode + Launch split button."""
        wrap = ctk.CTkFrame(self.content, fg_color="transparent")
        wrap.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 12))

        card = ctk.CTkFrame(
            wrap,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        card.pack(fill="x")

        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=12, pady=12)

        # Game icon (48x48)
        self.game_icon_lbl = ctk.CTkLabel(inner, text="", image=self._game_icon_img)
        self.game_icon_lbl.pack(side="left", padx=(0, 12))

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
        self.server_seg_var = tk.StringVar(value="Auto")
        self.server_seg = ctk.CTkSegmentedButton(
            inner,
            values=["Auto", "Random", "Lowest", "Same"],
            variable=self.server_seg_var,
            height=34,
            corner_radius=8,
            fg_color=theme.CARD_2,
            selected_color=theme.BLUE,
            selected_hover_color=theme.BLUE_HOVER,
            unselected_color=theme.CARD_2,
            unselected_hover_color=theme.HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12, "bold"),
        )
        self.server_seg.pack(side="left", padx=(0, 12))

        # Primary Split Button: "▶ Launch all" + "▾" (Idea #4)
        split = ctk.CTkFrame(inner, fg_color=theme.GREEN, corner_radius=8)
        split.pack(side="right")

        self.btn_launch_all = ctk.CTkButton(
            split,
            text=" Launch all",
            image=theme.make_icon("play", "#FFFFFF", size=14),
            compound="left",
            height=32,
            corner_radius=6,
            fg_color=theme.GREEN,
            hover_color=theme.GREEN_HOVER,
            text_color="#FFFFFF",
            font=(self.font, 13, "bold"),
            command=self.launch_all,
        )
        self.btn_launch_all.pack(side="left", padx=(3, 0), pady=2)

        ctk.CTkFrame(split, width=1, height=20, fg_color="#16A34A").pack(side="left", pady=8)

        self.btn_launch_menu = ctk.CTkButton(
            split,
            text="",
            image=theme.make_icon("chevron_down", "#FFFFFF", size=13),
            width=28,
            height=32,
            corner_radius=6,
            fg_color=theme.GREEN,
            hover_color=theme.GREEN_HOVER,
            command=self._show_launch_split_menu,
        )
        self.btn_launch_menu.pack(side="left", padx=(0, 3), pady=2)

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
        self.search_entry.bind("<KeyRelease>", lambda _e: self._refresh_accounts())

        self.btn_add = ctk.CTkButton(
            toolbar,
            text=" Add account",
            image=theme.make_icon("plus", "#FFFFFF", size=15),
            compound="left",
            height=34,
            corner_radius=8,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color="#FFFFFF",
            font=(self.font, 13, "bold"),
            command=self.add_account,
        )
        self.btn_add.pack(side="right")

        self.btn_rejoin = ctk.CTkButton(
            toolbar,
            text=" Rejoin",
            image=theme.make_icon("rejoin", theme.CYAN_FG, size=15),
            compound="left",
            height=34,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.CHIP_CYAN_BG,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.font, 13, "bold"),
            command=self.rejoin,
        )
        self.btn_rejoin.pack(side="right", padx=(0, 8))

        self.btn_hop = ctk.CTkButton(
            toolbar,
            text=" Hop selected",
            image=theme.make_icon("hop", theme.PURPLE_FG, size=15),
            compound="left",
            height=34,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.CHIP_PURPLE_BG,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.font, 13, "bold"),
            command=self.hop_server,
        )
        self.btn_hop.pack(side="right", padx=(0, 8))

        # Accounts Card (Header + Scrollable rows)
        list_card = ctk.CTkFrame(
            view,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        list_card.grid(row=1, column=0, sticky="nsew", padx=20)
        list_card.grid_columnconfigure(0, weight=1)
        list_card.grid_rowconfigure(2, weight=1)

        # Table header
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

        ctk.CTkFrame(list_card, height=1, fg_color=theme.BORDER).grid(row=1, column=0, sticky="ew")

        self.accounts_scroll = ctk.CTkScrollableFrame(
            list_card, fg_color="transparent", corner_radius=0
        )
        self.accounts_scroll.grid(row=2, column=0, sticky="nsew", padx=4, pady=4)
        self.accounts_scroll.grid_columnconfigure(0, weight=1)

        # Collapsible Activity Drawer (Idea #8)
        self.drawer_card = ctk.CTkFrame(
            view,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        self.drawer_card.grid(row=2, column=0, sticky="ew", padx=20, pady=(12, 16))

        drawer_hdr = ctk.CTkFrame(self.drawer_card, fg_color="transparent")
        drawer_hdr.pack(fill="x", padx=14, pady=8)

        ctk.CTkLabel(
            drawer_hdr, text="Activity", font=(self.font, 13, "bold"), text_color=theme.TEXT
        ).pack(side="left")
        ctk.CTkLabel(
            drawer_hdr, text=" · latest", font=(self.font, 12), text_color=theme.TEXT_DIM
        ).pack(side="left")

        self.btn_drawer_toggle = ctk.CTkButton(
            drawer_hdr,
            text=" collapse",
            image=theme.make_icon("chevron_down", theme.TEXT_DIM, size=13),
            compound="left",
            width=82,
            height=24,
            corner_radius=6,
            fg_color="transparent",
            hover_color=theme.CARD_2,
            text_color=theme.TEXT_DIM,
            font=(self.font, 12),
            command=self._toggle_drawer,
        )
        self.btn_drawer_toggle.pack(side="right")

        self.btn_filter_err = ctk.CTkButton(
            drawer_hdr,
            text="Errors",
            width=56,
            height=24,
            corner_radius=6,
            fg_color="transparent",
            hover_color=theme.CARD_2,
            text_color=theme.TEXT_DIM,
            font=(self.font, 12),
            command=lambda: self._set_drawer_filter("err"),
        )
        self.btn_filter_err.pack(side="right", padx=(0, 4))

        self.btn_filter_all = ctk.CTkButton(
            drawer_hdr,
            text="All",
            width=44,
            height=24,
            corner_radius=6,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12, "bold"),
            command=lambda: self._set_drawer_filter("all"),
        )
        self.btn_filter_all.pack(side="right", padx=(0, 4))

        self.drawer_divider = ctk.CTkFrame(self.drawer_card, height=1, fg_color=theme.BORDER)
        self.drawer_divider.pack(fill="x")

        self.drawer_body = ctk.CTkFrame(self.drawer_card, fg_color="transparent")
        self.drawer_body.pack(fill="x", padx=14, pady=(6, 10))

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
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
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
        self.friends_search_entry.bind("<KeyRelease>", lambda _e: self._refresh_friends_view())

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
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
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

        # Games Config Card
        games_card = ctk.CTkFrame(
            scroll,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        games_card.grid(row=0, column=0, sticky="ew", padx=6, pady=(0, 12))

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
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color="#FFFFFF",
            font=(self.font, 13, "bold"),
            command=self.add_game,
        ).pack(side="right")

        ctk.CTkFrame(games_card, height=1, fg_color=theme.BORDER).pack(fill="x", padx=16)

        self.games_list_frame = ctk.CTkFrame(games_card, fg_color="transparent")
        self.games_list_frame.pack(fill="x", padx=12, pady=(8, 12))

        # Farm Target Window Card
        next_row = 1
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
        next_row += 1

        row1 = ctk.CTkFrame(card, fg_color="transparent")
        row1.pack(fill="x", padx=16, pady=14)
        left1 = ctk.CTkFrame(row1, fg_color="transparent")
        left1.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            left1, text="Appearance", font=(self.font, 13, "bold"), text_color=theme.TEXT
        ).pack(anchor="w")
        ctk.CTkLabel(
            left1,
            text="Switch between Dark and Light mode.",
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w")

        self.theme_seg_var = tk.StringVar(value="Dark" if self.storage.theme == "dark" else "Light")
        ctk.CTkSegmentedButton(
            row1,
            values=["Light", "Dark"],
            variable=self.theme_seg_var,
            command=self._on_theme_selected,
            height=32,
            corner_radius=8,
            fg_color=theme.CARD_2,
            selected_color=theme.BLUE,
            selected_hover_color=theme.BLUE_HOVER,
            unselected_color=theme.CARD_2,
            unselected_hover_color=theme.HOVER,
            font=(self.font, 12, "bold"),
        ).pack(side="right")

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

    def _switch_nav(self, key: str):
        self._active_nav = key
        for k, frame in self._views.items():
            if k == key:
                frame.grid(row=0, column=0, sticky="nsew")
            else:
                frame.grid_forget()
        for k, btn in self._nav_buttons.items():
            is_active = k == key
            ico_name = self._nav_icon_names.get(k, "dot")
            btn.configure(
                fg_color=theme.CARD_2 if is_active else "transparent",
                text_color=theme.TEXT if is_active else theme.TEXT_DIM,
                image=theme.make_icon(ico_name, theme.BLUE_FG if is_active else theme.TEXT_DIM, size=16),
            )
            if k in self._nav_badges:
                self._nav_badges[k].configure(
                    fg_color=theme.CARD_2 if is_active else theme.SIDE,
                    text_color=theme.TEXT if is_active else theme.TEXT_DIM,
                )
        if hasattr(self, "_nav_farm_dot"):
            self._nav_farm_dot.configure(
                fg_color=theme.CARD_2 if key == "farm" else theme.SIDE
            )
        if key in ("farm", "settings") and "farm" in self._views:
            self._views["farm"].refresh_targets()
        elif key == "friends":
            self._sync_friends_account_menu()
            self._update_friends_target_hint()
            if not self._friends_loaded_once and not self._friends_loading and self.storage.accounts:
                self.refresh_friends()

    def set_farm_running(self, running: bool) -> None:
        if not hasattr(self, "_nav_farm_dot"):
            return
        if running:
            self._nav_farm_dot.configure(
                fg_color=theme.CARD_2 if self._active_nav == "farm" else theme.SIDE
            )
            self._nav_farm_dot.place(relx=0.92, rely=0.5, anchor="e")
        else:
            self._nav_farm_dot.place_forget()

    # ---------- theme ----------
    def _on_theme_selected(self, choice: str):
        new_mode = "dark" if choice == "Dark" else "light"
        if new_mode != self.storage.theme:
            self.toggle_theme()

    def toggle_theme(self):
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

    def _style_log_tags(self):
        self.full_log_box.tag_configure("time", foreground=theme.resolve(theme.TIME_TEXT))
        self.full_log_box.tag_configure("ok", foreground=theme.GREEN)
        self.full_log_box.tag_configure("warn", foreground=theme.AMBER)
        self.full_log_box.tag_configure("err", foreground=theme.RED)
        self.full_log_box.tag_configure("info", foreground=theme.resolve(theme.TEXT_DIM))

    # ---------- toast notifications (Idea #9) ----------
    def show_toast(self, message: str, kind: str = "ok", duration_ms: int = 4000):
        if not self.root.winfo_exists():
            return
        if self._toast_after_id is not None:
            try:
                self.root.after_cancel(self._toast_after_id)
            except Exception:
                pass
            self._toast_after_id = None
        if self._toast_frame is not None:
            try:
                self._toast_frame.destroy()
            except Exception:
                pass
            self._toast_frame = None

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

        toast = ctk.CTkFrame(
            self.root,
            height=40,
            fg_color=theme.CARD_2,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=10,
        )
        ctk.CTkFrame(toast, width=4, height=22, fg_color=accent, corner_radius=2).pack(
            side="left", padx=(6, 0), pady=8
        )
        ctk.CTkLabel(
            toast,
            text="",
            image=theme.make_icon(icon_name, accent, size=16),
        ).pack(side="left", padx=(10, 4), pady=8)
        ctk.CTkLabel(
            toast,
            text=message,
            font=(self.font, 12, "bold"),
            text_color=theme.TEXT,
        ).pack(side="left", padx=(2, 10), pady=8)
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

        toast.place(relx=0.982, rely=0.972, anchor="se")
        toast.lift()
        self._toast_frame = toast
        self._toast_after_id = self.root.after(duration_ms, self._dismiss_toast)

    def _dismiss_toast(self):
        self._toast_after_id = None
        if self._toast_frame is not None:
            try:
                self._toast_frame.destroy()
            except Exception:
                pass
            self._toast_frame = None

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
        self.game_name_lbl.configure(text=self._game_display_name(place_id) or "No game selected")
        self.place_var.set(place_id)
        self._refresh_games_settings()

    def _refresh_games_settings(self):
        if not hasattr(self, "games_list_frame"):
            return
        for child in self.games_list_frame.winfo_children():
            child.destroy()

        if not self.storage.saved_games:
            ctk.CTkLabel(
                self.games_list_frame,
                text="No games configured yet — click '+ Add game' to add your first game.",
                font=(self.font, 12),
                text_color=theme.TEXT_DIM,
            ).pack(anchor="w", padx=8, pady=12)
            return

        active_pid = self.place_var.get().strip()
        for g in self.storage.saved_games:
            is_active = g.place_id == active_pid
            row = ctk.CTkFrame(
                self.games_list_frame,
                fg_color=theme.CARD_2 if is_active else "transparent",
                corner_radius=8,
            )
            row.pack(fill="x", pady=2)

            left = ctk.CTkFrame(row, fg_color="transparent")
            left.pack(side="left", fill="x", expand=True, padx=12, pady=8)
            ctk.CTkLabel(
                left, text=g.name, font=(self.font, 13, "bold"), text_color=theme.TEXT
            ).pack(anchor="w")
            ctk.CTkLabel(
                left, text=f"Place {g.place_id}", font=("Consolas", 11), text_color=theme.TEXT_DIM
            ).pack(anchor="w")

            right = ctk.CTkFrame(row, fg_color="transparent")
            right.pack(side="right", padx=10, pady=8)
            if is_active:
                pill = ctk.CTkFrame(right, fg_color=theme.CHIP_RUN_BG, corner_radius=999)
                pill.pack(side="left", padx=(0, 6))
                ctk.CTkLabel(
                    pill, text="●  Active", font=(self.font, 11, "bold"), text_color=theme.CHIP_RUN_FG
                ).pack(padx=10, pady=3)
            else:
                ctk.CTkButton(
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
                    command=lambda pid=g.place_id: self.select_game(pid),
                ).pack(side="left", padx=(0, 6))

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
                command=lambda game=g: self.edit_game(game),
            )
            edit_b.pack(side="left", padx=2)
            _Tooltip(edit_b, "Edit game", self.font)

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
                command=lambda game=g: self.remove_game(game),
            )
            del_b.pack(side="left", padx=(2, 0))
            _Tooltip(del_b, "Remove game", self.font)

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
                raw, acc.label, theme.avatar_color(acc.id), size=36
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

    def _toggle_select_all(self):
        if self.select_all_var.get():
            self.selected_ids = {a.id for a in self._filtered_accounts()}
        else:
            self.selected_ids.clear()
        self._refresh_accounts()

    def _toggle_row_select(self, acc_id: str, var: tk.BooleanVar):
        if var.get():
            self.selected_ids.add(acc_id)
        else:
            self.selected_ids.discard(acc_id)
        filtered = self._filtered_accounts()
        self.select_all_var.set(bool(filtered) and all(a.id in self.selected_ids for a in filtered))

    def _filtered_accounts(self) -> list[Account]:
        q = self.search_entry.get().strip().lower() if hasattr(self, "search_entry") else ""
        if not q:
            return list(self.storage.accounts)
        return [
            a for a in self.storage.accounts
            if q in a.label.lower() or q in (a.username or "").lower()
        ]

    def _refresh_accounts(self):
        # Prune stale selection IDs
        valid_ids = {a.id for a in self.storage.accounts}
        self.selected_ids &= valid_ids

        for child in self.accounts_scroll.winfo_children():
            child.destroy()
        self._row_widgets.clear()

        filtered = self._filtered_accounts()
        if not filtered:
            msg = (
                "No accounts match your search."
                if self.storage.accounts
                else "No accounts yet — click '+ Add account' to get started."
            )
            ctk.CTkLabel(
                self.accounts_scroll,
                text=msg,
                font=(self.font, 13),
                text_color=theme.TEXT_DIM,
            ).grid(row=0, column=0, pady=36)
        else:
            for idx, acc in enumerate(filtered):
                self._build_account_row(acc, idx, is_last=(idx == len(filtered) - 1))

        self.select_all_var.set(bool(filtered) and all(a.id in self.selected_ids for a in filtered))
        self._update_summary()

    @staticmethod
    def _apply_table_cols(frame: ctk.CTkFrame) -> None:
        """Shared column geometry so header labels and row cells align vertically."""
        frame.grid_columnconfigure(0, minsize=36, weight=0)
        frame.grid_columnconfigure(1, minsize=200, weight=1)
        frame.grid_columnconfigure(2, minsize=150, weight=0)
        frame.grid_columnconfigure(3, minsize=86, weight=0)
        frame.grid_columnconfigure(4, minsize=142, weight=0)
        frame.grid_columnconfigure(5, minsize=156, weight=0)

    def _build_account_row(self, acc: Account, row_idx: int, is_last: bool):
        status = self.status.get(acc.id, IDLE)
        is_running = status == RUNNING

        wrapper = ctk.CTkFrame(self.accounts_scroll, fg_color="transparent", corner_radius=0)
        wrapper.grid(row=row_idx, column=0, sticky="ew")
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
        av_img = self._get_avatar_image(acc)
        ctk.CTkLabel(ident, text="", image=av_img).pack(side="left", padx=(0, 10))

        txt = ctk.CTkFrame(ident, fg_color="transparent")
        txt.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            txt, text=acc.label, height=18, font=(self.font, 13, "bold"), text_color=theme.TEXT, anchor="w"
        ).pack(anchor="w")
        sub = f"@{acc.username}" if acc.username else acc.masked_cookie
        ctk.CTkLabel(
            txt, text=sub, height=16, font=(self.font, 12), text_color=theme.TEXT_DIM, anchor="w"
        ).pack(anchor="w")

        # Col 2: Server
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
        ctk.CTkLabel(row, text=srv_text, font=srv_font, text_color=srv_color, anchor="w").grid(
            row=0, column=2, sticky="w", padx=4
        )

        # Col 3: Session time
        started = self.started_at.get(acc.id)
        sess_text = _format_duration(time.time() - started) if (is_running and started) else "—"
        sess_lbl = ctk.CTkLabel(
            row, text=sess_text, font=(self.font, 12), text_color=theme.TEXT_DIM, anchor="w"
        )
        sess_lbl.grid(row=0, column=3, sticky="w", padx=4)

        # Col 4: Status pill chip
        chip_bg, chip_fg, chip_text = self._status_chip_style(status)
        chip = ctk.CTkFrame(row, fg_color=chip_bg, corner_radius=999)
        chip.grid(row=0, column=4, sticky="w", padx=4)
        ctk.CTkLabel(
            chip, text=chip_text, font=(self.font, 12, "bold"), text_color=chip_fg
        ).pack(padx=10, pady=3)

        # Col 5: Inline action icon buttons with semantic vector icons and hover tooltips
        acts = ctk.CTkFrame(row, fg_color="transparent")
        acts.grid(row=0, column=5, sticky="e", padx=(4, 8))
        busy_state = "disabled" if self.busy else "normal"

        def _icon_btn(icon_name: str, tip: str, cmd, icon_color=theme.TEXT, hov=theme.HOVER, state="normal"):
            img_color = theme.TEXT_DIM if state == "disabled" else icon_color
            b = ctk.CTkButton(
                acts,
                text="",
                image=theme.make_icon(icon_name, img_color, size=15),
                width=32,
                height=30,
                corner_radius=8,
                fg_color="transparent",
                hover_color=hov,
                border_width=1,
                border_color=theme.BORDER,
                state=state,
                command=cmd,
            )
            b.pack(side="left", padx=2)
            _Tooltip(b, tip, self.font)
            return b

        if is_running:
            _icon_btn(
                "hop",
                "Server hop",
                lambda a=acc: self._start_launch([a], "hop"),
                icon_color=theme.PURPLE_FG,
                hov=theme.CHIP_PURPLE_BG,
                state=busy_state,
            )
            _icon_btn(
                "rejoin",
                "Rejoin server",
                lambda a=acc: self._start_launch([a], "rejoin"),
                icon_color=theme.CYAN_FG,
                hov=theme.CHIP_CYAN_BG,
                state=busy_state,
            )
            _icon_btn(
                "close",
                "Close client",
                lambda a=acc: self._close_single_account(a),
                icon_color=theme.CHIP_ERR_FG,
                hov=theme.CHIP_ERR_BG,
            )
        else:
            _icon_btn(
                "play",
                "Launch account",
                lambda a=acc: self._start_launch([a], "launch"),
                icon_color=theme.CHIP_RUN_FG,
                hov=theme.CHIP_RUN_BG,
                state=busy_state,
            )
            _icon_btn(
                "edit",
                "Edit account",
                lambda a=acc: self.edit_account(a),
                icon_color=theme.CHIP_LCH_FG,
                hov=theme.CHIP_LCH_BG,
                state=busy_state,
            )

        more_btn = ctk.CTkButton(
            acts,
            text="",
            image=theme.make_icon("more", theme.TEXT_DIM, size=15),
            width=32,
            height=30,
            corner_radius=8,
            fg_color="transparent",
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
        )
        more_btn.configure(command=lambda a=acc, b=more_btn: self._show_account_overflow_menu(a, b))
        more_btn.pack(side="left", padx=(2, 0))
        _Tooltip(more_btn, "More actions", self.font)

        # Hover highlight on row
        def _on_enter(_e, r=row):
            r.configure(fg_color=theme.CARD_2)

        def _on_leave(_e, r=row):
            r.configure(fg_color="transparent")

        row.bind("<Enter>", _on_enter)
        row.bind("<Leave>", _on_leave)
        ident.bind("<Enter>", _on_enter)
        ident.bind("<Leave>", _on_leave)

        if not is_last:
            ctk.CTkFrame(wrapper, height=1, fg_color=theme.BORDER).grid(
                row=1, column=0, sticky="ew", padx=10
            )

        self._row_widgets[acc.id] = {"sess_lbl": sess_lbl}

    def _tick_sessions(self):
        if not self.root.winfo_exists():
            return
        now = time.time()
        for acc_id, refs in list(self._row_widgets.items()):
            started = self.started_at.get(acc_id)
            if self.status.get(acc_id) == RUNNING and started:
                try:
                    refs["sess_lbl"].configure(text=_format_duration(now - started))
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

        self.event_time_lbl = ctk.CTkLabel(
            card,
            text="in --",
            font=(self.font, 22, "bold"),
            text_color=theme.TEXT,
        )
        self.event_time_lbl.pack(anchor="w", padx=12, pady=(2, 4))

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
        try:
            self.event_time_lbl.configure(
                text=f"in {_format_countdown(remaining)}",
                text_color=theme.AMBER if remaining <= 30 else theme.TEXT,
            )
            self.event_progress.configure(
                progress_color=theme.AMBER if remaining <= 30 else theme.BLUE
            )
            self.event_progress.set(1.0 - (remaining / period))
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
        self.summary_running_lbl.configure(text=f"{running} of {total} clients running")
        self.summary_progress.set((running / total) if total > 0 else 0.0)
        if "accounts" in self._nav_badges:
            self._nav_badges["accounts"].configure(text=str(total))
        if "friends" in self._nav_badges:
            ingame = sum(1 for f in self._friends_list if f.get("presence_type") == 2)
            self._nav_badges["friends"].configure(text=str(ingame))
        if "saved" in self._nav_badges:
            self._nav_badges["saved"].configure(text=str(len(self.storage.saved_servers)))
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
            self.friends_target_lbl.configure(text="")
            return
        sel = self._selected_accounts()
        if sel:
            self.friends_target_lbl.configure(
                text=f"Joining with: {len(sel)} selected account(s)"
            )
        else:
            running = [a for a in self.storage.accounts if self.status.get(a.id) == RUNNING]
            if running:
                self.friends_target_lbl.configure(
                    text=f"Joining with: {len(running)} running account(s)"
                )
            else:
                self.friends_target_lbl.configure(
                    text=f"Joining with: all {len(self.storage.accounts)} account(s)"
                )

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

    def _refresh_friends_view(self):
        if not hasattr(self, "friends_scroll"):
            return
        for child in self.friends_scroll.winfo_children():
            child.destroy()

        if not self.storage.accounts:
            ctk.CTkLabel(
                self.friends_scroll,
                text="Add an account in the Accounts tab first to see your friends.",
                font=(self.font, 13),
                text_color=theme.TEXT_DIM,
            ).grid(row=0, column=0, pady=36)
            self._update_summary()
            return

        if self._friends_loading:
            ctk.CTkLabel(
                self.friends_scroll,
                text="Loading friends list…",
                font=(self.font, 13),
                text_color=theme.TEXT_DIM,
            ).grid(row=0, column=0, pady=36)
            self._update_summary()
            return

        if self._friends_error:
            ctk.CTkLabel(
                self.friends_scroll,
                text=self._friends_error,
                font=(self.font, 13),
                text_color=theme.CHIP_ERR_FG,
                wraplength=600,
            ).grid(row=0, column=0, pady=36)
            self._update_summary()
            return

        if not self._friends_loaded_once:
            ctk.CTkLabel(
                self.friends_scroll,
                text="Click 'Refresh' to load friends currently in-game.",
                font=(self.font, 13),
                text_color=theme.TEXT_DIM,
            ).grid(row=0, column=0, pady=36)
            self._update_summary()
            return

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
            ctk.CTkLabel(
                self.friends_scroll,
                text=empty_msg,
                font=(self.font, 13),
                text_color=theme.TEXT_DIM,
            ).grid(row=0, column=0, pady=36)
            self._update_summary()
            return

        busy_state = "disabled" if self.busy else "normal"
        for idx, friend in enumerate(filtered):
            fid = friend["user_id"]
            ptype = friend.get("presence_type", 0)
            dname = friend.get("display_name") or friend.get("username") or str(fid)
            uname = friend.get("username") or ""
            loc = friend.get("last_location") or "Offline"
            gid = friend.get("game_id")

            card = ctk.CTkFrame(
                self.friends_scroll,
                fg_color=theme.CARD_2,
                corner_radius=10,
            )
            card.grid(row=idx, column=0, sticky="ew", padx=6, pady=4)

            # Avatar
            av_img = self._friends_avatar_imgs.get(fid)
            if av_img is None:
                av_img = theme.make_avatar_image(
                    self._avatar_bytes.get(fid),
                    dname,
                    theme.avatar_color(uname or str(fid)),
                    size=36,
                )
                self._friends_avatar_imgs[fid] = av_img
            ctk.CTkLabel(card, text="", image=av_img).pack(side="left", padx=(12, 10), pady=10)

            # Name + location
            info = ctk.CTkFrame(card, fg_color="transparent")
            info.pack(side="left", fill="x", expand=True, pady=8)

            name_row = ctk.CTkFrame(info, fg_color="transparent")
            name_row.pack(anchor="w")
            ctk.CTkLabel(
                name_row, text=dname, font=(self.font, 13, "bold"), text_color=theme.TEXT
            ).pack(side="left")
            if uname and uname.lower() != dname.lower():
                ctk.CTkLabel(
                    name_row,
                    text=f"  @{uname}",
                    font=(self.font, 12),
                    text_color=theme.TEXT_DIM,
                ).pack(side="left")

            meta_row = ctk.CTkFrame(info, fg_color="transparent")
            meta_row.pack(anchor="w", pady=(2, 0))

            if ptype == 2:
                chip_bg, chip_fg, chip_txt = theme.CHIP_RUN_BG, theme.CHIP_RUN_FG, "● In-Game"
            elif ptype == 1:
                chip_bg, chip_fg, chip_txt = theme.CHIP_BLUE_BG, theme.BLUE_FG, "● Online"
            elif ptype == 3:
                chip_bg, chip_fg, chip_txt = theme.CHIP_LCH_BG, theme.CHIP_LCH_FG, "● Studio"
            else:
                chip_bg, chip_fg, chip_txt = theme.CHIP_IDL_BG, theme.CHIP_IDL_FG, "Offline"

            chip = ctk.CTkFrame(meta_row, fg_color=chip_bg, corner_radius=999)
            chip.pack(side="left", padx=(0, 8))
            ctk.CTkLabel(
                chip, text=chip_txt, font=(self.font, 11, "bold"), text_color=chip_fg
            ).pack(padx=8, pady=1)

            if ptype == 2:
                loc_text = f"{loc}  ·  Server {gid[:8]}…" if gid else loc
                ctk.CTkLabel(
                    meta_row,
                    text=loc_text,
                    font=(self.font, 12),
                    text_color=theme.TEXT_DIM,
                ).pack(side="left")

            # Right action button
            if ptype == 2:
                ctk.CTkButton(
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
                    state=busy_state,
                    font=(self.font, 12, "bold"),
                    command=lambda fr=friend: self.join_friend(fr),
                ).pack(side="right", padx=12, pady=10)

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
    def _refresh_saved_servers_view(self):
        for child in self.saved_scroll.winfo_children():
            child.destroy()

        if not self.storage.saved_servers:
            ctk.CTkLabel(
                self.saved_scroll,
                text="No saved servers yet — click 'Save Server' to bookmark a server.",
                font=(self.font, 13),
                text_color=theme.TEXT_DIM,
            ).grid(row=0, column=0, pady=36)
        else:
            busy_state = "disabled" if self.busy else "normal"
            for idx, srv in enumerate(self.storage.saved_servers):
                card = ctk.CTkFrame(
                    self.saved_scroll,
                    fg_color=theme.CARD_2,
                    corner_radius=10,
                )
                card.grid(row=idx, column=0, sticky="ew", padx=6, pady=4)

                info = ctk.CTkFrame(card, fg_color="transparent")
                info.pack(side="left", fill="x", expand=True, padx=14, pady=10)
                ctk.CTkLabel(
                    info, text=srv.name, font=(self.font, 13, "bold"), text_color=theme.TEXT
                ).pack(anchor="w")
                ctk.CTkLabel(
                    info,
                    text=f"Place {srv.place_id} · Job {srv.job_id[:12]}…",
                    font=("Consolas", 11),
                    text_color=theme.TEXT_DIM,
                ).pack(anchor="w", pady=(2, 0))

                btns = ctk.CTkFrame(card, fg_color="transparent")
                btns.pack(side="right", padx=12, pady=10)
                ctk.CTkButton(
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
                    state=busy_state,
                    font=(self.font, 12, "bold"),
                    command=lambda s=srv: self.join_saved_server(s),
                ).pack(side="left", padx=(0, 6))
                ctk.CTkButton(
                    btns,
                    text="",
                    image=theme.make_icon("trash", theme.CHIP_ERR_FG, size=14),
                    width=32,
                    height=32,
                    corner_radius=8,
                    fg_color=theme.CARD,
                    hover_color=theme.CHIP_ERR_BG,
                    command=lambda s=srv: self.remove_saved_server(s),
                ).pack(side="left")

        self._update_summary()

    # ---------- collapsible activity drawer (Idea #8) ----------
    def _toggle_drawer(self):
        self._drawer_collapsed = not self._drawer_collapsed
        if self._drawer_collapsed:
            self.drawer_divider.pack_forget()
            self.drawer_body.pack_forget()
            self.btn_drawer_toggle.configure(
                text=" expand",
                image=theme.make_icon("chevron_up", theme.TEXT_DIM, size=13),
            )
        else:
            self.drawer_divider.pack(fill="x")
            self.drawer_body.pack(fill="x", padx=14, pady=(6, 10))
            self.btn_drawer_toggle.configure(
                text=" collapse",
                image=theme.make_icon("chevron_down", theme.TEXT_DIM, size=13),
            )
            self._refresh_drawer()

    def _set_drawer_filter(self, flt: str):
        self._drawer_filter = flt
        if flt == "all":
            self.btn_filter_all.configure(fg_color=theme.CARD_2, text_color=theme.TEXT, font=(self.font, 12, "bold"))
            self.btn_filter_err.configure(fg_color="transparent", text_color=theme.TEXT_DIM, font=(self.font, 12))
        else:
            self.btn_filter_err.configure(fg_color=theme.CARD_2, text_color=theme.TEXT, font=(self.font, 12, "bold"))
            self.btn_filter_all.configure(fg_color="transparent", text_color=theme.TEXT_DIM, font=(self.font, 12))
        self._refresh_drawer()

    def _refresh_drawer(self):
        if self._drawer_collapsed:
            return
        for child in self.drawer_body.winfo_children():
            child.destroy()

        items = [x for x in self._logs if self._drawer_filter == "all" or x[2] == "err"]
        recent = items[-3:]
        if not recent:
            ctk.CTkLabel(
                self.drawer_body,
                text="No errors recorded." if self._drawer_filter == "err" else "No activity yet.",
                font=(self.font, 12),
                text_color=theme.TEXT_DIM,
            ).pack(anchor="w", pady=2)
            return

        dot_colors = {"ok": theme.GREEN, "warn": theme.AMBER, "err": theme.RED, "info": theme.TEXT_DIM}
        for ts, msg, lvl, acc_id in recent:
            line = ctk.CTkFrame(self.drawer_body, fg_color="transparent")
            line.pack(fill="x", pady=1)
            ctk.CTkLabel(
                line, text=ts, font=("Consolas", 11), text_color=theme.TIME_TEXT
            ).pack(side="left", padx=(0, 8))
            ctk.CTkLabel(
                line, text="●", font=(self.font, 11), text_color=dot_colors.get(lvl, theme.TEXT_DIM)
            ).pack(side="left", padx=(0, 8))
            ctk.CTkLabel(
                line, text=msg, font=("Consolas", 11), text_color=theme.TEXT, anchor="w"
            ).pack(side="left", fill="x", expand=True)

            # Actionable link on cookie errors
            if lvl == "err" and acc_id and ("401" in msg or "cookie" in msg.lower()):
                acc = self._find(acc_id)
                if acc:
                    ctk.CTkButton(
                        line,
                        text="Edit cookie",
                        width=80,
                        height=22,
                        corner_radius=6,
                        fg_color="transparent",
                        hover_color=theme.CARD_2,
                        text_color=theme.BLUE,
                        font=(self.font, 12, "bold"),
                        command=lambda a=acc: self.edit_account(a),
                    ).pack(side="right", padx=(8, 0))

    # ---------- thread-safe messaging ----------
    def post(self, kind: str, *args):
        self.q.put((kind, *args))

    def log(self, msg: str, acc_id: str | None = None):
        self.post("log", msg, acc_id)

    def _drain_queue(self):
        try:
            while True:
                try:
                    kind, *args = self.q.get_nowait()
                except queue.Empty:
                    break
                try:
                    self._handle_msg(kind, args)
                except Exception as e:
                    self._append_log(f"Internal error handling '{kind}': {e.__class__.__name__}: {e}")
        finally:
            if self.root.winfo_exists():
                self.root.after(100, self._drain_queue)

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
            self._refresh_accounts()
        elif kind == "username":
            acc_id, name, user_id = args
            self._set_username(acc_id, name, user_id)
        elif kind == "closing":
            acc_id = args[0]
            with self._pids_lock:
                closed_pid = self.pids.pop(acc_id, None)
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
            else:
                self.job_ids.pop(acc_id, None)
            if srv_count:
                self.server_counts[acc_id] = srv_count
            else:
                self.server_counts.pop(acc_id, None)
            self.status[acc_id] = RUNNING
            self._refresh_accounts()
            if self._active_nav in ("farm", "settings") and "farm" in self._views:
                self._views["farm"].refresh_targets()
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
            self._refresh_accounts()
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
                    self._refresh_games_settings()
                if place_id == self._last_preview_place:
                    self._apply_game_info(info)
            elif place_id == self._last_preview_place:
                self.game_meta_lbl.configure(text="Ready to launch")
        elif kind == "avatar":
            user_id, png_bytes = args
            self._avatar_fetching.discard(user_id)
            if png_bytes:
                self._avatar_bytes[user_id] = png_bytes
                self._avatar_imgs.clear()
                self._refresh_accounts()
        elif kind == "friends_loaded":
            req_id, acc_id, resolved_uid, friends = args
            if req_id != self._friends_req_id:
                return
            self._friends_loading = False
            self._friends_error = None
            self._friends_list = friends
            self._friends_avatar_imgs.clear()
            acc = self._find(acc_id)
            if acc and resolved_uid and acc.user_id != resolved_uid:
                acc.user_id = resolved_uid
                try:
                    self.storage.save()
                except Exception:
                    pass
            if hasattr(self, "btn_refresh_friends"):
                self.btn_refresh_friends.configure(state="normal", text=" Refresh")
            self._refresh_friends_view()
        elif kind == "friends_error":
            req_id, err_msg = args
            if req_id != self._friends_req_id:
                return
            self._friends_loading = False
            self._friends_error = err_msg
            if hasattr(self, "btn_refresh_friends"):
                self.btn_refresh_friends.configure(state="normal", text=" Refresh")
            self.show_toast(err_msg, kind="err")
            self._refresh_friends_view()
        elif kind == "friends_avatars":
            avatar_map = args[0]
            if avatar_map:
                self._avatar_bytes.update(avatar_map)
                self._friends_avatar_imgs.clear()
                if self._active_nav == "friends":
                    self._refresh_friends_view()
        elif kind == "farm_status":
            st = args[0]
            self._views["farm"].on_status(st)
            self.set_farm_running(st.running)
        elif kind == "farm_log":
            msg = args[0]
            self._append_log(f"[Farm] {msg}")
            self._views["farm"].on_log(msg)
        elif kind == "farm_test":
            found, metrics = args[0], args[1]
            self._views["farm"].on_test_result(found, metrics)
        elif kind == "farm_hotkey":
            if not self.farm.available:
                return
            action = args[0] if args else ""
            if action == "toggle":
                was_running = self.farm.is_running()
                now_running = self.farm.toggle()
                if now_running and not was_running:
                    self.show_toast("Farm started (F6)", kind="ok")
                elif was_running and not now_running:
                    self.show_toast("Farm stopped (F6)", kind="info")
            elif action == "estop":
                self.farm.stop(emergency=True)
                self.show_toast("Emergency stop (F8)", kind="warn")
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

        self.full_log_box.configure(state="normal")
        self.full_log_box.insert("end", f"[{ts}] ", "time")
        self.full_log_box.insert("end", f"{msg}\n", tag)
        if int(self.full_log_box.index("end-1c").split(".")[0]) > 2000:
            self.full_log_box.delete("1.0", "500.0")
        self.full_log_box.see("end")
        self.full_log_box.configure(state="disabled")

        self._refresh_drawer()

    def _clear_log(self):
        self._logs.clear()
        self.full_log_box.configure(state="normal")
        self.full_log_box.delete("1.0", "end")
        self.full_log_box.configure(state="disabled")
        self._refresh_drawer()

    def _set_busy(self, busy: bool):
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.btn_launch_all.configure(state=state)
        self.btn_hop.configure(state=state)
        self.btn_rejoin.configure(state=state)
        self._refresh_accounts()
        self._refresh_friends_view()
        self._refresh_saved_servers_view()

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
        self._avatar_imgs.clear()
        self._refresh_accounts()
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
        self._refresh_accounts()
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
        self._refresh_saved_servers_view()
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
            batch_servers: list[dict] | None = None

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
                srv = roblox_api.pick_server(
                    place_id,
                    mode=MODE_RANDOM,
                    hard_exclude=hard_excl | bad_ids,
                    min_free_slots=len(accs),
                    cookie=cookie,
                    bad_ids=bad_ids,
                )
                if srv:
                    shared_job_id = srv["id"]
                    shared_srv_count = f"{srv.get('playing', 0)} / {srv.get('maxPlayers', '?')}"
                    self.log(f"Picked shared server {shared_job_id[:8]}… ({shared_srv_count} players).")
                else:
                    self.log("No public server found with enough free slots; falling back to default join.")
            elif action != "rejoin" and effective_mode in (MODE_RANDOM, MODE_LOWEST):
                sort_order = "Asc" if effective_mode == MODE_LOWEST else "Desc"
                batch_servers = roblox_api.get_public_servers(
                    place_id, sort_order=sort_order, cookie=self._safe_cookie(accs[0])
                )

            for i, acc in enumerate(accs):
                if self._cancel.is_set():
                    self.log("Launch queue cancelled.")
                    break
                if i > 0:
                    self.log(f"Waiting {LAUNCH_DELAY}s before next account...")
                    if self._cancel.wait(LAUNCH_DELAY):
                        self.log("Launch queue cancelled.")
                        break

                target_job_id: str | None = None
                target_follow_uid: int | None = None
                srv_count: str | None = None
                if action == "join_friend":
                    target_job_id = shared_job_id
                    target_follow_uid = shared_follow_uid
                elif action == "join_saved":
                    target_job_id = shared_job_id
                elif action == "rejoin":
                    prev_jid = prev_jobs.get(acc.id)
                    if prev_jid:
                        joinable = roblox_api.is_server_joinable(place_id, prev_jid, self._safe_cookie(acc))
                        if joinable is False:
                            self.log(
                                f"'{acc.label}': previous server {prev_jid[:8]}… is closed/unreachable; joining a new server.",
                                acc_id=acc.id,
                            )
                        else:
                            target_job_id = prev_jid
                elif effective_mode == MODE_SAME:
                    target_job_id = shared_job_id
                    srv_count = shared_srv_count
                elif effective_mode in (MODE_RANDOM, MODE_LOWEST):
                    srv = roblox_api.pick_server(
                        place_id,
                        mode=effective_mode,
                        exclude_ids=soft_excl,
                        hard_exclude=hard_excl | bad_ids,
                        min_free_slots=1,
                        cookie=self._safe_cookie(acc),
                        servers=batch_servers,
                        bad_ids=bad_ids,
                    )
                    if srv:
                        target_job_id = srv["id"]
                        soft_excl.add(target_job_id)
                        srv_count = f"{srv.get('playing', 0)} / {srv.get('maxPlayers', '?')}"
                        self.log(
                            f"'{acc.label}': picked server {target_job_id[:8]}… ({srv_count} players).",
                            acc_id=acc.id,
                        )
                    else:
                        msg = (
                            f"'{acc.label}': no other server available, using default join."
                            if action == "hop"
                            else f"'{acc.label}': no matching server found, using default join."
                        )
                        self.log(msg, acc_id=acc.id)

                if self._cancel.is_set():
                    self.log("Launch queue cancelled.")
                    break
                self._launch_one(
                    acc,
                    place_id,
                    job_id=target_job_id,
                    follow_user_id=target_follow_uid,
                    srv_count=srv_count,
                    friend_name=friend_name if action == "join_friend" else None,
                )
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
    ):
        if self._cancel.is_set():
            return
        self.post("status", acc.id, LAUNCHING)
        try:
            with self._pids_lock:
                old_pid = self.pids.get(acc.id)
            self.log(f"'{acc.label}': requesting auth ticket...", acc_id=acc.id)
            ticket = roblox_api.get_auth_ticket(acc.cookie)

            if self._cancel.is_set():
                self.post("status", acc.id, IDLE)
                return

            if old_pid is not None:
                self.log(f"'{acc.label}': closing existing client (PID {old_pid})...", acc_id=acc.id)
                self.post("closing", acc.id)
                if launcher.close_client(old_pid):
                    if self._cancel.wait(0.5):
                        self.post("status", acc.id, IDLE)
                        return
                else:
                    self.log(f"'{acc.label}': previous PID {old_pid} had already exited.", acc_id=acc.id)

            if self._cancel.is_set():
                self.post("status", acc.id, IDLE)
                return

            before = launcher.get_player_pids()
            launcher.launch(ticket, place_id, job_id=job_id, follow_user_id=follow_user_id)
            self.log(f"'{acc.label}': new client starting...", acc_id=acc.id)
            pid = launcher.wait_for_new_pid(before)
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
            if friend_name:
                srv_info = f", joined {friend_name}"
                toast_msg = f"{acc.label} joined {friend_name}"
            elif job_id:
                srv_info = f", server {job_id[:8]}…"
                toast_msg = f"{acc.label} joined server {job_id[:8]}"
            else:
                srv_info = ""
                toast_msg = f"{acc.label} is running"
            self.log(f"'{acc.label}': running (PID {pid}{srv_info}).", acc_id=acc.id)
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
        changed = False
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
                    changed = True
                acc = self._find(acc_id)
                self._append_log(f"'{acc.label if acc else acc_id}': client exited.", acc_id=acc_id)
        if changed:
            self._refresh_accounts()
        if exited_pids:
            target_closed = False
            target_pid = self.farm.get_target_pid()
            if target_pid is not None and target_pid in exited_pids:
                target_closed = True
                self._handle_client_closed(target_pid)
            if not target_closed and self._active_nav in ("farm", "settings") and "farm" in self._views:
                self._views["farm"].refresh_targets()
