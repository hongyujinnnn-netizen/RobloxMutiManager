"""Lightweight hover tooltip widget for CustomTkinter controls."""

from __future__ import annotations

import tkinter as tk

from rbx_manager.ui.themes import base as theme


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
