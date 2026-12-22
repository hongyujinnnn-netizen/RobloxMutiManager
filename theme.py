"""Modern CustomTkinter design tokens, Windows dark title bar, and Pillow image helpers."""
import hashlib
import io
import math
import os
from pathlib import Path
import sys
import tkinter as tk
from tkinter import font as tkfont

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageFont


def _resolve_assets_dir() -> Path:
    active_env = os.environ.get("RMM_ACTIVE_APP_DIR")
    if active_env:
        cand = Path(active_env) / "assets"
        if cand.is_dir():
            return cand
    local_cand = Path(__file__).resolve().parent / "assets"
    if local_cand.is_dir():
        return local_cand
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "assets"


ASSETS_DIR = _resolve_assets_dir()

# (light_hex, dark_hex) semantic tokens matching the redesign mockup
BG = ("#F5F6F8", "#0F1115")
SIDE = ("#FFFFFF", "#14171C")
CARD = ("#FFFFFF", "#1A1D23")
CARD_2 = ("#F0F2F5", "#22262E")
HOVER = ("#E9EDF2", "#262B35")
BORDER = ("#E3E6EB", "#2A2F38")
TEXT = ("#111827", "#E8EAED")
TEXT_DIM = ("#6B7280", "#9AA0A8")
TIME_TEXT = ("#6B7280", "#767D88")

BLUE = "#3B82F6"
BLUE_HOVER = "#2563EB"
GREEN = "#22C55E"
GREEN_HOVER = "#16A34A"
AMBER = "#F59E0B"
AMBER_HOVER = "#D97706"
RED = "#EF4444"
RED_HOVER = "#DC2626"
PURPLE = "#8B5CF6"
PURPLE_HOVER = "#7C3AED"
CYAN = "#0EA5E9"
CYAN_HOVER = "#0284C7"
TEAL = "#10B981"

# Adaptive semantic icon & action foreground/background tokens (light_hex, dark_hex)
BLUE_FG = ("#2563EB", "#60A5FA")
CHIP_BLUE_BG = ("#DBEAFE", "#152642")
CYAN_FG = ("#0284C7", "#38BDF8")
CHIP_CYAN_BG = ("#E0F2FE", "#11283B")
PURPLE_FG = ("#7C3AED", "#A78BFA")
CHIP_PURPLE_BG = ("#EDE9FE", "#231B38")
TEAL_FG = ("#059669", "#34D399")
CHIP_TEAL_BG = ("#D1FAE5", "#112A24")

# Tinted status chip backgrounds (light_hex, dark_hex)
CHIP_RUN_BG = ("#DCFCE7", "#142B1E")
CHIP_RUN_FG = ("#15803D", "#4ADE80")
CHIP_LCH_BG = ("#FEF3C7", "#2D2312")
CHIP_LCH_FG = ("#B45309", "#FBBF24")
CHIP_ERR_BG = ("#FEE2E2", "#2F171A")
CHIP_ERR_FG = ("#B91C1C", "#F87171")
CHIP_IDL_BG = ("#F0F2F5", "#22262E")
CHIP_IDL_FG = ("#4B5563", "#9AA0A8")

AVATAR_PALETTE = (
    "#3B82F6",
    "#8B5CF6",
    "#EC4899",
    "#F59E0B",
    "#14B8A6",
    "#6366F1",
    "#0EA5E9",
    "#10B981",
)

# Christmas ("Holiday") skin palette
XMAS_RED = "#B8323A"
XMAS_RED_HOVER = "#9E2930"
XMAS_BURGUNDY = "#8E2A35"
XMAS_BURGUNDY_HOVER = "#78222C"
XMAS_GOLD = "#C9963B"
XMAS_GOLD_HOVER = "#B58430"
XMAS_GOLD_TEXT = "#141A17"
XMAS_SEG_BG = "#1B2B25"
XMAS_GREEN = "#2E7D52"
XMAS_GREEN_HOVER = "#266B46"
XMAS_ICE = "#2F5266"
XMAS_ICE_HOVER = "#274557"
XMAS_ICE_FG = "#BFE3F2"
SNOW = "#F7FBFF"
SNOW_SHADE = "#D9E6EE"
XMAS_CHIP_RUN_BORDER = "#22C55E"
XMAS_CHIP_IDL_BORDER = "#3B6475"
XMAS_CHIP_LCH_BORDER = "#C9963B"
XMAS_CHIP_ERR_BORDER = "#B8323A"

CURRENT_MODE = "dark"
CURRENT_SKIN = "default"

_DEFAULT_DARK_TOKENS: dict[str, tuple[str, str]] = {
    "BG": BG,
    "SIDE": SIDE,
    "CARD": CARD,
    "CARD_2": CARD_2,
    "HOVER": HOVER,
    "BORDER": BORDER,
    "TEXT": TEXT,
    "TEXT_DIM": TEXT_DIM,
    "TIME_TEXT": TIME_TEXT,
    "CHIP_BLUE_BG": CHIP_BLUE_BG,
    "CHIP_CYAN_BG": CHIP_CYAN_BG,
    "CHIP_PURPLE_BG": CHIP_PURPLE_BG,
    "CHIP_TEAL_BG": CHIP_TEAL_BG,
    "CHIP_RUN_BG": CHIP_RUN_BG,
    "CHIP_RUN_FG": CHIP_RUN_FG,
    "CHIP_LCH_BG": CHIP_LCH_BG,
    "CHIP_LCH_FG": CHIP_LCH_FG,
    "CHIP_ERR_BG": CHIP_ERR_BG,
    "CHIP_ERR_FG": CHIP_ERR_FG,
    "CHIP_IDL_BG": CHIP_IDL_BG,
    "CHIP_IDL_FG": CHIP_IDL_FG,
}

