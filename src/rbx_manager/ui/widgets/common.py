"""Shared UI constants, formatting helpers, and text-input context menu utilities."""

from __future__ import annotations

import os
import time
import tkinter as tk

from rbx_manager.ui.themes import base as theme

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
