"""Modal dialog for adding or editing a saved Roblox game."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

from rbx_manager.roblox import launcher
from rbx_manager.storage.app_storage import SavedGame
from rbx_manager.ui.themes import base as theme
from ..widgets.common import _bind_text_context_menus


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