_XMAS_DARK_OVERRIDES: dict[str, str] = {
    "BG": "#0F1916",
    "SIDE": "#0F1916",
    "CARD": "#14221D",
    "CARD_2": "#1A2B25",
    "HOVER": "#20362E",
    "BORDER": "#2B4239",
    "TEXT": "#F1F5F2",
    "TEXT_DIM": "#9FB5AA",
    "TIME_TEXT": "#7C978B",
    "CHIP_BLUE_BG": "#163042",
    "CHIP_CYAN_BG": "#15303F",
    "CHIP_PURPLE_BG": "#261E3C",
    "CHIP_TEAL_BG": "#123228",
    "CHIP_RUN_BG": "#123A25",
    "CHIP_RUN_FG": "#4ADE80",
    "CHIP_LCH_BG": "#3A2A10",
    "CHIP_LCH_FG": "#F2B33D",
    "CHIP_ERR_BG": "#3A1515",
    "CHIP_ERR_FG": "#F87171",
    "CHIP_IDL_BG": "#1C3340",
    "CHIP_IDL_FG": "#BFE3F2",
}


def is_xmas() -> bool:
    """Return True when the Christmas skin is active."""
    return CURRENT_SKIN == "christmas"


def apply_skin(skin: str = "default") -> str:
    """Switch active skin ('default' | 'christmas') by updating dark-side token tuples."""
    global CURRENT_SKIN
    target = "christmas" if str(skin or "").strip().lower() == "christmas" else "default"
    CURRENT_SKIN = target
    g = globals()
    for name, orig in _DEFAULT_DARK_TOKENS.items():
        if target == "christmas" and name in _XMAS_DARK_OVERRIDES:
            g[name] = (orig[0], _XMAS_DARK_OVERRIDES[name])
        else:
            g[name] = orig
    _ICON_CACHE.clear()
    return CURRENT_SKIN


def accent(role: str) -> str:
    """Return semantic accent fill hex for the current skin."""
    if is_xmas():
        mapping = {
            "primary": XMAS_RED,
            "danger": XMAS_RED,
            "launch": XMAS_GREEN,
            "rejoin": XMAS_ICE,
            "hop": XMAS_BURGUNDY,
            "segment_selected": XMAS_GOLD,
            "segment_selected_text": XMAS_GOLD_TEXT,
            "nav_active": XMAS_RED,
        }
    else:
        mapping = {
            "primary": BLUE,
            "danger": RED,
            "launch": GREEN,
            "rejoin": CYAN,
            "hop": PURPLE,
            "segment_selected": BLUE,
            "segment_selected_text": "#FFFFFF",
            "nav_active": BLUE,
        }
    return mapping.get(role, XMAS_RED if is_xmas() else BLUE)


def accent_hover(role: str) -> str:
    """Return semantic accent hover hex for the current skin."""
    if is_xmas():
        mapping = {
            "primary": XMAS_RED_HOVER,
            "danger": XMAS_RED_HOVER,
            "launch": XMAS_GREEN_HOVER,
            "rejoin": XMAS_ICE_HOVER,
            "hop": XMAS_BURGUNDY_HOVER,
            "segment_selected": XMAS_GOLD_HOVER,
            "nav_active": XMAS_RED_HOVER,
        }
    else:
        mapping = {
            "primary": BLUE_HOVER,
            "danger": RED_HOVER,
            "launch": GREEN_HOVER,
            "rejoin": CYAN_HOVER,
            "hop": PURPLE_HOVER,
            "segment_selected": BLUE_HOVER,
            "nav_active": BLUE_HOVER,
        }
    return mapping.get(role, XMAS_RED_HOVER if is_xmas() else BLUE_HOVER)


def resolve(token: tuple[str, str] | str, mode: str | None = None) -> str:
    """Resolve a (light, dark) color tuple to a single hex string for plain tk widgets."""
    if isinstance(token, str):
        return token
    m = mode or CURRENT_MODE
    return token[1] if m == "dark" else token[0]


def pick_font_family(root: tk.Misc) -> str:
    """Select Segoe UI Variable on Win11, falling back to Segoe UI / TkDefaultFont."""
    try:
        available = set(tkfont.families(root))
    except Exception:
        return "Segoe UI"
    for name in ("Segoe UI Variable", "Segoe UI Variable Text", "Segoe UI", "Builder Sans"):
        if name in available:
            return name
    return "Segoe UI"


def apply_theme(root: tk.Misc, mode: str = "dark") -> str:
    """Apply CustomTkinter appearance mode and Windows DWM dark title bar."""
    global CURRENT_MODE
    CURRENT_MODE = "dark" if (is_xmas() or mode == "dark") else "light"
    ctk.set_appearance_mode(CURRENT_MODE)
    dark_title_bar(root, dark=(CURRENT_MODE == "dark"))
    return pick_font_family(root)


