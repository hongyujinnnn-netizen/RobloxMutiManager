"""Roblox-app-like dark theme for ttk widgets."""
from pathlib import Path
import sys
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

ASSETS_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "assets"

BG = "#191B1D"         # window background
SURFACE = "#232527"    # cards / panels
SURFACE_2 = "#2D3033"  # inputs, hover
BORDER = "#393B3D"
TEXT = "#FFFFFF"
TEXT_DIM = "#BDBEBE"
BLUE = "#335FFF"
BLUE_HOVER = "#4A72FF"
GREEN = "#00B06F"
GREEN_HOVER = "#00C77D"
RED = "#E2231A"
RED_HOVER = "#F0453D"
YELLOW = "#F5B400"

STATUS_COLORS = {"Idle": TEXT_DIM, "Launching": YELLOW, "Running": GREEN, "Error": RED}


def _family(root: tk.Misc) -> str:
    available = set(tkfont.families(root))
    return next((f for f in ("Builder Sans", "Gotham", "Segoe UI") if f in available), "TkDefaultFont")


def apply_theme(root: tk.Tk) -> str:
    fam = _family(root)
    root.configure(bg=BG)
    # Combobox dropdown lists are plain Tk listboxes, styled via the option database.
    root.option_add("*TCombobox*Listbox.background", SURFACE_2)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", BLUE)
    root.option_add("*TCombobox*Listbox.font", (fam, 10))

    s = ttk.Style(root)
    s.theme_use("clam")  # clam honours custom colours; the native Windows theme doesn't
    s.configure(".", background=BG, foreground=TEXT, font=(fam, 10), bordercolor=BORDER,
                focuscolor=BLUE, troughcolor=SURFACE, lightcolor=SURFACE, darkcolor=SURFACE)

    s.configure("TFrame", background=BG)
    s.configure("Card.TFrame", background=SURFACE)
    s.configure("TLabel", background=BG, foreground=TEXT)
    s.configure("Card.TLabel", background=SURFACE, foreground=TEXT)
    s.configure("Dim.TLabel", background=SURFACE, foreground=TEXT_DIM, font=(fam, 9))
    s.configure("Title.TLabel", background=BG, foreground=TEXT, font=(fam, 18, "bold"))
    s.configure("Subtitle.TLabel", background=BG, foreground=TEXT_DIM, font=(fam, 10))
    s.configure("Section.TLabel", background=BG, foreground=TEXT, font=(fam, 12, "bold"))

    def button(name, bg, hover, fg=TEXT, bold=True):
        s.configure(name, background=bg, foreground=fg, borderwidth=0, padding=(16, 8),
                    font=(fam, 10, "bold" if bold else "normal"), lightcolor=bg, darkcolor=bg)
        s.map(name, background=[("disabled", BORDER), ("pressed", bg), ("active", hover)],
              foreground=[("disabled", TEXT_DIM)],
              lightcolor=[("active", hover)], darkcolor=[("active", hover)])

    button("TButton", SURFACE_2, BORDER, bold=False)
    button("Play.TButton", GREEN, GREEN_HOVER)
    button("Primary.TButton", BLUE, BLUE_HOVER)
    button("Danger.TButton", RED, RED_HOVER)

    s.configure("TEntry", fieldbackground=SURFACE_2, foreground=TEXT, insertcolor=TEXT,
                bordercolor=BORDER, padding=6)
    s.map("TEntry", bordercolor=[("focus", BLUE)])
    s.configure("TCombobox", fieldbackground=SURFACE_2, background=SURFACE_2, foreground=TEXT,
                arrowcolor=TEXT, bordercolor=BORDER, padding=6, insertcolor=TEXT)
    s.map("TCombobox", fieldbackground=[("readonly", SURFACE_2)], bordercolor=[("focus", BLUE)],
          selectbackground=[("focus", SURFACE_2)], selectforeground=[("focus", TEXT)])

    s.configure("Treeview", background=SURFACE, fieldbackground=SURFACE, foreground=TEXT,
                rowheight=36, borderwidth=0, font=(fam, 10))
    s.map("Treeview", background=[("selected", BLUE)], foreground=[("selected", TEXT)])
    s.configure("Treeview.Heading", background=BG, foreground=TEXT_DIM, borderwidth=0,
                font=(fam, 9, "bold"), padding=(8, 6))
    s.map("Treeview.Heading", background=[("active", BG)])
    s.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])  # drop the default border

    s.configure("Vertical.TScrollbar", background=BORDER, troughcolor=SURFACE, borderwidth=0,
                bordercolor=SURFACE, lightcolor=BORDER, darkcolor=BORDER, arrowcolor=TEXT_DIM,
                gripcount=0, arrowsize=12)
    s.map("Vertical.TScrollbar", background=[("active", TEXT_DIM)])
    return fam


def dark_title_bar(win: tk.Misc) -> None:
    """Ask Windows 10/11 to draw this window's title bar in dark mode (ignored on older builds)."""
    try:
        import ctypes
        win.update_idletasks()
        hwnd = int(win.wm_frame(), 16)
        value = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (20 on new builds, 19 on early Win10)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), 4) == 0:
                break
    except Exception:
        pass


def apply_window_icon(win: tk.Misc) -> None:
    ico = ASSETS_DIR / "icon.ico"
    if ico.exists():
        try:
            win.iconbitmap(default=str(ico))
        except Exception:
            pass


def draw_logo(parent: tk.Misc, size: int = 42) -> tk.Widget:
    """Renders the custom app logo PNG in the header (with a vector fallback)."""
    png = ASSETS_DIR / "header_logo.png"
    if png.exists():
        try:
            img = tk.PhotoImage(file=str(png))
            lbl = tk.Label(parent, image=img, bg=BG, borderwidth=0, highlightthickness=0)
            lbl.image = img  # keep reference alive
            return lbl
        except Exception:
            pass
    c = tk.Canvas(parent, width=size, height=size, bg=BG, highlightthickness=0)
    m, inner = size * 0.12, size * 0.36
    c.create_polygon(size * 0.30, m, size - m, size * 0.30, size * 0.70, size - m, m, size * 0.70,
                     fill=TEXT, outline="")
    c.create_rectangle(inner + 2, inner + 2, size - inner - 2, size - inner - 2, fill=BG, outline="")
    return c
