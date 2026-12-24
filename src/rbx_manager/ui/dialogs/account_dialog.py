"""Modal dialog for adding or editing a Roblox account."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

from rbx_manager.storage.app_storage import Account
from rbx_manager.ui.themes import base as theme
from ..widgets.common import _bind_text_context_menus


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