def dark_title_bar(win: tk.Misc, dark: bool = True) -> None:
    """Ask Windows 10/11 to draw this window's title bar in dark or light mode."""
    try:
        import ctypes
        if not win.winfo_ismapped():
            win.update_idletasks()
        hwnd = int(win.wm_frame(), 16)
        value = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), 4) == 0:
                break
    except Exception:
        pass


def apply_window_icon(win: tk.Misc) -> None:
    if is_xmas():
        for name in ("header_logo.png", "logo.png"):
            p = ASSETS_DIR / name
            if p.exists():
                try:
                    import theme_xmas
                    from PIL import ImageTk

                    src = Image.open(p).convert("RGBA").resize((32, 32), Image.Resampling.LANCZOS)
                    dec = theme_xmas.decorate_avatar(src, style="hat").resize((32, 32), Image.Resampling.LANCZOS)
                    photo = ImageTk.PhotoImage(dec)
                    win.iconphoto(True, photo)
                    setattr(win, "_xmas_icon_photo", photo)
                    return
                except Exception:
                    break
    ico = ASSETS_DIR / "icon.ico"
    if ico.exists():
        try:
            win.iconbitmap(default=str(ico))
        except Exception:
            pass


def avatar_color(seed: str) -> str:
    digest = hashlib.md5(seed.encode("utf-8", errors="ignore")).digest()
    return AVATAR_PALETTE[digest[0] % len(AVATAR_PALETTE)]


