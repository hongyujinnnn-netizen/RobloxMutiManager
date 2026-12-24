"""Modal dialog for saving a Roblox server (private or public job ID)."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

from rbx_manager.roblox import launcher
from rbx_manager.storage.app_storage import SavedGame, SavedServer
from rbx_manager.ui.themes import base as theme
from ..widgets.common import _bind_text_context_menus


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
