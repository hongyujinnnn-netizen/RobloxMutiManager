"""Borderless floating dropdown menu widget."""

from __future__ import annotations

import tkinter as tk

import customtkinter as ctk

from rbx_manager.ui.themes import base as theme
from .tooltip import _Tooltip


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