def _load_pil_font(px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for fname in ("seguisb.ttf", "segoeuib.ttf", "arialbd.ttf", "segoeui.ttf"):
        try:
            return ImageFont.truetype(fname, px)
        except OSError:
            continue
    return ImageFont.load_default()


def _circle_mask(size: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    draw.ellipse((0, 0, size - 1, size - 1), fill=255)
    return mask


def _rounded_mask(size: int, radius: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    return mask


def make_avatar_image(
    png_bytes: bytes | None,
    initial: str,
    color_hex: str,
    size: int = 36,
    *,
    seed: str = "",
    decorate: bool = True,
) -> ctk.CTkImage:
    """Build a crisp circular CTkImage from Roblox headshot bytes or a colored-initial fallback."""
    scale = 2
    s = size * scale
    base_img: Image.Image | None = None
    if png_bytes:
        try:
            src = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
            src = src.resize((s, s), Image.Resampling.LANCZOS)
            bg = Image.new("RGBA", (s, s), color_hex)
            bg.alpha_composite(src)
            out = Image.new("RGBA", (s, s), (0, 0, 0, 0))
            out.paste(bg, (0, 0), _circle_mask(s))
            base_img = out.resize((size, size), Image.Resampling.LANCZOS)
        except Exception:
            base_img = None

    if base_img is None:
        canvas = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        draw = ImageDraw.Draw(canvas)
        draw.ellipse((0, 0, s - 1, s - 1), fill=color_hex)
        ch = (initial.strip()[:1] or "?").upper()
        font = _load_pil_font(int(s * 0.44))
        bbox = draw.textbbox((0, 0), ch, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text(((s - tw) / 2 - bbox[0], (s - th) / 2 - bbox[1]), ch, fill="#FFFFFF", font=font)
        base_img = canvas.resize((size, size), Image.Resampling.LANCZOS)

    if decorate and is_xmas():
        try:
            import theme_xmas

            style = theme_xmas.avatar_style_for_seed(seed or initial)
            dec = theme_xmas.decorate_avatar(base_img, style=style)
            return ctk.CTkImage(light_image=dec, dark_image=dec, size=dec.size)
        except Exception:
            pass

    return ctk.CTkImage(light_image=base_img, dark_image=base_img, size=(size, size))


def make_game_icon(png_bytes: bytes | None, size: int = 48) -> ctk.CTkImage:
    """Build a rounded-square game icon CTkImage (with a crisp geometric fallback)."""
    scale = 2
    s = size * scale
    rad = int(10 * scale)
    if png_bytes:
        try:
            src = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
            src = src.resize((s, s), Image.Resampling.LANCZOS)
            out = Image.new("RGBA", (s, s), (0, 0, 0, 0))
            out.paste(src, (0, 0), _rounded_mask(s, rad))
            img = out.resize((size, size), Image.Resampling.LANCZOS)
            return ctk.CTkImage(light_image=img, dark_image=img, size=(size, size))
        except Exception:
            pass

    canvas = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((0, 0, s - 1, s - 1), radius=rad, fill="#2563EB")
    # Stylized diamond emblem
    cx, cy = s // 2, s // 2
    r_out, r_in = int(s * 0.30), int(s * 0.13)
    draw.polygon(
        [(cx, cy - r_out), (cx + r_out, cy), (cx, cy + r_out), (cx - r_out, cy)],
        fill="#FFFFFF",
    )
    draw.polygon(
        [(cx, cy - r_in), (cx + r_in, cy), (cx, cy + r_in), (cx - r_in, cy)],
        fill="#2563EB",
    )
    img = canvas.resize((size, size), Image.Resampling.LANCZOS)
    return ctk.CTkImage(light_image=img, dark_image=img, size=(size, size))


def make_brand_logo(size: int = 34) -> ctk.CTkImage:
    """Load the custom app logo PNG as a CTkImage, or draw a sleek rounded badge."""
    for name in ("header_logo.png", "logo.png"):
        p = ASSETS_DIR / name
        if p.exists():
            try:
                img = Image.open(p).convert("RGBA")
                return ctk.CTkImage(light_image=img, dark_image=img, size=(size, size))
            except Exception:
                pass
    return make_game_icon(None, size=size)


_ICON_CACHE: dict[tuple[str, str, str, int], ctk.CTkImage] = {}


def _draw_round_polyline(
    draw: ImageDraw.ImageDraw,
    pts: list[tuple[float, float]],
    color: str,
    width: int,
) -> None:
    """Draw a polyline with smooth rounded line-caps and rounded joins."""
    if len(pts) >= 2:
        draw.line(pts, fill=color, width=width, joint="curve")
    r = width / 2.0
    for x, y in pts:
        draw.ellipse((x - r, y - r, x + r, y + r), fill=color)


def _arc_points(
    cx: float,
    cy: float,
    radius: float,
    start_deg: float,
    end_deg: float,
    steps: int = 44,
) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for i in range(steps + 1):
        deg = start_deg + (end_deg - start_deg) * (i / steps)
        rad = math.radians(deg)
        pts.append((cx + radius * math.cos(rad), cy + radius * math.sin(rad)))
    return pts


def _render_vector_icon(name: str, color: str, size: int) -> Image.Image:
    """Render a 4x supersampled Lucide-style vector icon to a crisp RGBA PIL image."""
    scale = 4
    s = size * scale
    w = max(2, int(round(s * 0.115)))
    canvas = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    def p(nx: float, ny: float) -> tuple[float, float]:
        return (nx * s, ny * s)

    def poly(norm_pts: list[tuple[float, float]], stroke: int = w) -> None:
        _draw_round_polyline(draw, [p(x, y) for x, y in norm_pts], color, stroke)

    if name == "blank":
        pass

    elif name == "dot":
        r = s * 0.20
        cx, cy = s * 0.50, s * 0.50
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=color)

    elif name in ("rejoin", "refresh"):
        # Circular clockwise refresh arrow (Lucide rotate-cw style)
        arc = _arc_points(s * 0.50, s * 0.50, s * 0.32, 32, 336, steps=48)
        _draw_round_polyline(draw, arc, color, w)
        # Arrowhead anchored at the top-right end of the arc (336 deg -> ~(0.79, 0.37))
        poly([(0.80, 0.15), (0.80, 0.37), (0.58, 0.37)], stroke=w)

    elif name in ("hop", "swap"):
        # Dual opposite server-hop arrows with crisp chevrons
        poly([(0.16, 0.33), (0.80, 0.33)], stroke=w)
        poly([(0.63, 0.16), (0.81, 0.33), (0.63, 0.50)], stroke=w)
        poly([(0.84, 0.67), (0.20, 0.67)], stroke=w)
        poly([(0.37, 0.50), (0.19, 0.67), (0.37, 0.84)], stroke=w)

    elif name in ("play", "launch"):
        # Rounded filled play triangle
        tri = [p(0.27, 0.21), p(0.79, 0.50), p(0.27, 0.79), p(0.27, 0.21)]
        draw.polygon(tri[:3], fill=color)
        _draw_round_polyline(draw, tri, color, max(2, int(w * 0.85)))

    elif name in ("plus", "add"):
        poly([(0.22, 0.50), (0.78, 0.50)], stroke=w)
        poly([(0.50, 0.22), (0.50, 0.78)], stroke=w)

    elif name in ("edit", "pen"):
        # Modern angled pen / pencil
        poly(
            [
                (0.66, 0.16),
                (0.84, 0.34),
                (0.38, 0.80),
                (0.16, 0.84),
                (0.20, 0.62),
                (0.66, 0.16),
            ],
            stroke=max(2, int(w * 0.92)),
        )
        poly([(0.54, 0.28), (0.72, 0.46)], stroke=max(2, int(w * 0.88)))

    elif name == "close":
        poly([(0.25, 0.25), (0.75, 0.75)], stroke=w)
        poly([(0.75, 0.25), (0.25, 0.75)], stroke=w)

    elif name == "trash":
        sw = max(2, int(w * 0.90))
        poly([(0.18, 0.27), (0.82, 0.27)], stroke=sw)
        poly([(0.37, 0.27), (0.39, 0.16), (0.61, 0.16), (0.63, 0.27)], stroke=sw)
        poly([(0.26, 0.27), (0.30, 0.83), (0.70, 0.83), (0.74, 0.27)], stroke=sw)
        poly([(0.43, 0.43), (0.44, 0.68)], stroke=sw)
        poly([(0.57, 0.43), (0.56, 0.68)], stroke=sw)

    elif name == "more":
        r = s * 0.085
        for nx in (0.23, 0.50, 0.77):
            cx, cy = nx * s, 0.50 * s
            draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=color)

    elif name == "chevron_down":
        poly([(0.25, 0.38), (0.50, 0.63), (0.75, 0.38)], stroke=w)

    elif name == "chevron_up":
        poly([(0.25, 0.62), (0.50, 0.37), (0.75, 0.62)], stroke=w)

    elif name == "star":
        cx, cy = s * 0.50, s * 0.52
        r_out, r_in = s * 0.35, s * 0.16
        pts: list[tuple[float, float]] = []
        for i in range(10):
            ang = math.radians(-90 + i * 36)
            r = r_out if i % 2 == 0 else r_in
            pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
        pts.append(pts[0])
        draw.polygon(pts[:-1], fill=color)
        _draw_round_polyline(draw, pts, color, max(2, int(w * 0.65)))

    elif name == "check":
        poly([(0.20, 0.52), (0.41, 0.73), (0.80, 0.27)], stroke=w)

    elif name == "shield_check":
        arc = _arc_points(s * 0.50, s * 0.50, s * 0.37, 0, 360, steps=56)
        _draw_round_polyline(draw, arc, color, max(2, int(w * 0.88)))
        poly([(0.34, 0.51), (0.45, 0.63), (0.67, 0.38)], stroke=max(2, int(w * 0.90)))

    elif name == "clock":
        arc = _arc_points(s * 0.50, s * 0.55, s * 0.31, 0, 360, steps=56)
        _draw_round_polyline(draw, arc, color, max(2, int(w * 0.90)))
        poly([(0.40, 0.13), (0.60, 0.13)], stroke=max(2, int(w * 0.90)))
        poly([(0.50, 0.13), (0.50, 0.24)], stroke=max(2, int(w * 0.90)))
        poly([(0.50, 0.40), (0.50, 0.55), (0.62, 0.63)], stroke=max(2, int(w * 0.90)))

    elif name in ("settings", "nav_settings"):
        sw = max(2, int(w * 0.88))
        poly([(0.16, 0.33), (0.84, 0.33)], stroke=sw)
        poly([(0.16, 0.67), (0.84, 0.67)], stroke=sw)
        r = s * 0.115
        for nx, ny in ((0.62, 0.33), (0.38, 0.67)):
            cx, cy = nx * s, ny * s
            draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=color)

    elif name == "nav_accounts":
        sw = max(2, int(w * 0.90))
        head = _arc_points(s * 0.50, s * 0.32, s * 0.16, 0, 360, steps=40)
        _draw_round_polyline(draw, head, color, sw)
        shoulders = _arc_points(s * 0.50, s * 0.84, s * 0.28, 195, 345, steps=32)
        _draw_round_polyline(draw, shoulders, color, sw)

    elif name == "nav_farm":
        sw = max(2, int(w * 0.90))
        poly([(0.50, 0.86), (0.50, 0.45)], stroke=sw)
        r_leaf = s * 0.32
        r_top = _arc_points(s * 0.82, s * 0.52, r_leaf, 180, 270, steps=24)
        r_bot = _arc_points(s * 0.50, s * 0.20, r_leaf, 0, 90, steps=24)
        _draw_round_polyline(draw, r_top, color, sw)
        _draw_round_polyline(draw, r_bot, color, sw)
        l_top = _arc_points(s * 0.18, s * 0.52, r_leaf, 270, 360, steps=24)
        l_bot = _arc_points(s * 0.50, s * 0.20, r_leaf, 90, 180, steps=24)
        _draw_round_polyline(draw, l_top, color, sw)
        _draw_round_polyline(draw, l_bot, color, sw)

    elif name == "nav_friends":
        sw = max(2, int(w * 0.88))
        # Primary user on the left
        head1 = _arc_points(s * 0.38, s * 0.33, s * 0.14, 0, 360, steps=36)
        _draw_round_polyline(draw, head1, color, sw)
        sh1 = _arc_points(s * 0.38, s * 0.84, s * 0.25, 200, 340, steps=28)
        _draw_round_polyline(draw, sh1, color, sw)
        # Secondary friend on the right
        head2 = _arc_points(s * 0.67, s * 0.36, s * 0.11, -70, 95, steps=24)
        _draw_round_polyline(draw, head2, color, sw)
        sh2 = _arc_points(s * 0.68, s * 0.83, s * 0.21, 255, 338, steps=20)
        _draw_round_polyline(draw, sh2, color, sw)

    elif name == "nav_saved":
        sw = max(2, int(w * 0.90))
        poly(
            [
                (0.26, 0.17),
                (0.74, 0.17),
                (0.74, 0.84),
                (0.50, 0.66),
                (0.26, 0.84),
                (0.26, 0.17),
            ],
            stroke=sw,
        )

    elif name == "nav_activity":
        sw = max(2, int(w * 0.90))
        poly(
            [
                (0.12, 0.50),
                (0.30, 0.50),
                (0.41, 0.21),
                (0.59, 0.79),
                (0.70, 0.50),
                (0.88, 0.50),
            ],
            stroke=sw,
        )

    elif name in ("toast_ok", "toast_warn", "toast_err", "toast_info"):
        sw = max(2, int(w * 0.88))
        ring = _arc_points(s * 0.50, s * 0.50, s * 0.37, 0, 360, steps=56)
        _draw_round_polyline(draw, ring, color, sw)
        if name == "toast_ok":
            poly([(0.34, 0.51), (0.45, 0.63), (0.67, 0.38)], stroke=sw)
        elif name == "toast_err":
            poly([(0.37, 0.37), (0.63, 0.63)], stroke=sw)
            poly([(0.63, 0.37), (0.37, 0.63)], stroke=sw)
        elif name == "toast_warn":
            poly([(0.50, 0.32), (0.50, 0.53)], stroke=sw)
            r = sw * 0.62
            draw.ellipse((s * 0.50 - r, s * 0.68 - r, s * 0.50 + r, s * 0.68 + r), fill=color)
        else:
            poly([(0.50, 0.46), (0.50, 0.68)], stroke=sw)
            r = sw * 0.62
            draw.ellipse((s * 0.50 - r, s * 0.32 - r, s * 0.50 + r, s * 0.32 + r), fill=color)

    elif name == "snowflake":
        sw = max(2, int(w * 0.72))
        cx, cy = s * 0.50, s * 0.50
        r_arm = s * 0.38
        r_branch = s * 0.12
        for deg in (0, 60, 120, 180, 240, 300):
            rad = math.radians(deg)
            ex = cx + r_arm * math.cos(rad)
            ey = cy + r_arm * math.sin(rad)
            _draw_round_polyline(draw, [(cx, cy), (ex, ey)], color, sw)
            # Small V-branches at 62% along each arm
            bx = cx + r_arm * 0.62 * math.cos(rad)
            by = cy + r_arm * 0.62 * math.sin(rad)
            for delta in (-40, 40):
                brad = math.radians(deg + delta)
                _draw_round_polyline(
                    draw,
                    [(bx, by), (bx + r_branch * math.cos(brad), by + r_branch * math.sin(brad))],
                    color,
                    max(2, int(sw * 0.85)),
                )

    elif name == "sparkle":
        # 4-point Christmas star sparkle + tiny secondary star
        cx, cy = s * 0.48, s * 0.50
        ro, ri = s * 0.36, s * 0.11
        pts = [
            (cx, cy - ro),
            (cx + ri, cy - ri),
            (cx + ro, cy),
            (cx + ri, cy + ri),
            (cx, cy + ro),
            (cx - ri, cy + ri),
            (cx - ro, cy),
            (cx - ri, cy - ri),
        ]
        draw.polygon(pts, fill=color)
        sx, sy = s * 0.80, s * 0.22
        sr, sri = s * 0.12, s * 0.04
        spts = [
            (sx, sy - sr),
            (sx + sri, sy - sri),
            (sx + sr, sy),
            (sx + sri, sy + sri),
            (sx, sy + sr),
            (sx - sri, sy + sri),
            (sx - sr, sy),
            (sx - sri, sy - sri),
        ]
        draw.polygon(spts, fill=color)

    elif name == "sleigh":
        # Festive sleigh silhouette (runner + curved body + seat)
        sw = max(2, int(w * 0.85))
        # Curved runner at bottom
        runner = [p(0.14, 0.78), p(0.76, 0.78), p(0.86, 0.72), p(0.90, 0.62)]
        _draw_round_polyline(draw, runner, color, sw)
        # Struts
        poly([(0.30, 0.62), (0.28, 0.78)], stroke=sw)
        poly([(0.66, 0.62), (0.68, 0.78)], stroke=sw)
        # Sleigh body
        body = [p(0.18, 0.34), p(0.32, 0.34), p(0.42, 0.50), p(0.76, 0.48), p(0.72, 0.64), p(0.24, 0.64)]
        draw.polygon(body, fill=color)
        # Little gift sack accent on top-left of sleigh
        draw.ellipse((s * 0.22, s * 0.20, s * 0.44, s * 0.42), fill=color)

    elif name == "gift":
        sw = max(2, int(w * 0.82))
        # Gift box outline + lid + vertical/horizontal ribbon + bow loops
        poly([(0.18, 0.40), (0.82, 0.40), (0.82, 0.84), (0.18, 0.84), (0.18, 0.40)], stroke=sw)
        poly([(0.14, 0.30), (0.86, 0.30), (0.86, 0.42), (0.14, 0.42), (0.14, 0.30)], stroke=sw)
        poly([(0.50, 0.30), (0.50, 0.84)], stroke=sw)
        # Bow loops on top
        left_loop = _arc_points(s * 0.39, s * 0.22, s * 0.09, 0, 360, steps=24)
        right_loop = _arc_points(s * 0.61, s * 0.22, s * 0.09, 0, 360, steps=24)
        _draw_round_polyline(draw, left_loop, color, max(2, int(sw * 0.82)))
        _draw_round_polyline(draw, right_loop, color, max(2, int(sw * 0.82)))

    return canvas.resize((size, size), Image.Resampling.LANCZOS)


def make_icon(
    name: str,
    color: tuple[str, str] | str,
    size: int = 16,
) -> ctk.CTkImage:
    """Return a cached light/dark-aware CTkImage vector icon."""
    if isinstance(color, tuple):
        light_hex, dark_hex = color
    else:
        light_hex = dark_hex = color
    key = (name, light_hex, dark_hex, size)
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached
    light_img = _render_vector_icon(name, light_hex, size)
    dark_img = light_img if dark_hex == light_hex else _render_vector_icon(name, dark_hex, size)
    ctk_img = ctk.CTkImage(light_image=light_img, dark_image=dark_img, size=(size, size))
    _ICON_CACHE[key] = ctk_img
    return ctk_img


_CFG_MISSING = object()


def set_cfg(widget: tk.Misc, **kwargs) -> bool:
    """Configure a widget only for keys whose values changed since last call.

    Returns True if configure() was called, False if skipped as a no-op.
    """
    cache: dict | None = getattr(widget, "_last_cfg", None)
    if cache is None:
        cache = {}
        setattr(widget, "_last_cfg", cache)
    diff = {}
    for k, v in kwargs.items():
        if cache.get(k, _CFG_MISSING) != v:
            diff[k] = v
    if not diff:
        return False
    widget.configure(**diff)
    cache.update(diff)
    return True


def set_progress(bar: ctk.CTkProgressBar, value: float, eps: float = 1e-4) -> bool:
    """Update a CTkProgressBar only when value changed meaningfully."""
    val = max(0.0, min(1.0, float(value)))
    prev = getattr(bar, "_last_progress", None)
    if prev is not None and abs(val - prev) < eps:
        return False
    bar.set(val)
    setattr(bar, "_last_progress", val)
    return True


def enable_smooth_scroll(
    scrollable: ctk.CTkScrollableFrame,
    px_per_detent: int = 64,
    step_px: int = 1,
) -> None:
    """Attach smooth pixel-eased mouse-wheel scrolling to a CTkScrollableFrame.

    Neutralizes CustomTkinter's default coarse wheel handler on this frame so
    nested child widgets reliably forward wheel events without double-scrolling,
    resolves the widget under the mouse cursor (so focus elsewhere never blocks
    scrolling on Windows), respects nested CTkScrollableFrames, and eases
    scroll deltas smoothly.
    """
    canvas = getattr(scrollable, "_parent_canvas", None)
    parent_frame = getattr(scrollable, "_parent_frame", None)
    if canvas is None or parent_frame is None:
        return

    if getattr(scrollable, "_smooth_scroll_installed", False):
        return
    setattr(scrollable, "_smooth_scroll_installed", True)

    # Disable CTk's built-in _mouse_wheel_all handler for this scrollable so our
    # smooth handler is the single source of truth. Note: NEVER call the saved
    # original _check_if_valid_scroll because CTk 6.x recurses via
    # self._check_if_valid_scroll(widget.master), which would always return False!
    if callable(getattr(scrollable, "_check_if_valid_scroll", None)):
        scrollable._check_if_valid_scroll = lambda _w: False

    try:
        canvas.configure(yscrollincrement=max(1, int(step_px)))
    except Exception:
        pass

    state = {"hovered": False, "pending": 0.0, "after_id": None}

    def _is_descendant(widget: tk.Misc | None) -> bool:
        """Return True iff `widget` belongs to this scrollable (not a nested scrollable/textbox)."""
        w = widget
        while w is not None:
            if w is scrollable or w is canvas or w is parent_frame:
                return True
            if isinstance(w, (ctk.CTkScrollbar, ctk.CTkSlider, ctk.CTkTextbox)):
                return False
            if isinstance(w, ctk.CTkScrollableFrame):
                return getattr(w, "_parent_canvas", None) is canvas
            w = getattr(w, "master", None)
        return False

    def _can_scroll() -> bool:
        try:
            y0, y1 = canvas.yview()
            if (y0, y1) != (0.0, 1.0):
                return True
            # Refresh scrollregion in case dynamic tab/content height changed
            bbox = canvas.bbox("all")
            if bbox:
                canvas.configure(scrollregion=bbox)
                y0, y1 = canvas.yview()
                return (y0, y1) != (0.0, 1.0)
        except Exception:
            pass
        return False

    def _cancel_anim() -> None:
        aid = state["after_id"]
        if aid is not None:
            state["after_id"] = None
            try:
                scrollable.after_cancel(aid)
            except Exception:
                pass

    def _animate() -> None:
        state["after_id"] = None
        try:
            if not scrollable.winfo_exists() or not scrollable.winfo_ismapped():
                state["pending"] = 0.0
                return
            if canvas.yview() == (0.0, 1.0):
                state["pending"] = 0.0
                return
        except Exception:
            state["pending"] = 0.0
            return

        rem = state["pending"]
        if abs(rem) < 0.75:
            state["pending"] = 0.0
            return

        # Exponential ease-out: move 38% of remaining distance per 16ms frame
        step = rem * 0.38
        if abs(step) < 1.0:
            step = 1.0 if rem > 0 else -1.0
        move = int(round(step))
        if move == 0:
            move = 1 if rem > 0 else -1
        state["pending"] = rem - move

        try:
            units = move if step_px <= 1 else int(round(move / step_px))
            if units != 0:
                canvas.yview_scroll(units, "units")
        except Exception:
            state["pending"] = 0.0
            return

        if abs(state["pending"]) >= 0.75:
            try:
                state["after_id"] = scrollable.after(16, _animate)
            except Exception:
                state["after_id"] = None
        else:
            state["pending"] = 0.0

    def _resolve_target_widget(event: tk.Event) -> tk.Misc | None:
        """Prefer the widget directly under the mouse pointer on Windows (focus can be elsewhere)."""
        xr = getattr(event, "x_root", None)
        yr = getattr(event, "y_root", None)
        if isinstance(xr, int) and isinstance(yr, int) and (xr != 0 or yr != 0):
            try:
                under = scrollable.winfo_containing(xr, yr)
                if under is not None:
                    return under
            except Exception:
                pass
        return getattr(event, "widget", None)

    def _on_wheel(event: tk.Event) -> None:
        try:
            if not scrollable.winfo_exists() or not scrollable.winfo_ismapped():
                return
            target = _resolve_target_widget(event)
            if not _is_descendant(target):
                return
            if not _can_scroll():
                return
        except Exception:
            return

        if getattr(event, "num", None) == 4:
            delta_px = -float(px_per_detent)
        elif getattr(event, "num", None) == 5:
            delta_px = float(px_per_detent)
        else:
            raw_delta = getattr(event, "delta", 0) or 0
            if raw_delta == 0:
                return
            if sys.platform == "darwin":
                delta_px = -float(raw_delta) * 12.0
            else:
                delta_px = -(float(raw_delta) / 120.0) * float(px_per_detent)

        # Reverse direction immediately if user flips scroll direction
        if state["pending"] * delta_px < 0:
            state["pending"] = delta_px
        else:
            # Cap accumulated momentum so rapid spinning stays controllable
            state["pending"] = max(-360.0, min(360.0, state["pending"] + delta_px))

        if state["after_id"] is None:
            _animate()

    def _on_enter(_e: tk.Event) -> None:
        state["hovered"] = True

    def _on_leave(_e: tk.Event) -> None:
        state["hovered"] = False

    def _on_destroy(event: tk.Event) -> None:
        if event.widget is scrollable:
            _cancel_anim()

    parent_frame.bind("<Enter>", _on_enter, add="+")
    parent_frame.bind("<Leave>", _on_leave, add="+")
    scrollable.bind("<Destroy>", _on_destroy, add="+")
    if "linux" in sys.platform:
        scrollable.bind_all("<Button-4>", _on_wheel, add="+")
        scrollable.bind_all("<Button-5>", _on_wheel, add="+")
    else:
        scrollable.bind_all("<MouseWheel>", _on_wheel, add="+")
    setattr(scrollable, "_smooth_scroll_handler", _on_wheel)


def prewarm_icons() -> int:
    """Render commonly used vector icons into _ICON_CACHE to prevent first-use hitches."""
    specs: list[tuple[str, tuple[str, str] | str, int]] = [
        # Sidebar nav icons (active & inactive)
        ("nav_accounts", TEXT_DIM, 16),
        ("nav_accounts", BLUE_FG, 16),
        ("nav_farm", TEXT_DIM, 16),
        ("nav_farm", BLUE_FG, 16),
        ("nav_friends", TEXT_DIM, 16),
        ("nav_friends", BLUE_FG, 16),
        ("nav_saved", TEXT_DIM, 16),
        ("nav_saved", BLUE_FG, 16),
        ("nav_activity", TEXT_DIM, 16),
        ("nav_activity", BLUE_FG, 16),
        ("nav_settings", TEXT_DIM, 16),
        ("nav_settings", BLUE_FG, 16),
        # Command bar & toolbars
        ("chevron_down", TEXT_DIM, 13),
        ("chevron_down", "#FFFFFF", 13),
        ("play", "#FFFFFF", 14),
        ("play", "#FFFFFF", 13),
        ("plus", "#FFFFFF", 15),
        ("refresh", "#FFFFFF", 14),
        ("star", "#FFFFFF", 15),
        ("star", AMBER, 15),
        ("shield_check", TEAL_FG, 15),
        ("clock", BLUE_FG, 14),
        # Account rows (idle, running, busy-disabled, overflow menu)
        ("play", CHIP_RUN_FG, 15),
        ("play", TEXT_DIM, 15),
        ("edit", CHIP_LCH_FG, 15),
        ("edit", CHIP_LCH_FG, 14),
        ("edit", TEXT_DIM, 15),
        ("hop", PURPLE_FG, 15),
        ("hop", TEXT_DIM, 15),
        ("rejoin", CYAN_FG, 15),
        ("rejoin", TEXT_DIM, 15),
        ("close", "#FFFFFF", 15),
        ("close", CHIP_ERR_FG, 15),
        ("close", TEXT_DIM, 12),
        ("trash", CHIP_ERR_FG, 14),
        ("trash", CHIP_ERR_FG, 15),
        ("more", TEXT_DIM, 15),
        ("check", BLUE_FG, 15),
        ("blank", "#000000", 15),
        # Toasts
        ("toast_ok", GREEN, 16),
        ("toast_warn", AMBER, 16),
        ("toast_err", RED, 16),
        ("toast_info", BLUE, 16),
    ]
    before = len(_ICON_CACHE)
    for name, color, size in specs:
        make_icon(name, color, size=size)
    return len(_ICON_CACHE) - before
