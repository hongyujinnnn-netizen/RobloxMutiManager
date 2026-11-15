"""Roblox-app-like dark theme for ttk widgets."""
from pathlib import Path
import sys
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

ASSETS_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "assets"

THEMES = {
    "dark": {
        "BG": "#191B1D",
        "SURFACE": "#232527",
        "SURFACE_2": "#2D3033",
        "BORDER": "#393B3D",
        "TEXT": "#FFFFFF",
        "TEXT_DIM": "#BDBEBE",
        "TIME_TEXT": "#76787B",
    },
    "light": {
        "BG": "#F2F4F7",
        "SURFACE": "#FFFFFF",
        "SURFACE_2": "#E6E9EE",
        "BORDER": "#D0D5DD",
        "TEXT": "#111827",
        "TEXT_DIM": "#4B5563",
        "TIME_TEXT": "#6B7280",
    },
}

BG = THEMES["light"]["BG"]
SURFACE = THEMES["light"]["SURFACE"]
SURFACE_2 = THEMES["light"]["SURFACE_2"]
BORDER = THEMES["light"]["BORDER"]
TEXT = THEMES["light"]["TEXT"]
TEXT_DIM = THEMES["light"]["TEXT_DIM"]
TIME_TEXT = THEMES["light"]["TIME_TEXT"]
BLUE = "#335FFF"
BLUE_HOVER = "#4A72FF"
GREEN = "#00B06F"
GREEN_HOVER = "#00C77D"
RED = "#E2231A"
RED_HOVER = "#F0453D"
YELLOW = "#F5B400"
PURPLE = "#6C5CE7"
PURPLE_HOVER = "#7E70F0"

STATUS_COLORS = {"Idle": TEXT_DIM, "Launching": YELLOW, "Running": GREEN, "Error": RED}


def _family(root: tk.Misc) -> str:
    available = set(tkfont.families(root))
    return next((f for f in ("Builder Sans", "Gotham", "Segoe UI") if f in available), "TkDefaultFont")


def apply_theme(root: tk.Tk, mode: str = "light") -> str:
    global BG, SURFACE, SURFACE_2, BORDER, TEXT, TEXT_DIM, TIME_TEXT
    pal = THEMES.get(mode, THEMES["light"])
    BG = pal["BG"]
    SURFACE = pal["SURFACE"]
    SURFACE_2 = pal["SURFACE_2"]
    BORDER = pal["BORDER"]
    TEXT = pal["TEXT"]
    TEXT_DIM = pal["TEXT_DIM"]
    TIME_TEXT = pal["TIME_TEXT"]
    STATUS_COLORS["Idle"] = TEXT_DIM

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
    s.configure("CardBorder.TFrame", background=BORDER)
    s.configure("Pill.TFrame", background=SURFACE)
    s.configure("TLabel", background=BG, foreground=TEXT)
    s.configure("Card.TLabel", background=SURFACE, foreground=TEXT)
    s.configure("Dim.TLabel", background=SURFACE, foreground=TEXT_DIM, font=(fam, 9))
    s.configure("Micro.TLabel", background=SURFACE, foreground=TEXT_DIM, font=(fam, 8, "bold"))
    s.configure("Pill.TLabel", background=SURFACE, foreground=TEXT_DIM, font=(fam, 9, "bold"))
    s.configure("Title.TLabel", background=BG, foreground=TEXT, font=(fam, 18, "bold"))
    s.configure("Subtitle.TLabel", background=BG, foreground=TEXT_DIM, font=(fam, 10))
    s.configure("Section.TLabel", background=BG, foreground=TEXT, font=(fam, 12, "bold"))
    s.configure("Count.TLabel", background=BG, foreground=TEXT_DIM, font=(fam, 10))

    def button(name, bg, hover, fg="#FFFFFF", bold=True, pad=(14, 7), size=10):
        s.configure(name, background=bg, foreground=fg, borderwidth=0, padding=pad,
                    font=(fam, size, "bold" if bold else "normal"), lightcolor=bg, darkcolor=bg)
        s.map(name, background=[("disabled", BORDER), ("pressed", bg), ("active", hover)],
              foreground=[("disabled", TEXT_DIM)],
              lightcolor=[("active", hover)], darkcolor=[("active", hover)])

    button("TButton", SURFACE_2, BORDER, fg=TEXT, bold=False)
    button("Small.TButton", SURFACE_2, BORDER, fg=TEXT, bold=False, pad=(10, 4), size=9)
    button("Play.TButton", GREEN, GREEN_HOVER)
    button("Primary.TButton", BLUE, BLUE_HOVER)
    button("Hop.TButton", PURPLE, PURPLE_HOVER)
    button("Danger.TButton", RED, RED_HOVER)

    s.configure("TEntry", fieldbackground=SURFACE_2, foreground=TEXT, insertcolor=TEXT,
                bordercolor=BORDER, padding=6)
    s.map("TEntry", bordercolor=[("focus", BLUE)])
    s.configure("TCombobox", fieldbackground=SURFACE_2, background=SURFACE_2, foreground=TEXT,
                arrowcolor=TEXT, bordercolor=BORDER, padding=6, insertcolor=TEXT)
    s.map("TCombobox", fieldbackground=[("readonly", SURFACE_2)], bordercolor=[("focus", BLUE)],
          selectbackground=[("focus", SURFACE_2)], selectforeground=[("focus", TEXT)])

    s.configure("Card.TCheckbutton", background=SURFACE, foreground=TEXT, indicatorbackground=SURFACE_2,
                indicatorforeground=GREEN, font=(fam, 10))
    s.map("Card.TCheckbutton", background=[("active", SURFACE)], foreground=[("active", TEXT)],
          indicatorbackground=[("selected", BLUE), ("active", SURFACE_2)])

    s.configure("Treeview", background=SURFACE, fieldbackground=SURFACE, foreground=TEXT,
                rowheight=34, borderwidth=0, font=(fam, 10))
    s.map("Treeview", background=[("selected", BLUE)], foreground=[("selected", "#FFFFFF")])
    s.configure("Treeview.Heading", background=SURFACE_2, foreground=TEXT_DIM, borderwidth=0,
                font=(fam, 9, "bold"), padding=(10, 8))
    s.map("Treeview.Heading", background=[("active", SURFACE_2)])
    s.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])  # drop the default border

    s.configure("Vertical.TScrollbar", background=BORDER, troughcolor=SURFACE, borderwidth=0,
                bordercolor=SURFACE, lightcolor=BORDER, darkcolor=BORDER, arrowcolor=TEXT_DIM,
                gripcount=0, arrowsize=12)
    s.map("Vertical.TScrollbar", background=[("active", TEXT_DIM)])
    dark_title_bar(root, dark=(mode == "dark"))
    return fam


def make_card(parent: tk.Misc, padding: int | tuple[int, int] = 14) -> tuple[ttk.Frame, ttk.Frame]:
    """Creates a 1px bordered card: returns (outer_border_frame, inner_card_frame)."""
    outer = ttk.Frame(parent, style="CardBorder.TFrame", padding=1)
    inner = ttk.Frame(outer, style="Card.TFrame", padding=padding)
    inner.pack(fill="both", expand=True)
    return outer, inner


def dark_title_bar(win: tk.Misc, dark: bool = True) -> None:
    """Ask Windows 10/11 to draw this window's title bar in dark or light mode (ignored on older builds)."""
    try:
        import ctypes
        win.update_idletasks()
        hwnd = int(win.wm_frame(), 16)
        value = ctypes.c_int(1 if dark else 0)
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
