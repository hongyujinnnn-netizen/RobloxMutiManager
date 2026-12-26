"""Procedural Pillow renderers and image cache for the Christmas ("Holiday") skin.

All decorations are rendered at 2x supersampling and downsampled with LANCZOS so
edges stay crisp on high-DPI Windows displays without shipping heavy PNG assets.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
import random
import time
import tkinter as tk
from typing import Any

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageFilter, ImageTk

# Shared caches: PIL images (for headless unit tests) and CTkImages (for UI)
_PIL_CACHE: dict[tuple[Any, ...], Image.Image] = {}
_CTK_CACHE: dict[tuple[Any, ...], ctk.CTkImage] = {}

# Palette constants matching theme.py Christmas tokens
BG_DARK = "#0F1916"
SIDE_DARK = "#0F1916"
CARD_DARK = "#14221D"
CARD_2_DARK = "#1A2B25"
XMAS_RED = "#B8323A"
XMAS_RED_BRIGHT = "#CC3D44"
XMAS_RED_DARK = "#8E1E1C"
XMAS_GOLD = "#C9963B"
XMAS_GOLD_LIGHT = "#FFE28A"
XMAS_GREEN = "#2E7D52"
XMAS_ICE_FG = "#BFE3F2"
SNOW = "#F7FBFF"
SNOW_SHADE = "#CFE0EA"
SNOW_DEEP = "#A9C2D0"


def clear_cache() -> None:
    """Clear cached Pillow and CTkImage decorations."""
    _PIL_CACHE.clear()
    _CTK_CACHE.clear()


def _hex_rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = (hex_color or "#000000").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        r = int(h[0:2], 16)
        g = int(h[2:4], 16)
        b = int(h[4:6], 16)
    except ValueError:
        r, g, b = 0, 0, 0
    return (r, g, b, max(0, min(255, int(alpha))))


def _to_ctk(cache_key: tuple[Any, ...], pil_img: Image.Image) -> ctk.CTkImage:
    cached = _CTK_CACHE.get(cache_key)
    if cached is not None:
        return cached
    ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=pil_img.size)
    _CTK_CACHE[cache_key] = ctk_img
    return ctk_img


def avatar_style_for_seed(seed: str) -> str:
    """Deterministically choose 'wreath' (~1 in 4 accounts) or 'hat' for an account seed."""
    digest = hashlib.md5((seed or "").encode("utf-8", errors="ignore")).digest()
    return "wreath" if (digest[0] % 4 == 3) else "hat"


# ---------------------------------------------------------------------------
# 1. Top pine garland with glowing lights & berries
# ---------------------------------------------------------------------------

def render_garland_pil(
    width: int,
    height: int = 38,
    *,
    twinkle_phase: int = 0,
    bg_color: str | None = None,
) -> Image.Image:
    """Render a lush pine garland with snow tufts, berries, and warm glowing fairy lights."""
    w = max(12, int(width))
    h = max(12, int(height))
    phase = int(twinkle_phase) % 2
    key = ("garland", w, h, phase, bg_color or "")
    cached = _PIL_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 2
    sw, sh = w * scale, h * scale
    base_fill = _hex_rgba(bg_color, 255) if bg_color else (0, 0, 0, 0)
    canvas = Image.new("RGBA", (sw, sh), base_fill)
    draw = ImageDraw.Draw(canvas)

    # Lush sweeping swags (~1 swag per 155px) matching christmas_reference.jpg
    swags = max(2, round(w / 155.0))
    amp = sh * 0.25
    base_y = sh * 0.26

    def spine_y(x: float) -> float:
        t = (x / max(1.0, float(sw))) * swags * math.pi
        return base_y + abs(math.sin(t)) * amp

    # Soft dark pine core rope along the swag curve
    rope_pts = [(x, spine_y(x)) for x in range(0, sw + 4, 4)]
    if len(rope_pts) >= 2:
        draw.line(rope_pts, fill=(13, 36, 20, 245), width=max(4, int(sh * 0.30)), joint="curve")

    # Lush layered pine tufts (organic angles & depths)
    step = max(2, int(2.8 * scale))
    needle_len = max(6, int(sh * 0.34))
    for pass_idx, (col, spread, thickness) in enumerate(
        (
            ((16, 48, 25, 245), 1.08, max(2, int(2.6 * scale))),
            ((28, 78, 39, 245), 0.90, max(2, int(2.0 * scale))),
            ((48, 118, 60, 235), 0.74, max(1, int(1.5 * scale))),
            ((216, 238, 230, 140), 0.52, max(1, int(1.0 * scale))),
        )
    ):
        for i, x in enumerate(range(0, sw + step, step)):
            cy = spine_y(x) + (((i * 29 + pass_idx * 13) % 7) - 3) * (sh * 0.025)
            h1 = ((i * 73 + pass_idx * 197) % 100) / 100.0
            h2 = ((i * 41 + pass_idx * 89) % 100) / 100.0
            for side in (-1, 1):
                ang = math.radians(side * (20 + h1 * 62) + (h2 - 0.5) * 48)
                l_eff = needle_len * spread * (0.55 + 0.58 * h2)
                ex = x + math.cos(ang) * l_eff
                ey = cy + math.sin(ang) * l_eff * 0.85
                draw.line([(x, cy), (ex, ey)], fill=col, width=thickness)

    # Soften greenery slightly so pine boughs look natural
    canvas = canvas.filter(ImageFilter.GaussianBlur(radius=0.5))
    draw = ImageDraw.Draw(canvas)

    # Small fluffy snow puffs resting in the dips of the swags (as in christmas_reference.jpg)
    for k in range(swags):
        cx_swag = int(((k + 0.5) / swags) * sw)
        cy_swag = spine_y(cx_swag) - sh * 0.04
        rx = max(6, int(sh * 0.32))
        ry = max(3, int(sh * 0.11))
        draw.ellipse((cx_swag - rx, cy_swag - ry + 2, cx_swag + rx, cy_swag + ry + 2), fill=(195, 220, 232, 185))
        draw.ellipse((cx_swag - rx * 0.95, cy_swag - ry, cx_swag + rx * 0.95, cy_swag + ry * 0.75), fill=(244, 250, 255, 235))

    # Glossy crimson berry clusters tucked into the garland
    berry_r = max(2, int(sh * 0.058))
    berry_step = max(26, int(58 * scale))
    for x in range(berry_step // 2, sw - berry_r * 2, berry_step):
        cy = spine_y(x) + ((x % 3) - 1) * (sh * 0.05)
        for dx, dy in ((-berry_r * 0.9, 0), (berry_r * 0.9, berry_r * 0.4), (0, -berry_r * 0.8)):
            bx, by = x + dx, cy + dy
            draw.ellipse((bx - berry_r, by - berry_r, bx + berry_r, by + berry_r), fill=(214, 44, 44, 255))
            hr = max(1, berry_r * 0.35)
            draw.ellipse((bx - hr, by - berry_r * 0.45, bx, by - berry_r * 0.45 + hr), fill=(255, 195, 195, 235))

    # Warm golden fairy lights with soft bokeh glow halos
    glow = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    light_colors = (
        (255, 232, 134),  # warm gold
        (255, 248, 214),  # warm white
        (255, 212, 98),   # amber gold
        (255, 112, 100),  # festive red
        (255, 240, 178),  # champagne gold
    )
    light_step = max(18, int(34 * scale))
    glow_r = max(6, int(sh * 0.26))
    bulb_r = max(2, int(sh * 0.064))

    bulbs: list[tuple[float, float, tuple[int, int, int], bool]] = []
    for idx, x in enumerate(range(int(12 * scale), sw - int(10 * scale), light_step)):
        cy = spine_y(x) + (sh * 0.12 if idx % 2 == 0 else -sh * 0.04)
        rgb = light_colors[idx % len(light_colors)]
        bright = ((idx + phase) % 2 == 0)
        bulbs.append((x, cy, rgb, bright))
        g_alpha = 225 if bright else 95
        gr = glow_r if bright else int(glow_r * 0.72)
        gdraw.ellipse((x - gr, cy - gr, x + gr, cy + gr), fill=(*rgb, g_alpha))

    glow = glow.filter(ImageFilter.GaussianBlur(radius=max(2.2, sh * 0.12)))
    canvas.alpha_composite(glow)
    draw = ImageDraw.Draw(canvas)
    for x, cy, rgb, bright in bulbs:
        br = bulb_r if bright else max(1.5, bulb_r * 0.8)
        draw.ellipse((x - br, cy - br, x + br, cy + br), fill=(*rgb, 255))
        if bright:
            cr = max(1.0, br * 0.55)
            draw.ellipse((x - cr, cy - cr, x + cr, cy + cr), fill=(255, 255, 250, 255))

    out = canvas.resize((w, h), Image.Resampling.LANCZOS)
    _PIL_CACHE[key] = out
    return out


def make_garland(
    width: int,
    height: int = 38,
    *,
    twinkle_phase: int = 0,
    bg_color: str | None = None,
) -> ctk.CTkImage:
    w = max(12, int(width))
    h = max(12, int(height))
    phase = int(twinkle_phase) % 2
    pil = render_garland_pil(w, h, twinkle_phase=phase, bg_color=bg_color)
    return _to_ctk(("garland", w, h, phase, bg_color or ""), pil)


# ---------------------------------------------------------------------------
# 2. Billowy snow caps (rounded-corner aware for cards & buttons!)
# ---------------------------------------------------------------------------

def render_snow_cap_pil(
    width: int,
    height: int = 16,
    *,
    corner: str = "top",
    bg_color: str | None = None,
    outer_bg: str | None = None,
    border_color: str | None = None,
    radius: int = 10,
) -> Image.Image:
    """Render a soft billowy snow drift ('top' | 'tr' | 'tl' | 'split').

    When `outer_bg` and `bg_color` are provided, the widget's rounded top corners
    (`radius`) are composited seamlessly over `outer_bg` so the snow sits naturally
    on the rounded edge of a button or card with zero square-corner artifacts.
    """
    w = max(12, int(width))
    h = max(8, int(height))
    c = corner if corner in ("top", "tr", "tl", "split") else "top"
    rad = max(0, int(radius))
    key = ("snow_cap", w, h, c, bg_color or "", outer_bg or "", border_color or "", rad)
    cached = _PIL_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 2
    sw, sh = w * scale, h * scale
    srad = min(rad * scale, sw // 2, sh)

    if outer_bg and bg_color:
        # Seamless two-tone background matching the rounded top edge of the card/button
        canvas = Image.new("RGBA", (sw, sh), _hex_rgba(outer_bg, 255))
        # Draw a tall rounded rect extending past bottom so only top corners are rounded
        shape_mask = Image.new("L", (sw, sh), 0)
        mdraw = ImageDraw.Draw(shape_mask)
        if c == "tr":
            # Only top-right corner is rounded; left edge is straight inside the button/card
            mdraw.rounded_rectangle((-srad * 2, 0, sw - 1, sh + srad * 2), radius=srad, fill=255)
        elif c == "tl":
            mdraw.rounded_rectangle((0, 0, sw - 1 + srad * 2, sh + srad * 2), radius=srad, fill=255)
        else:
            mdraw.rounded_rectangle((0, 0, sw - 1, sh + srad * 2), radius=srad, fill=255)

        inner_layer = Image.new("RGBA", (sw, sh), _hex_rgba(bg_color, 255))
        canvas.paste(inner_layer, (0, 0), shape_mask)

        if border_color:
            bdraw = ImageDraw.Draw(canvas)
            bw = max(2, scale)
            if c == "tr":
                bdraw.rounded_rectangle(
                    (-srad * 2, 0, sw - 1, sh + srad * 2),
                    radius=srad,
                    outline=_hex_rgba(border_color, 255),
                    width=bw,
                )
            elif c == "tl":
                bdraw.rounded_rectangle(
                    (0, 0, sw - 1 + srad * 2, sh + srad * 2),
                    radius=srad,
                    outline=_hex_rgba(border_color, 255),
                    width=bw,
                )
            else:
                bdraw.rounded_rectangle(
                    (0, 0, sw - 1, sh + srad * 2),
                    radius=srad,
                    outline=_hex_rgba(border_color, 255),
                    width=bw,
                )
    else:
        base_fill = _hex_rgba(bg_color, 255) if bg_color else (0, 0, 0, 0)
        canvas = Image.new("RGBA", (sw, sh), base_fill)

    snow_layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(snow_layer)

    snow_main = _hex_rgba(SNOW, 255)
    snow_shade = (182, 208, 222, 225)
    snow_hi = (255, 255, 255, 255)
    drop_shadow = (12, 28, 24, 95)

    def _draw_mounds(mounds: list[tuple[float, float, float, float]]) -> None:
        sh_drop = max(2, int(2.4 * scale))
        sh_off = max(1, int(1.4 * scale))
        # Subtle soft drop shadow onto the button/card beneath the snow
        for cx, cy, rx, ry in mounds:
            draw.ellipse((cx - rx, cy - ry + sh_drop, cx + rx, cy + ry + sh_drop), fill=drop_shadow)
        # Cool ice-blue underside shadow of snowbank
        for cx, cy, rx, ry in mounds:
            draw.ellipse((cx - rx, cy - ry + sh_off, cx + rx, cy + ry + sh_off), fill=snow_shade)
        # Crisp bright snow body
        for cx, cy, rx, ry in mounds:
            draw.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=snow_main)
        # Soft pure white highlight along top crown
        for cx, cy, rx, ry in mounds:
            draw.ellipse((cx - rx * 0.72, cy - ry * 0.78, cx + rx * 0.72, cy + ry * 0.12), fill=snow_hi)

    if c == "split":
        # Two plump snowbanks hugging the top-left & top-right corners of Launch all ▾,
        # matching christmas_reference.jpg (snow drapes over left & right corners + light rim across)
        mounds = [
            # Left puff curving neatly inside the top-left rounded corner
            (sw * 0.05, sh * 0.58, sw * 0.038, sh * 0.28),
            (sw * 0.12, sh * 0.38, sw * 0.10, sh * 0.32),
            (sw * 0.23, sh * 0.34, sw * 0.10, sh * 0.24),
            # Gentle light snow rim across middle
            (sw * 0.42, sh * 0.22, sw * 0.14, sh * 0.14),
            (sw * 0.62, sh * 0.22, sw * 0.12, sh * 0.14),
            # Right puff hugging the top-right dropdown chevron corner cleanly
            (sw * 0.79, sh * 0.34, sw * 0.10, sh * 0.24),
            (sw * 0.89, sh * 0.38, sw * 0.09, sh * 0.32),
            (sw * 0.95, sh * 0.58, sw * 0.038, sh * 0.28),
        ]
        _draw_mounds(mounds)
    elif c == "top":
        mounds = [
            (sw * 0.10, sh * 0.44, sw * 0.11, sh * 0.34),
            (sw * 0.28, sh * 0.40, sw * 0.14, sh * 0.34),
            (sw * 0.50, sh * 0.44, sw * 0.16, sh * 0.36),
            (sw * 0.72, sh * 0.40, sw * 0.14, sh * 0.34),
            (sw * 0.90, sh * 0.44, sw * 0.11, sh * 0.34),
        ]
        _draw_mounds(mounds)
    elif c == "tr":
        # Plump snowbank perched over top-right rounded corner, tapering gently to the left
        mounds = [
            (sw * 0.22, sh * 0.24, sw * 0.18, sh * 0.18),
            (sw * 0.48, sh * 0.34, sw * 0.22, sh * 0.28),
            (sw * 0.74, sh * 0.42, sw * 0.22, sh * 0.36),
            (sw * 0.90, sh * 0.62, sw * 0.11, sh * 0.32),
        ]
        _draw_mounds(mounds)
    else:  # "tl"
        # Plump snowbank perched over top-left rounded corner, tapering gently to the right
        mounds = [
            (sw * 0.10, sh * 0.62, sw * 0.11, sh * 0.32),
            (sw * 0.26, sh * 0.42, sw * 0.22, sh * 0.36),
            (sw * 0.52, sh * 0.34, sw * 0.22, sh * 0.28),
            (sw * 0.78, sh * 0.24, sw * 0.18, sh * 0.18),
        ]
        _draw_mounds(mounds)

    canvas.alpha_composite(snow_layer)
    out = canvas.resize((w, h), Image.Resampling.LANCZOS)
    _PIL_CACHE[key] = out
    return out


def make_snow_cap(
    width: int,
    height: int = 16,
    *,
    corner: str = "top",
    bg_color: str | None = None,
    outer_bg: str | None = None,
    border_color: str | None = None,
    radius: int = 10,
) -> ctk.CTkImage:
    w = max(12, int(width))
    h = max(8, int(height))
    c = corner if corner in ("top", "tr", "tl", "split") else "top"
    rad = max(0, int(radius))
    pil = render_snow_cap_pil(
        w,
        h,
        corner=c,
        bg_color=bg_color,
        outer_bg=outer_bg,
        border_color=border_color,
        radius=rad,
    )
    return _to_ctk(("snow_cap", w, h, c, bg_color or "", outer_bg or "", border_color or "", rad), pil)


# ---------------------------------------------------------------------------
# 3. Frosted rounded card corners (tl / tr / bl / br) — zero square seams!
# ---------------------------------------------------------------------------

def render_frost_corner_pil(
    size: int = 32,
    *,
    corner: str = "tl",
    bg_color: str | None = None,
    outer_bg: str | None = None,
    border_color: str | None = None,
    radius: int = 12,
) -> Image.Image:
    """Render a seamless rounded frosted-ice card corner.

    Preserves the card's exact rounded border (`radius`) against `outer_bg` and
    fades the icy frost haze to 0% alpha well before the inner edge of the tile
    so there are zero sharp square corners or visible seams.
    """
    sz = max(12, int(size))
    c = corner if corner in ("tl", "tr", "bl", "br") else "tl"
    rad = max(0, int(radius))
    key = ("frost_corner", sz, c, bg_color or "", outer_bg or "", border_color or "", rad)
    cached = _PIL_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 2
    s = sz * scale
    srad = min(rad * scale, s - 2)

    # Always build as top-left ("tl"), then flip cleanly to target corner
    # 1. Rounded card corner mask (fills from top-left rounded arc to bottom-right)
    card_mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(card_mask).rounded_rectangle(
        (0, 0, s * 2, s * 2),
        radius=srad,
        fill=255,
    )

    if outer_bg and bg_color:
        base = Image.new("RGBA", (s, s), _hex_rgba(outer_bg, 255))
        card_fill = Image.new("RGBA", (s, s), _hex_rgba(bg_color, 255))
        base.paste(card_fill, (0, 0), card_mask)
    elif bg_color:
        base = Image.new("RGBA", (s, s), _hex_rgba(bg_color, 255))
    else:
        base = Image.new("RGBA", (s, s), (0, 0, 0, 0))

    # 2. Feathered frosty mist strictly INSIDE the rounded card corner,
    #    fading completely to 0 alpha well before x=s or y=s
    frost = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    fdraw = ImageDraw.Draw(frost)
    # Concentric soft icy puffs centered near the rounded corner inner curve
    for cx_f, cy_f, r_f, alpha in (
        (0.16, 0.16, 0.44, 34),
        (0.12, 0.12, 0.30, 58),
        (0.08, 0.08, 0.19, 95),
        (0.32, 0.06, 0.18, 42),
        (0.06, 0.32, 0.18, 42),
    ):
        cx, cy, r = s * cx_f, s * cy_f, s * r_f
        fdraw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(224, 242, 252, alpha))

    frost = frost.filter(ImageFilter.GaussianBlur(radius=max(2.0, s * 0.08)))

    # Crisp thin frosty rim right along the inner rounded curve, tapering smoothly along edges
    rim = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    rdraw = ImageDraw.Draw(rim)
    rdraw.rounded_rectangle(
        (scale, scale, s * 2, s * 2),
        radius=max(1, srad - scale),
        outline=(235, 248, 255, 165),
        width=max(2, int(1.6 * scale)),
    )
    # Fade rim out cleanly toward x=s and y=s so it meets the normal card border smoothly
    rim_fade = Image.new("L", (s, s), 0)
    rfdraw = ImageDraw.Draw(rim_fade)
    rfdraw.ellipse((-s * 0.65, -s * 0.65, s * 0.82, s * 0.82), fill=255)
    rim_fade = rim_fade.filter(ImageFilter.GaussianBlur(radius=max(2.0, s * 0.12)))
    rim_alpha = rim.getchannel("A")
    # Multiply rim alpha by radial fade mask
    from PIL import ImageChops

    rim.putalpha(ImageChops.multiply(rim_alpha, rim_fade))
    frost.alpha_composite(rim)

    # Clip frost strictly inside the rounded card corner so outer_bg stays 100% crisp
    frost_clipped = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    frost_clipped.paste(frost, (0, 0), card_mask)
    base.alpha_composite(frost_clipped)

    # 3. Crisp 1px card border along the rounded arc so the card outline stays continuous
    if border_color:
        b_layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        bdraw = ImageDraw.Draw(b_layer)
        bdraw.rounded_rectangle(
            (0, 0, s * 2, s * 2),
            radius=srad,
            outline=_hex_rgba(border_color, 255),
            width=max(2, scale),
        )
        base.alpha_composite(b_layer)

    if c == "tr":
        base = base.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    elif c == "bl":
        base = base.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    elif c == "br":
        base = base.transpose(Image.Transpose.FLIP_LEFT_RIGHT).transpose(Image.Transpose.FLIP_TOP_BOTTOM)

    out = base.resize((sz, sz), Image.Resampling.LANCZOS)
    _PIL_CACHE[key] = out
    return out


def make_frost_corner(
    size: int = 32,
    *,
    corner: str = "tl",
    bg_color: str | None = None,
    outer_bg: str | None = None,
    border_color: str | None = None,
    radius: int = 12,
) -> ctk.CTkImage:
    sz = max(12, int(size))
    c = corner if corner in ("tl", "tr", "bl", "br") else "tl"
    rad = max(0, int(radius))
    pil = render_frost_corner_pil(
        sz,
        corner=c,
        bg_color=bg_color,
        outer_bg=outer_bg,
        border_color=border_color,
        radius=rad,
    )
    return _to_ctk(("frost_corner", sz, c, bg_color or "", outer_bg or "", border_color or "", rad), pil)


def render_frosted_table_header_pil(
    width: int,
    height: int = 42,
    *,
    header_bg: str = "#1A2C26",
    outer_bg: str = BG_DARK,
    border_color: str = "#2B4239",
    radius: int = 12,
) -> Image.Image:
    """Render a full-width rounded-top frosted glass table header band.

    Features an elevated pine-slate glass surface with organic crystalline
    window-pane frost creeping inward from both top-left and top-right rounded
    corners, fine rime texture, and a delicate icy sheen along the top rim.
    """
    w = max(120, int(width))
    h = max(28, int(height))
    rad = max(0, int(radius))
    key = ("frosted_tbl_hdr_v2", w, h, header_bg, outer_bg, border_color, rad)
    cached = _PIL_CACHE.get(key)
    if cached is not None:
        return cached

    from PIL import ImageChops

    scale = 2
    sw, sh = w * scale, h * scale
    srad = min(rad * scale, sw // 4, sh - 2)

    # 1. Rounded-top silhouette over outer_bg (bottom stays flat to meet divider cleanly)
    top_mask = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(top_mask).rounded_rectangle((0, 0, sw - 1, sh + srad * 2), radius=srad, fill=255)

    canvas = Image.new("RGBA", (sw, sh), _hex_rgba(outer_bg, 255))

    # Elevated pine-slate glass fill: uniform header_bg across the body & bottom
    # so widgets blend seamlessly and the header cleanly meets the bottom divider,
    # with a gentle icy highlight near the very top edge.
    hr, hg, hb, _ = _hex_rgba(header_bg, 255)
    grad = Image.new("RGBA", (sw, sh), (hr, hg, hb, 255))
    gdraw = ImageDraw.Draw(grad)
    for ry in range(sh):
        ly = ry / float(scale)
        if ly < 9.0:
            t = 1.0 - (ly / 9.0)
            dr = int(round(t * 7))
            dg = int(round(t * 9))
            db = int(round(t * 8))
        else:
            dr = dg = db = 0
        gdraw.line(
            [(0, ry), (sw - 1, ry)],
            fill=(max(0, min(255, hr + dr)), max(0, min(255, hg + dg)), max(0, min(255, hb + db)), 255),
        )
    canvas.paste(grad, (0, 0), top_mask)

    # 2. Procedural crystalline window-pane frost for left and right corners
    def _build_corner_frost_patch(
        pw: int,
        ph: int,
        *,
        top_reach: float,
        side_reach: float,
        corner_reach: float,
        seed: float,
        avoid_cb: bool = False,
    ) -> Image.Image:
        """Build an organic, crystalline frosted-glass corner RGBA patch at 1x,
        then upscale smoothly to 2x."""
        alpha_buf = bytearray(pw * ph)
        bright_buf = bytearray(pw * ph)
        idx = 0
        for y in range(ph):
            fy = float(y)
            for x in range(pw):
                fx = float(x)
                # Multi-frequency organic dendritic warp (jagged frost fingers, not circles)
                w1 = math.sin(fx * 0.21 + fy * 0.17 + seed)
                w2 = math.sin(fx * 0.49 - fy * 0.37 + seed * 1.7)
                w3 = math.cos(fx * 0.89 + fy * 0.73 + seed * 2.3)
                w4 = math.sin((fx - fy) * 1.35 + seed * 3.1)
                organic = 0.50 * w1 + 0.28 * w2 + 0.15 * w3 + 0.07 * w4

                # Fine crystalline rime sparkle / icy grain
                hv = ((x * 73856093) ^ (y * 19349663) ^ int(seed * 997)) & 0xFF
                grain = (hv / 255.0) - 0.5

                # Corner frost envelope: hugs top-left arc, creeps down side & along top
                d_corner = math.hypot(fx / corner_reach, fy / (side_reach * 0.78))
                d_top = math.hypot(fx / top_reach, fy / (9.5 + 3.0 * w1))
                d_side = math.hypot(fx / (12.5 + 3.0 * w2), fy / side_reach)
                d = min(d_corner, d_top, d_side)

                # Modulate edge with organic dendritic waves
                edge = 1.0 - d + 0.20 * organic
                if edge <= 0.0:
                    idx += 1
                    continue

                # Smooth density curve with crystalline granularity
                density = min(1.0, edge * 1.35)
                density = (density ** 1.15) * (0.82 + 0.34 * (0.5 + grain) + 0.14 * w3)

                # Extra bright rime buildup right near the curved outer rim
                rim_dist = math.hypot(max(0.0, fx - 5.0), max(0.0, fy - 5.0))
                rim_boost = max(0.0, 1.0 - rim_dist / 16.0) * 0.42
                val = min(1.0, density + rim_boost)

                # On the left corner, softly taper frost around the select-all checkbox
                # (x=16..36, y=11..31) so its solid background blends with zero visible seam
                if avoid_cb:
                    cb_dx = max(0.0, 15.0 - fx, fx - 37.0)
                    cb_dy = max(0.0, 10.0 - fy, fy - 32.0)
                    cb_d = math.hypot(cb_dx, cb_dy)
                    if cb_d < 6.0:
                        val *= (cb_d / 6.0) ** 1.6

                a = int(max(0, min(225, round(val * 215))))
                b = int(max(0, min(255, round(195 + val * 60 + grain * 26))))
                alpha_buf[idx] = a
                bright_buf[idx] = b
                idx += 1

        a_img = Image.frombytes("L", (pw, ph), bytes(alpha_buf))
        b_img = Image.frombytes("L", (pw, ph), bytes(bright_buf))
        # Subtle micro-soften so crystals feel frosted rather than aliased
        a_img = a_img.filter(ImageFilter.GaussianBlur(radius=0.55))

        # Tint frosted ice: cool pale cyan-white (#D8EEF4 -> #F2FAFD)
        r_img = b_img.point(lambda v: max(0, min(255, int(v * 0.88 + 18))))
        g_img = b_img.point(lambda v: max(0, min(255, int(v * 0.96 + 10))))
        bl_img = b_img.point(lambda v: max(0, min(255, int(v * 1.00 + 6))))
        patch = Image.merge("RGBA", (r_img, g_img, bl_img, a_img))
        return patch.resize((pw * scale, ph * scale), Image.Resampling.BICUBIC)

    patch_w = min(w // 2, 104)
    frost = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))

    # Left corner frost: wraps crisply along top-left curve, left edge, and above checkbox
    left_patch = _build_corner_frost_patch(
        patch_w,
        h,
        top_reach=62.0,
        side_reach=35.0,
        corner_reach=34.0,
        seed=1.3,
        avoid_cb=True,
    )
    frost.alpha_composite(left_patch, (0, 0))

    # Right corner frost: fuller natural crystalline ice bloom in the open right corner
    right_patch = _build_corner_frost_patch(
        patch_w,
        h,
        top_reach=86.0,
        side_reach=39.0,
        corner_reach=44.0,
        seed=4.7,
        avoid_cb=False,
    ).transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    frost.alpha_composite(right_patch, (sw - patch_w * scale, 0))

    # Delicate icy shimmer hugging the full top edge
    shimmer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shimmer)
    sdraw.line([(srad // 2, scale), (sw - 1 - srad // 2, scale)], fill=(224, 244, 250, 58), width=scale)
    sdraw.line([(srad // 2, 2 * scale), (sw - 1 - srad // 2, 2 * scale)], fill=(210, 236, 245, 24), width=scale)
    frost.alpha_composite(shimmer)

    # Crisp luminous frosted inner rim hugging both top-left and top-right arcs
    rim = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    ImageDraw.Draw(rim).rounded_rectangle(
        (scale, scale, sw - 1 - scale, sh + srad * 2),
        radius=max(1, srad - scale),
        outline=(236, 248, 255, 165),
        width=max(2, int(1.4 * scale)),
    )
    rim_fade = Image.new("L", (sw, sh), 22)
    rfdraw = ImageDraw.Draw(rim_fade)
    rfdraw.ellipse((-42 * scale, -34 * scale, 62 * scale, 40 * scale), fill=255)
    rfdraw.ellipse((sw - 78 * scale, -34 * scale, sw + 42 * scale, 44 * scale), fill=255)
    rim_fade = rim_fade.filter(ImageFilter.GaussianBlur(radius=9 * scale))
    rim.putalpha(ImageChops.multiply(rim.getchannel("A"), rim_fade))
    frost.alpha_composite(rim)

    # Clip frost strictly inside the rounded-top card silhouette
    frost_clipped = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    frost_clipped.paste(frost, (0, 0), top_mask)
    canvas.alpha_composite(frost_clipped)

    # 3. Crisp continuous 1px card border along top, left, right + bottom header divider line
    if border_color:
        b_layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        bdraw = ImageDraw.Draw(b_layer)
        bdraw.rounded_rectangle(
            (0, 0, sw - 1, sh + srad * 2),
            radius=srad,
            outline=_hex_rgba(border_color, 255),
            width=max(2, scale),
        )
        # Crisp 1px frosted divider line separating the header bar from the table body
        bdraw.rectangle(
            (scale, sh - scale, sw - 1 - scale, sh - 1),
            fill=_hex_rgba("#4A6D60", 255),
        )
        canvas.alpha_composite(b_layer)

    out = canvas.resize((w, h), Image.Resampling.LANCZOS)
    _PIL_CACHE[key] = out
    return out


def make_frosted_table_header(
    width: int,
    height: int = 42,
    *,
    header_bg: str = "#1A2C26",
    outer_bg: str = BG_DARK,
    border_color: str = "#2B4239",
    radius: int = 12,
) -> ctk.CTkImage:
    w = max(120, int(width))
    h = max(28, int(height))
    rad = max(0, int(radius))
    pil = render_frosted_table_header_pil(
        w,
        h,
        header_bg=header_bg,
        outer_bg=outer_bg,
        border_color=border_color,
        radius=rad,
    )
    return _to_ctk(("frosted_tbl_hdr", w, h, header_bg, outer_bg, border_color, rad), pil)


# ---------------------------------------------------------------------------
# 4. Holly sprig (2 leaves + 3 glossy red berries)
# ---------------------------------------------------------------------------

def render_holly_pil(size: int = 28, *, bg_color: str | None = None) -> Image.Image:
    """Render a festive holly sprig (2 emerald leaves + 3 crimson berries)."""
    sz = max(12, int(size))
    key = ("holly", sz, bg_color or "")
    cached = _PIL_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 2
    s = sz * scale
    base_fill = _hex_rgba(bg_color, 255) if bg_color else (0, 0, 0, 0)
    canvas = Image.new("RGBA", (s, s), base_fill)
    draw = ImageDraw.Draw(canvas)

    def _draw_leaf(cx: float, cy: float, angle_deg: float, length: float, width: float, col: tuple[int, int, int, int]) -> None:
        rad = math.radians(angle_deg)
        ca, sa = math.cos(rad), math.sin(rad)

        def rot(lx: float, ly: float) -> tuple[float, float]:
            return (cx + lx * ca - ly * sa, cy + lx * sa + ly * ca)

        # Spiky holly leaf silhouette
        pts = [
            rot(0, 0),
            rot(length * 0.25, -width * 0.55),
            rot(length * 0.42, -width * 0.30),
            rot(length * 0.68, -width * 0.52),
            rot(length * 0.80, -width * 0.22),
            rot(length, 0),
            rot(length * 0.80, width * 0.22),
            rot(length * 0.68, width * 0.52),
            rot(length * 0.42, width * 0.30),
            rot(length * 0.25, width * 0.55),
        ]
        draw.polygon(pts, fill=col)
        # Lighter center vein
        draw.line([rot(length * 0.08, 0), rot(length * 0.88, 0)], fill=(96, 198, 122, 210), width=max(1, int(s * 0.028)))

    cx, cy = s * 0.48, s * 0.42
    _draw_leaf(cx, cy, 145, s * 0.44, s * 0.28, (26, 108, 52, 255))
    _draw_leaf(cx, cy, 38, s * 0.44, s * 0.28, (35, 134, 65, 255))
    _draw_leaf(cx, cy, 92, s * 0.34, s * 0.22, (22, 92, 44, 240))

    # 3 glossy red berries at junction
    br = max(2.0, s * 0.11)
    for dx, dy in ((-br * 0.85, br * 0.35), (br * 0.85, br * 0.35), (0.0, -br * 0.55)):
        bx, by = cx + dx, cy + dy
        draw.ellipse((bx - br, by - br, bx + br, by + br), fill=(214, 38, 38, 255))
        hr = max(1.0, br * 0.36)
        draw.ellipse((bx - br * 0.45, by - br * 0.45, bx - br * 0.45 + hr, by - br * 0.45 + hr), fill=(255, 195, 195, 235))

    out = canvas.resize((sz, sz), Image.Resampling.LANCZOS)
    _PIL_CACHE[key] = out
    return out


def make_holly(size: int = 28, *, bg_color: str | None = None) -> ctk.CTkImage:
    sz = max(12, int(size))
    pil = render_holly_pil(sz, bg_color=bg_color)
    return _to_ctk(("holly", sz, bg_color or ""), pil)


def render_snow_holly_corner_pil(
    width: int = 96,
    height: int = 56,
    *,
    bg_color: str = CARD_DARK,
    outer_bg: str = SIDE_DARK,
    border_color: str = "#2B4239",
    radius: int = 12,
) -> Image.Image:
    """Render an integrated top-right corner snowbank with a 3-leaf holly & glossy berry cluster.

    Drawn as one unified 4x-supersampled illustration composited over the card's exact
    rounded top-right corner (`radius`), matching the reference screenshot seamlessly.
    """
    w = max(48, int(width))
    h = max(32, int(height))
    rad = max(0, int(radius))
    key = ("snow_holly_corner", w, h, bg_color, outer_bg, border_color, rad)
    cached = _PIL_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 4
    sw, sh = w * scale, h * scale
    srad = min(rad * scale, sw // 2, sh // 2)
    top_pad = 0
    right_pad = 0

    # 1. Exact card rounded top-right corner + 1px border over outer_bg (flush at y=0, x=sw-1)
    canvas = Image.new("RGBA", (sw, sh), _hex_rgba(outer_bg, 255))
    card_mask = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(card_mask).rounded_rectangle(
        (-srad * 2, top_pad, sw - 1 - right_pad, sh + srad * 2),
        radius=srad,
        fill=255,
    )
    card_fill = Image.new("RGBA", (sw, sh), _hex_rgba(bg_color, 255))
    canvas.paste(card_fill, (0, 0), card_mask)

    if border_color:
        bdraw = ImageDraw.Draw(canvas)
        bdraw.rounded_rectangle(
            (-srad * 2, top_pad, sw - 1 - right_pad, sh + srad * 2),
            radius=srad,
            outline=_hex_rgba(border_color, 255),
            width=max(2, scale),
        )

    # 2. Integrated snowbank draping gracefully from left-top across to down-right edge
    snow_layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    snow_poly = [
        (sw * 0.04, sh * 0.07),
        (sw * 0.14, sh * 0.01),
        (sw * 0.28, sh * 0.00),
        (sw * 0.44, sh * 0.02),
        (sw * 0.58, sh * 0.00),
        (sw * 0.74, sh * 0.00),
        (sw * 0.87, sh * 0.04),
        (sw * 0.965, sh * 0.14),
        (sw * 0.99, sh * 0.30),
        (sw * 0.96, sh * 0.43),
        (sw * 0.89, sh * 0.44),
        (sw * 0.81, sh * 0.34),
        (sw * 0.68, sh * 0.28),
        (sw * 0.50, sh * 0.24),
        (sw * 0.30, sh * 0.20),
        (sw * 0.12, sh * 0.16),
        (sw * 0.03, sh * 0.12),
    ]
    # Soft drop shadow under snowbank
    sh_snow = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    sh_off = max(3, int(2.2 * scale))
    ImageDraw.Draw(sh_snow).polygon([(x, y + sh_off) for x, y in snow_poly], fill=(6, 16, 12, 115))
    sh_snow = sh_snow.filter(ImageFilter.GaussianBlur(radius=max(2.0, scale * 1.1)))
    canvas.alpha_composite(sh_snow)

    # Smooth snowbank mask + cool ice-blue shading gradient
    smask = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(smask).polygon(snow_poly, fill=255)
    smask = smask.filter(ImageFilter.GaussianBlur(radius=scale * 0.65))
    # Crisp up mask threshold slightly while keeping smooth anti-aliased edge
    smask = smask.point(lambda p: 0 if p < 70 else (255 if p > 185 else int((p - 70) * 255 / 115)))

    sgrad = Image.new("RGBA", (sw, sh), (246, 251, 255, 255))
    sgdraw = ImageDraw.Draw(sgrad)
    # Soft cool blue-gray underside shading along lower half of the snowbank
    for ry in range(sh):
        t = max(0.0, min(1.0, (ry - top_pad) / max(1.0, sh * 0.44)))
        t2 = t ** 1.6
        r = int(round(250 - 52 * t2))
        g = int(round(253 - 33 * t2))
        b = int(round(255 - 20 * t2))
        sgdraw.line([(0, ry), (sw - 1, ry)], fill=(r, g, b, 255))
    # Bright white crown highlight along top ridge
    sgdraw.ellipse((sw * 0.16, top_pad - sh * 0.04, sw * 0.88, top_pad + sh * 0.14), fill=(255, 255, 255, 195))
    snow_layer.paste(sgrad, (0, 0), smask)
    canvas.alpha_composite(snow_layer)

    # 3. Rich 3-leaf serrated holly bouquet tucked directly into the snowbank
    holly_layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    hdraw = ImageDraw.Draw(holly_layer)

    def _draw_detailed_leaf(
        ox: float,
        oy: float,
        angle_deg: float,
        length: float,
        half_w: float,
        col_top: tuple[int, int, int, int],
        col_bot: tuple[int, int, int, int],
        vein_col: tuple[int, int, int, int],
    ) -> None:
        rad_a = math.radians(angle_deg)
        ca, sa = math.cos(rad_a), math.sin(rad_a)

        def pt(lx: float, ly: float) -> tuple[float, float]:
            return (ox + lx * ca - ly * sa, oy + lx * sa + ly * ca)

        # Upper half of spiky holly leaf (3 scalloped points + sharp tip)
        upper = [
            pt(0.0, 0.0),
            pt(length * 0.16, -half_w * 0.58),
            pt(length * 0.26, -half_w * 0.92),
            pt(length * 0.40, -half_w * 0.56),
            pt(length * 0.58, -half_w * 0.96),
            pt(length * 0.72, -half_w * 0.48),
            pt(length * 0.86, -half_w * 0.62),
            pt(length, 0.0),
        ]
        # Lower half of spiky holly leaf
        lower = [
            pt(0.0, 0.0),
            pt(length * 0.16, half_w * 0.58),
            pt(length * 0.26, half_w * 0.92),
            pt(length * 0.40, half_w * 0.56),
            pt(length * 0.58, half_w * 0.96),
            pt(length * 0.72, half_w * 0.48),
            pt(length * 0.86, half_w * 0.62),
            pt(length, 0.0),
        ]
        full = upper + list(reversed(lower[1:-1]))
        # Subtle dark pine outline for crisp illustrated look
        hdraw.polygon(full, fill=col_bot, outline=(18, 56, 28, 240))
        hdraw.polygon(upper, fill=col_top)

        # Center midrib + fine side veins
        vw = max(2, int(scale * 0.75))
        hdraw.line([pt(length * 0.06, 0.0), pt(length * 0.92, 0.0)], fill=vein_col, width=vw)
        svw = max(1, int(scale * 0.45))
        for frac, side in ((0.28, -1), (0.28, 1), (0.56, -1), (0.56, 1), (0.78, -1), (0.78, 1)):
            hdraw.line(
                [pt(length * (frac - 0.06), 0.0), pt(length * (frac + 0.06), side * half_w * 0.62)],
                fill=vein_col,
                width=svw,
            )

    # Junction sits right at the curved underside of the snowbank
    jx, jy = sw * 0.75, top_pad + sh * 0.28
    # Leaf 1: pointing down-right hugging the right border
    _draw_detailed_leaf(
        jx + sw * 0.02,
        jy + sh * 0.04,
        angle_deg=64,
        length=sh * 0.60,
        half_w=sh * 0.20,
        col_top=(52, 134, 62, 255),
        col_bot=(32, 92, 42, 255),
        vein_col=(118, 186, 110, 210),
    )
    # Leaf 2: pointing down-left reaching cleanly into the card
    _draw_detailed_leaf(
        jx - sw * 0.02,
        jy + sh * 0.04,
        angle_deg=118,
        length=sh * 0.64,
        half_w=sh * 0.21,
        col_top=(60, 146, 70, 255),
        col_bot=(36, 102, 46, 255),
        vein_col=(128, 198, 118, 215),
    )
    # Leaf 3: pointing left tucked snugly under the snow drift
    _draw_detailed_leaf(
        jx - sw * 0.04,
        jy - sh * 0.02,
        angle_deg=172,
        length=sw * 0.34,
        half_w=sh * 0.19,
        col_top=(68, 156, 76, 255),
        col_bot=(40, 110, 50, 255),
        vein_col=(136, 206, 126, 220),
    )

    # Soft drop shadow under holly leaves onto card
    h_shadow = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    h_alpha = holly_layer.getchannel("A")
    sh_fill = Image.new("RGBA", (sw, sh), (4, 12, 8, 125))
    h_shadow.paste(sh_fill, (int(scale * 0.8), int(scale * 1.8)), h_alpha)
    h_shadow = h_shadow.filter(ImageFilter.GaussianBlur(radius=max(2.0, scale * 1.1)))
    canvas.alpha_composite(h_shadow)
    canvas.alpha_composite(holly_layer)

    # 4. 3 plump, 3D-shaded glossy crimson berries nestled right at the junction
    berry_layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    bdraw = ImageDraw.Draw(berry_layer)
    br = max(5.0, sh * 0.115)

    def _draw_berry(bx: float, by: float, r: float) -> None:
        # Soft contact shadow
        bdraw.ellipse((bx - r, by - r + scale, bx + r, by + r + scale * 1.4), fill=(25, 4, 6, 120))
        # Deep dark crimson base
        bdraw.ellipse((bx - r, by - r, bx + r, by + r), fill=(136, 18, 24, 255))
        # Rich crimson midtone shifted slightly up-left
        bdraw.ellipse((bx - r * 0.88, by - r * 0.90, bx + r * 0.78, by + r * 0.72), fill=(208, 36, 42, 255))
        # Bright glossy red inner glow
        bdraw.ellipse((bx - r * 0.68, by - r * 0.72, bx + r * 0.32, by + r * 0.25), fill=(238, 76, 78, 235))
        # Crisp white specular highlight dot
        hr = r * 0.28
        bdraw.ellipse((bx - r * 0.52, by - r * 0.56, bx - r * 0.52 + hr, by - r * 0.56 + hr), fill=(255, 224, 224, 245))

    _draw_berry(jx - br * 0.18, jy + br * 0.72, br * 0.98)
    _draw_berry(jx + br * 0.68, jy + br * 0.10, br * 0.96)
    _draw_berry(jx - br * 0.25, jy - br * 0.35, br * 1.02)

    canvas.alpha_composite(berry_layer)

    out = canvas.resize((w, h), Image.Resampling.LANCZOS)
    _PIL_CACHE[key] = out
    return out


def make_snow_holly_corner(
    width: int = 96,
    height: int = 56,
    *,
    bg_color: str = CARD_DARK,
    outer_bg: str = SIDE_DARK,
    border_color: str = "#2B4239",
    radius: int = 12,
) -> ctk.CTkImage:
    w = max(48, int(width))
    h = max(32, int(height))
    rad = max(0, int(radius))
    pil = render_snow_holly_corner_pil(
        w,
        h,
        bg_color=bg_color,
        outer_bg=outer_bg,
        border_color=border_color,
        radius=rad,
    )
    return _to_ctk(("snow_holly_corner", w, h, bg_color, outer_bg, border_color, rad), pil)


def render_version_sprig_pil(
    width: int = 68,
    height: int = 40,
    *,
    bg_color: str = SIDE_DARK,
) -> Image.Image:
    """Render a curved botanical mistletoe/holly sprig cradling the v1.0.1 pill.

    Features a slender curving stem on the left/bottom with paired small pine/olive
    leaves, a tiny accent berry along the stem, and 2 serrated holly leaves + 3 glossy
    3D crimson berries blossoming at the lower-right of the pill.
    """
    w = max(44, int(width))
    h = max(28, int(height))
    key = ("version_sprig", w, h, bg_color)
    cached = _PIL_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 4
    sw, sh = w * scale, h * scale
    canvas = Image.new("RGBA", (sw, sh), _hex_rgba(bg_color, 255))
    art = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(art)

    # 1. Graceful curved stem wrapping from left of pill -> under pill -> lower-right
    stem_pts: list[tuple[float, float]] = []
    # Quadratic Bezier curve from left-top (0.14, 0.24) through bottom-left (0.28, 0.72) to right (0.80, 0.56)
    p0 = (sw * 0.14, sh * 0.22)
    p1 = (sw * 0.26, sh * 0.78)
    p2 = (sw * 0.79, sh * 0.54)
    for i in range(25):
        t = i / 24.0
        mt = 1.0 - t
        sx = mt * mt * p0[0] + 2 * mt * t * p1[0] + t * t * p2[0]
        sy = mt * mt * p0[1] + 2 * mt * t * p1[1] + t * t * p2[1]
        stem_pts.append((sx, sy))
    draw.line(stem_pts, fill=(54, 102, 62, 240), width=max(2, int(scale * 0.95)), joint="curve")

    # Helper: small slender botanical leaf along the curving stem
    def _small_leaf(ox: float, oy: float, ang_deg: float, length: float, half_w: float, col: tuple[int, int, int, int]) -> None:
        rad_a = math.radians(ang_deg)
        ca, sa = math.cos(rad_a), math.sin(rad_a)

        def pt(lx: float, ly: float) -> tuple[float, float]:
            return (ox + lx * ca - ly * sa, oy + lx * sa + ly * ca)

        poly = [
            pt(0.0, 0.0),
            pt(length * 0.28, -half_w * 0.85),
            pt(length * 0.65, -half_w * 0.78),
            pt(length, 0.0),
            pt(length * 0.65, half_w * 0.78),
            pt(length * 0.28, half_w * 0.85),
        ]
        draw.polygon(poly, fill=col, outline=(22, 56, 32, 220))
        draw.line([pt(length * 0.10, 0.0), pt(length * 0.84, 0.0)], fill=(122, 184, 118, 175), width=max(1, int(scale * 0.4)))

    # Delicate paired leaves sweeping up the left side & along the underside of the pill
    leaf_specs = [
        (0.04, -125, sh * 0.22, sh * 0.068, (66, 134, 72, 255)),
        (0.14, -162, sh * 0.21, sh * 0.064, (54, 118, 62, 255)),
        (0.24, 162, sh * 0.22, sh * 0.068, (62, 128, 68, 255)),
        (0.36, 145, sh * 0.21, sh * 0.065, (50, 114, 58, 255)),
        (0.48, 132, sh * 0.22, sh * 0.068, (68, 138, 74, 255)),
        (0.62, 122, sh * 0.22, sh * 0.068, (54, 120, 62, 255)),
        (0.74, 108, sh * 0.20, sh * 0.064, (64, 132, 70, 255)),
    ]
    for t_pos, ang, l_len, hw, col in leaf_specs:
        idx = min(len(stem_pts) - 1, int(round(t_pos * (len(stem_pts) - 1))))
        lx, ly = stem_pts[idx]
        _small_leaf(lx, ly, ang, l_len, hw, col)

    # 2. Two serrated spiky holly leaves fanning out at bottom-right of the pill
    def _holly_leaf(
        ox: float,
        oy: float,
        ang_deg: float,
        length: float,
        half_w: float,
        col_top: tuple[int, int, int, int],
        col_bot: tuple[int, int, int, int],
    ) -> None:
        rad_a = math.radians(ang_deg)
        ca, sa = math.cos(rad_a), math.sin(rad_a)

        def pt(lx: float, ly: float) -> tuple[float, float]:
            return (ox + lx * ca - ly * sa, oy + lx * sa + ly * ca)

        upper = [
            pt(0.0, 0.0),
            pt(length * 0.20, -half_w * 0.56),
            pt(length * 0.32, -half_w * 0.92),
            pt(length * 0.48, -half_w * 0.52),
            pt(length * 0.66, -half_w * 0.88),
            pt(length * 0.80, -half_w * 0.42),
            pt(length, 0.0),
        ]
        lower = [
            pt(0.0, 0.0),
            pt(length * 0.20, half_w * 0.56),
            pt(length * 0.32, half_w * 0.92),
            pt(length * 0.48, half_w * 0.52),
            pt(length * 0.66, half_w * 0.88),
            pt(length * 0.80, half_w * 0.42),
            pt(length, 0.0),
        ]
        full = upper + list(reversed(lower[1:-1]))
        draw.polygon(full, fill=col_bot, outline=(18, 52, 26, 235))
        draw.polygon(upper, fill=col_top)
        draw.line([pt(length * 0.08, 0.0), pt(length * 0.88, 0.0)], fill=(128, 194, 118, 200), width=max(1, int(scale * 0.55)))

    jx, jy = sw * 0.78, sh * 0.56
    # Spiky holly leaf pointing down-right
    _holly_leaf(jx + sw * 0.02, jy + sh * 0.04, 56, sh * 0.48, sh * 0.16, (62, 146, 70, 255), (36, 98, 46, 255))
    # Spiky holly leaf pointing down-left
    _holly_leaf(jx - sw * 0.02, jy + sh * 0.05, 134, sh * 0.44, sh * 0.15, (56, 136, 64, 255), (32, 90, 42, 255))

    # 3. Glossy 3D crimson berries (1 tiny stem berry + 3-berry cluster at bottom-right)
    def _berry(bx: float, by: float, r: float) -> None:
        draw.ellipse((bx - r, by - r + scale * 0.6, bx + r, by + r + scale * 0.9), fill=(20, 4, 6, 110))
        draw.ellipse((bx - r, by - r, bx + r, by + r), fill=(138, 20, 26, 255))
        draw.ellipse((bx - r * 0.85, by - r * 0.88, bx + r * 0.78, by + r * 0.72), fill=(206, 40, 46, 255))
        draw.ellipse((bx - r * 0.64, by - r * 0.68, bx + r * 0.30, by + r * 0.24), fill=(238, 80, 82, 230))
        hr = max(1.5, r * 0.30)
        draw.ellipse((bx - r * 0.48, by - r * 0.52, bx - r * 0.48 + hr, by - r * 0.52 + hr), fill=(255, 224, 224, 240))

    # Tiny accent berry halfway along the curved stem (just like reference!)
    mid_x, mid_y = stem_pts[int(len(stem_pts) * 0.35)]
    _berry(mid_x + sw * 0.01, mid_y - sh * 0.03, max(3.5, sh * 0.068))

    # 3-berry cluster right at the lower-right corner of the v1.0.1 pill
    br = max(4.5, sh * 0.095)
    _berry(jx - br * 0.22, jy + br * 0.62, br * 0.94)
    _berry(jx + br * 0.66, jy + br * 0.16, br * 0.92)
    _berry(jx - br * 0.14, jy - br * 0.28, br * 1.00)

    canvas.alpha_composite(art)
    out = canvas.resize((w, h), Image.Resampling.LANCZOS)
    _PIL_CACHE[key] = out
    return out


def make_version_sprig(
    width: int = 68,
    height: int = 40,
    *,
    bg_color: str = SIDE_DARK,
) -> ctk.CTkImage:
    w = max(44, int(width))
    h = max(28, int(height))
    pil = render_version_sprig_pil(w, h, bg_color=bg_color)
    return _to_ctk(("version_sprig", w, h, bg_color), pil)


# ---------------------------------------------------------------------------
# 5. Red ribbon bow (for selected Server Mode segment)
# ---------------------------------------------------------------------------

def render_bow_pil(size: int = 18, *, bg_color: str | None = None) -> Image.Image:
    """Render a cute festive red ribbon bow."""
    sz = max(12, int(size))
    key = ("bow", sz, bg_color or "")
    cached = _PIL_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 2
    s = sz * scale
    base_fill = _hex_rgba(bg_color, 255) if bg_color else (0, 0, 0, 0)
    canvas = Image.new("RGBA", (s, s), base_fill)
    draw = ImageDraw.Draw(canvas)

    red = (218, 44, 42, 255)
    dark = (152, 24, 24, 255)
    hi = (255, 130, 124, 220)

    # Ribbon tails
    draw.polygon([(s * 0.46, s * 0.52), (s * 0.24, s * 0.90), (s * 0.38, s * 0.86), (s * 0.50, s * 0.62)], fill=dark)
    draw.polygon([(s * 0.54, s * 0.52), (s * 0.76, s * 0.90), (s * 0.62, s * 0.86), (s * 0.50, s * 0.62)], fill=dark)

    # Left & right loops
    draw.polygon([(s * 0.48, s * 0.48), (s * 0.10, s * 0.16), (s * 0.08, s * 0.60)], fill=red)
    draw.polygon([(s * 0.52, s * 0.48), (s * 0.90, s * 0.16), (s * 0.92, s * 0.60)], fill=red)
    # Loop inner highlights
    draw.polygon([(s * 0.42, s * 0.44), (s * 0.18, s * 0.26), (s * 0.18, s * 0.46)], fill=hi)
    draw.polygon([(s * 0.58, s * 0.44), (s * 0.82, s * 0.26), (s * 0.82, s * 0.46)], fill=hi)

    # Center knot
    kr = s * 0.13
    draw.ellipse((s * 0.50 - kr, s * 0.48 - kr, s * 0.50 + kr, s * 0.48 + kr), fill=(238, 62, 58, 255))

    out = canvas.resize((sz, sz), Image.Resampling.LANCZOS)
    _PIL_CACHE[key] = out
    return out


def make_bow(size: int = 18, *, bg_color: str | None = None) -> ctk.CTkImage:
    sz = max(12, int(size))
    pil = render_bow_pil(sz, bg_color=bg_color)
    return _to_ctk(("bow", sz, bg_color or ""), pil)


def render_seg_bow_pil(
    width: int = 34,
    height: int = 18,
    *,
    top_bg: str = CARD_DARK,
    rim_bg: str = "#1B2B25",
    bottom_bg: str = XMAS_GOLD,
    split_y: int = 10,
    rim_h: int = 3,
) -> Image.Image:
    """Render a lush, wide festive red bow with holly leaves straddling a segment's top edge.

    Composites seamlessly across `top_bg` (card background), `rim_bg` (segmented control's
    3px outer rim), and `bottom_bg` (active gold pill) with zero dark box notches.
    """
    w = max(16, int(width))
    h = max(12, int(height))
    sy = max(2, min(h - 2, int(split_y)))
    rh = max(0, min(sy, int(rim_h)))
    key = ("seg_bow", w, h, top_bg, rim_bg, bottom_bg, sy, rh)
    cached = _PIL_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 2
    sw, sh = w * scale, h * scale
    ssy = sy * scale
    srh = rh * scale

    canvas = Image.new("RGBA", (sw, sh), _hex_rgba(top_bg, 255))
    cdraw = ImageDraw.Draw(canvas)
    if srh > 0:
        cdraw.rectangle((0, ssy - srh, sw - 1, ssy - 1), fill=_hex_rgba(rim_bg, 255))
    cdraw.rectangle((0, ssy, sw - 1, sh - 1), fill=_hex_rgba(bottom_bg, 255))

    bow = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(bow)

    cx = sw * 0.50
    cy = ssy * 0.92

    # Soft shadow cast onto the gold button below the bow
    sh_layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(sh_layer)
    sdraw.ellipse((cx - sw * 0.34, ssy - 1, cx + sw * 0.34, min(sh - 1, ssy + sh * 0.28)), fill=(60, 36, 8, 95))
    sh_layer = sh_layer.filter(ImageFilter.GaussianBlur(radius=2.0))
    # Only show cast shadow on the button (y >= ssy)
    sh_mask = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(sh_mask).rectangle((0, ssy, sw - 1, sh - 1), fill=255)
    canvas.paste(sh_layer, (0, 0), sh_mask)

    # Tiny emerald holly leaves peeking out behind the left & right bow loops
    leaf_dark = (26, 94, 48, 255)
    leaf_light = (46, 134, 70, 255)
    draw.polygon(
        [
            (cx - sw * 0.14, cy + sh * 0.04),
            (cx - sw * 0.44, cy - sh * 0.10),
            (cx - sw * 0.46, cy + sh * 0.14),
            (cx - sw * 0.26, cy + sh * 0.24),
        ],
        fill=leaf_dark,
    )
    draw.polygon(
        [
            (cx + sw * 0.14, cy + sh * 0.04),
            (cx + sw * 0.44, cy - sh * 0.10),
            (cx + sw * 0.46, cy + sh * 0.14),
            (cx + sw * 0.26, cy + sh * 0.24),
        ],
        fill=leaf_light,
    )

    # Flowing ribbon tails draping smoothly onto the gold pill
    tail_col = (168, 32, 38, 255)
    tail_hi = (214, 52, 56, 255)
    draw.polygon(
        [
            (cx - sw * 0.06, cy + sh * 0.04),
            (cx - sw * 0.24, sh * 0.90),
            (cx - sw * 0.15, sh * 0.80),
            (cx - sw * 0.10, sh * 0.92),
            (cx + sw * 0.01, cy + sh * 0.12),
        ],
        fill=tail_col,
    )
    draw.polygon(
        [
            (cx + sw * 0.06, cy + sh * 0.04),
            (cx + sw * 0.24, sh * 0.90),
            (cx + sw * 0.15, sh * 0.80),
            (cx + sw * 0.10, sh * 0.92),
            (cx - sw * 0.01, cy + sh * 0.12),
        ],
        fill=tail_hi,
    )

    # Plump, glossy rounded crimson ribbon loops (left & right)
    red_main = (212, 46, 50, 255)
    red_fold = (138, 22, 28, 255)
    red_hi = (250, 126, 124, 225)

    # Left loop (rounded plump ellipse + inner fold + highlight)
    draw.ellipse((cx - sw * 0.36, sh * 0.08, cx - sw * 0.02, cy + sh * 0.28), fill=red_main)
    draw.ellipse((cx - sw * 0.28, sh * 0.24, cx - sw * 0.08, cy + sh * 0.18), fill=red_fold)
    draw.arc((cx - sw * 0.33, sh * 0.12, cx - sw * 0.06, cy + sh * 0.20), start=195, end=330, fill=red_hi, width=max(2, scale))

    # Right loop
    draw.ellipse((cx + sw * 0.02, sh * 0.08, cx + sw * 0.36, cy + sh * 0.28), fill=red_main)
    draw.ellipse((cx + sw * 0.08, sh * 0.24, cx + sw * 0.28, cy + sh * 0.18), fill=red_fold)
    draw.arc((cx + sw * 0.06, sh * 0.12, cx + sw * 0.33, cy + sh * 0.20), start=210, end=345, fill=red_hi, width=max(2, scale))

    # Rounded bright crimson center knot + subtle specular dot
    kw, kh = sw * 0.095, sh * 0.21
    draw.rounded_rectangle((cx - kw, cy - kh * 0.85, cx + kw, cy + kh * 0.85), radius=max(2, int(kw * 0.65)), fill=(228, 58, 60, 255))
    draw.ellipse((cx - kw * 0.55, cy - kh * 0.55, cx + kw * 0.25, cy - kh * 0.05), fill=(255, 168, 164, 210))

    canvas.alpha_composite(bow)
    out = canvas.resize((w, h), Image.Resampling.LANCZOS)
    _PIL_CACHE[key] = out
    return out


def make_seg_bow(
    width: int = 34,
    height: int = 18,
    *,
    top_bg: str = CARD_DARK,
    rim_bg: str = "#1B2B25",
    bottom_bg: str = XMAS_GOLD,
    split_y: int = 10,
    rim_h: int = 3,
) -> ctk.CTkImage:
    w = max(16, int(width))
    h = max(12, int(height))
    sy = max(2, min(h - 2, int(split_y)))
    rh = max(0, min(sy, int(rim_h)))
    pil = render_seg_bow_pil(
        w, h, top_bg=top_bg, rim_bg=rim_bg, bottom_bg=bottom_bg, split_y=sy, rim_h=rh
    )
    return _to_ctk(("seg_bow", w, h, top_bg, rim_bg, bottom_bg, sy, rh), pil)


# ---------------------------------------------------------------------------
# 6. Gift box (for Add Account button corner)
# ---------------------------------------------------------------------------

def render_gift_pil(size: int = 24, *, bg_color: str | None = None) -> Image.Image:
    """Render a wrapped red-and-gold Christmas gift box."""
    sz = max(12, int(size))
    key = ("gift_box", sz, bg_color or "")
    cached = _PIL_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 2
    s = sz * scale
    base_fill = _hex_rgba(bg_color, 255) if bg_color else (0, 0, 0, 0)
    canvas = Image.new("RGBA", (s, s), base_fill)
    draw = ImageDraw.Draw(canvas)

    # Box body
    draw.rounded_rectangle((s * 0.16, s * 0.38, s * 0.84, s * 0.88), radius=max(2, int(s * 0.07)), fill=(196, 36, 36, 255))
    # Lid
    draw.rounded_rectangle((s * 0.12, s * 0.28, s * 0.88, s * 0.44), radius=max(2, int(s * 0.06)), fill=(224, 52, 50, 255))
    # Gold vertical & horizontal ribbons
    draw.rectangle((s * 0.44, s * 0.28, s * 0.56, s * 0.88), fill=(242, 179, 61, 255))
    draw.rectangle((s * 0.16, s * 0.56, s * 0.84, s * 0.66), fill=(242, 179, 61, 255))
    # Gold bow on top
    draw.ellipse((s * 0.26, s * 0.12, s * 0.50, s * 0.30), outline=(248, 200, 92, 255), width=max(2, int(s * 0.06)))
    draw.ellipse((s * 0.50, s * 0.12, s * 0.74, s * 0.30), outline=(248, 200, 92, 255), width=max(2, int(s * 0.06)))
    draw.ellipse((s * 0.44, s * 0.22, s * 0.56, s * 0.34), fill=(255, 224, 130, 255))

    out = canvas.resize((sz, sz), Image.Resampling.LANCZOS)
    _PIL_CACHE[key] = out
    return out


def make_gift(size: int = 24, *, bg_color: str | None = None) -> ctk.CTkImage:
    sz = max(12, int(size))
    pil = render_gift_pil(sz, bg_color=bg_color)
    return _to_ctk(("gift_box", sz, bg_color or ""), pil)


# ---------------------------------------------------------------------------
# 7. Festive icons: Sleigh, Snowflake, Sparkle
# ---------------------------------------------------------------------------

def render_sleigh_icon_pil(size: int = 18, color: str = XMAS_GOLD) -> Image.Image:
    """Render a colorful mini Santa sleigh icon (red body, gold runners, green sack)."""
    sz = max(12, int(size))
    key = ("sleigh_icon", sz, color)
    cached = _PIL_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 2
    s = sz * scale
    canvas = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    gold = _hex_rgba(color, 255)
    red = (224, 52, 50, 255)
    green = (46, 204, 113, 255)
    sw = max(2, int(s * 0.09))

    # Green gift sack tucked in the sleigh
    draw.ellipse((s * 0.20, s * 0.16, s * 0.50, s * 0.50), fill=green)
    # Red curved sleigh body
    body = [(s * 0.14, s * 0.32), (s * 0.32, s * 0.32), (s * 0.44, s * 0.50), (s * 0.78, s * 0.46), (s * 0.72, s * 0.66), (s * 0.22, s * 0.66)]
    draw.polygon(body, fill=red)
    # Gold top trim
    draw.line([(s * 0.15, s * 0.33), (s * 0.32, s * 0.33), (s * 0.44, s * 0.50), (s * 0.77, s * 0.47)], fill=gold, width=max(1, int(sw * 0.7)))
    # Gold runner & struts
    draw.line([(s * 0.30, s * 0.64), (s * 0.28, s * 0.80)], fill=gold, width=sw)
    draw.line([(s * 0.64, s * 0.64), (s * 0.66, s * 0.80)], fill=gold, width=sw)
    draw.line([(s * 0.12, s * 0.80), (s * 0.78, s * 0.80), (s * 0.88, s * 0.72), (s * 0.90, s * 0.60)], fill=gold, width=sw, joint="curve")

    out = canvas.resize((sz, sz), Image.Resampling.LANCZOS)
    _PIL_CACHE[key] = out
    return out


def make_sleigh_icon(size: int = 18, color: str = XMAS_GOLD) -> ctk.CTkImage:
    sz = max(12, int(size))
    pil = render_sleigh_icon_pil(sz, color=color)
    return _to_ctk(("sleigh_icon", sz, color), pil)


def render_snowflake_icon_pil(size: int = 14, color: str = XMAS_ICE_FG) -> Image.Image:
    """Render a crisp 6-point snowflake icon."""
    sz = max(12, int(size))
    key = ("snowflake_icon", sz, color)
    cached = _PIL_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 2
    s = sz * scale
    canvas = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    col = _hex_rgba(color, 255)
    sw = max(1, int(round(s * 0.075)))
    cx, cy = s * 0.50, s * 0.50
    r_arm = s * 0.40
    r_br = s * 0.13

    for deg in (0, 60, 120, 180, 240, 300):
        rad = math.radians(deg)
        ex, ey = cx + r_arm * math.cos(rad), cy + r_arm * math.sin(rad)
        draw.line([(cx, cy), (ex, ey)], fill=col, width=sw)
        bx, by = cx + r_arm * 0.60 * math.cos(rad), cy + r_arm * 0.60 * math.sin(rad)
        for delta in (-42, 42):
            brad = math.radians(deg + delta)
            draw.line([(bx, by), (bx + r_br * math.cos(brad), by + r_br * math.sin(brad))], fill=col, width=max(1, sw))

    out = canvas.resize((sz, sz), Image.Resampling.LANCZOS)
    _PIL_CACHE[key] = out
    return out


def make_snowflake_icon(size: int = 14, color: str = XMAS_ICE_FG) -> ctk.CTkImage:
    sz = max(12, int(size))
    pil = render_snowflake_icon_pil(sz, color=color)
    return _to_ctk(("snowflake_icon", sz, color), pil)


def render_sparkle_icon_pil(size: int = 14, color: str = XMAS_GOLD_LIGHT) -> Image.Image:
    """Render a 4-point golden Christmas sparkle."""
    sz = max(12, int(size))
    key = ("sparkle_icon", sz, color)
    cached = _PIL_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 2
    s = sz * scale
    canvas = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    col = _hex_rgba(color, 255)

    cx, cy = s * 0.48, s * 0.52
    ro, ri = s * 0.40, s * 0.11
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
    draw.polygon(pts, fill=col)

    out = canvas.resize((sz, sz), Image.Resampling.LANCZOS)
    _PIL_CACHE[key] = out
    return out


def make_sparkle_icon(size: int = 14, color: str = XMAS_GOLD_LIGHT) -> ctk.CTkImage:
    sz = max(12, int(size))
    pil = render_sparkle_icon_pil(sz, color=color)
    return _to_ctk(("sparkle_icon", sz, color), pil)


# ---------------------------------------------------------------------------
# 8. Candy-cane progress bar (for Event Timer card)
# ---------------------------------------------------------------------------

def render_candy_cane_bar_pil(
    width: int,
    height: int = 10,
    fraction: float = 0.5,
    *,
    track_color: str = CARD_2_DARK,
    bg_color: str | None = CARD_DARK,
) -> Image.Image:
    """Render a 4x supersampled glossy 3D peppermint candy-cane progress bar."""
    w = max(12, int(width))
    h = max(4, int(height))
    frac = max(0.0, min(1.0, float(fraction)))
    pct = int(round(frac * 100))
    key = ("candy_bar", w, h, pct, track_color, bg_color or "")
    cached = _PIL_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 4
    sw, sh = w * scale, h * scale
    rad = sh // 2

    base_fill = _hex_rgba(bg_color, 255) if bg_color else (0, 0, 0, 0)
    canvas = Image.new("RGBA", (sw, sh), base_fill)
    draw = ImageDraw.Draw(canvas)

    # Recessed pill track with subtle frosted pine inner rim
    draw.rounded_rectangle(
        (0, 0, sw - 1, sh - 1),
        radius=rad,
        fill=_hex_rgba(track_color, 255),
        outline=(43, 66, 57, 220),
        width=max(2, scale),
    )
    # Subtle top inset shadow inside track
    track_mask = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(track_mask).rounded_rectangle(
        (scale, scale, sw - 1 - scale, sh - 1 - scale),
        radius=max(1, rad - scale),
        fill=255,
    )
    inset = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    ImageDraw.Draw(inset).rectangle((0, 0, sw - 1, max(2, int(sh * 0.36))), fill=(6, 14, 11, 85))
    canvas.paste(inset, (0, 0), track_mask)

    inner_x0 = scale
    inner_y0 = scale
    inner_h = max(2, sh - scale * 2)
    inner_w = max(2, sw - scale * 2)
    fill_w = int(round(inner_w * (pct / 100.0)))

    if fill_w >= 4:
        # 1. Smooth diagonal crimson & frosted cream peppermint stripes
        stripe_layer = Image.new("RGBA", (sw, sh), (192, 46, 54, 255))
        sdraw = ImageDraw.Draw(stripe_layer)
        stripe_w = max(8, int(inner_h * 0.78))
        period = int(stripe_w * 2.15)
        slant = int(inner_h * 0.92)
        for x0 in range(-slant - period, inner_x0 + fill_w + period * 2, period):
            # Main frosted cream-white peppermint stripe
            poly = [
                (x0, sh),
                (x0 + stripe_w, sh),
                (x0 + stripe_w + slant, 0),
                (x0 + slant, 0),
            ]
            sdraw.polygon(poly, fill=(238, 246, 250, 255))
            # Subtle warm rose-crimson edge highlight beside each white stripe
            thin = max(2, int(stripe_w * 0.16))
            edge_poly = [
                (x0 + stripe_w, sh),
                (x0 + stripe_w + thin, sh),
                (x0 + stripe_w + thin + slant, 0),
                (x0 + stripe_w + slant, 0),
            ]
            sdraw.polygon(edge_poly, fill=(224, 96, 102, 210))

        # 2. Cylindrical 3D candy-cane shading (glossy glass highlight + curved underside shadow)
        shade = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        shdraw = ImageDraw.Draw(shade)
        for ry in range(inner_y0, inner_y0 + inner_h):
            ny = (ry - inner_y0) / max(1.0, float(inner_h - 1))
            if ny < 0.42:
                # Glossy lacquer specular streak near upper third
                bell = math.exp(-((ny - 0.22) / 0.14) ** 2)
                a = int(round(135 * bell))
                if a > 0:
                    shdraw.line([(0, ry), (sw - 1, ry)], fill=(255, 255, 255, a))
            elif ny > 0.62:
                # Soft curved bottom shadow for round 3D tube depth
                t = (ny - 0.62) / 0.38
                a = int(round(110 * (t ** 1.4)))
                shdraw.line([(0, ry), (sw - 1, ry)], fill=(38, 8, 12, a))
        stripe_layer.alpha_composite(shade)

        # 3. Subtle frost-white leading edge gleam at the progress tip
        tip_x = inner_x0 + fill_w
        tip_r = max(4, int(inner_h * 0.55))
        tip_glow = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        ImageDraw.Draw(tip_glow).ellipse(
            (tip_x - tip_r, inner_y0 - 2, tip_x + tip_r * 0.4, inner_y0 + inner_h + 2),
            fill=(255, 248, 242, 130),
        )
        tip_glow = tip_glow.filter(ImageFilter.GaussianBlur(radius=max(1.5, scale * 0.7)))
        stripe_layer.alpha_composite(tip_glow)

        fill_rad = min(inner_h // 2, max(2, fill_w // 2))
        mask = Image.new("L", (sw, sh), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (inner_x0, inner_y0, inner_x0 + fill_w - 1, inner_y0 + inner_h - 1),
            radius=fill_rad,
            fill=255,
        )
        canvas.paste(stripe_layer, (0, 0), mask)

    out = canvas.resize((w, h), Image.Resampling.LANCZOS)
    _PIL_CACHE[key] = out
    return out


def make_candy_cane_bar(
    width: int,
    height: int = 10,
    fraction: float = 0.5,
    *,
    track_color: str = CARD_2_DARK,
    bg_color: str = CARD_DARK,
) -> ctk.CTkImage:
    w = max(12, int(width))
    h = max(4, int(height))
    pct = int(round(max(0.0, min(1.0, float(fraction))) * 100))
    pil = render_candy_cane_bar_pil(w, h, pct / 100.0, track_color=track_color, bg_color=bg_color)
    return _to_ctk(("candy_bar", w, h, pct, track_color, bg_color), pil)


# ---------------------------------------------------------------------------
# 9. Dashed candy-cane active nav pill
# ---------------------------------------------------------------------------

def render_dashed_pill_pil(
    width: int,
    height: int = 38,
    *,
    fill: str = XMAS_RED,
    dash_color: str = SNOW,
    bg_color: str = SIDE_DARK,
    radius: int = 9,
) -> Image.Image:
    """Render a red rounded nav pill with a diagonal candy-cane dashed border."""
    w = max(24, int(width))
    h = max(16, int(height))
    key = ("dashed_pill", w, h, fill, dash_color, bg_color, radius)
    cached = _PIL_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 2
    sw, sh = w * scale, h * scale
    rad = min(radius * scale, sh // 2)
    border = max(5, int(3.5 * scale))

    # Candy-cane striped outer ring
    stripes = Image.new("RGBA", (sw, sh), _hex_rgba(fill, 255))
    sdraw = ImageDraw.Draw(stripes)
    stripe_w = max(6, int(5.5 * scale))
    period = stripe_w * 2
    for x0 in range(-sh, sw + period, period):
        sdraw.polygon(
            [
                (x0, sh),
                (x0 + stripe_w, sh),
                (x0 + stripe_w + sh, 0),
                (x0 + sh, 0),
            ],
            fill=_hex_rgba(dash_color, 235),
        )

    outer_mask = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(outer_mask).rounded_rectangle((0, 0, sw - 1, sh - 1), radius=rad, fill=255)

    canvas = Image.new("RGBA", (sw, sh), _hex_rgba(bg_color, 255))
    canvas.paste(stripes, (0, 0), outer_mask)

    # Solid inner red fill leaving the candy-cane border visible around the perimeter
    idraw = ImageDraw.Draw(canvas)
    idraw.rounded_rectangle(
        (border, border, sw - 1 - border, sh - 1 - border),
        radius=max(2, rad - border),
        fill=_hex_rgba(fill, 255),
    )

    out = canvas.resize((w, h), Image.Resampling.LANCZOS)
    _PIL_CACHE[key] = out
    return out


def make_dashed_pill(
    width: int,
    height: int = 38,
    *,
    fill: str = XMAS_RED,
    dash_color: str = SNOW,
    bg_color: str = SIDE_DARK,
    radius: int = 9,
) -> ctk.CTkImage:
    w = max(24, int(width))
    h = max(16, int(height))
    pil = render_dashed_pill_pil(w, h, fill=fill, dash_color=dash_color, bg_color=bg_color, radius=radius)
    return _to_ctk(("dashed_pill", w, h, fill, dash_color, bg_color, radius), pil)


# ---------------------------------------------------------------------------
# 10. Avatar decoration (Santa hat or holly wreath)
# ---------------------------------------------------------------------------

def decorate_avatar(img: Image.Image | None, style: str = "hat") -> Image.Image:
    """Overlay a Santa hat or holly wreath onto a circular avatar PIL image.

    Renders onto a 1.25x transparent canvas so the Santa hat perched on top-right
    isn't clipped. Safe on None or tiny input images.
    """
    if img is None:
        base = Image.new("RGBA", (36, 36), (0, 0, 0, 0))
    else:
        base = img.convert("RGBA")

    bw, bh = base.size
    side = max(12, min(bw, bh))
    if bw != side or bh != side:
        base = base.resize((side, side), Image.Resampling.LANCZOS)

    out_side = max(15, int(round(side * 1.25)))
    scale = 2
    s = out_side * scale
    av_s = side * scale

    canvas = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    # Place avatar slightly lower-left so the top-right Santa hat has room
    av_x = (s - av_s) // 2 - int(s * 0.03) if style == "hat" else (s - av_s) // 2
    av_y = (s - av_s) // 2 + int(s * 0.05) if style == "hat" else (s - av_s) // 2
    av_big = base.resize((av_s, av_s), Image.Resampling.LANCZOS)
    canvas.alpha_composite(av_big, (av_x, av_y))

    draw = ImageDraw.Draw(canvas)

    if style == "wreath":
        cx = av_x + av_s / 2.0
        cy = av_y + av_s / 2.0
        ring_r = av_s * 0.50
        leaf_r = max(2.5, av_s * 0.115)
        # Pine wreath leaves around circle perimeter
        for i in range(20):
            ang = math.radians(i * 18)
            lx = cx + ring_r * math.cos(ang)
            ly = cy + ring_r * math.sin(ang)
            col = (26, 114, 54, 245) if i % 2 == 0 else (38, 146, 70, 245)
            draw.ellipse((lx - leaf_r, ly - leaf_r, lx + leaf_r, ly + leaf_r), fill=col)
        # Tiny red berries & gold accents around the wreath
        br = max(1.5, av_s * 0.05)
        for i in range(0, 20, 3):
            ang = math.radians(i * 18 + 9)
            bx = cx + ring_r * math.cos(ang)
            by = cy + ring_r * math.sin(ang)
            col = (224, 42, 42, 255) if (i % 6 == 0) else (246, 196, 74, 255)
            draw.ellipse((bx - br, by - br, bx + br, by + br), fill=col)
        # Little red bow at bottom center
        bow_img = render_bow_pil(max(12, int(round(side * 0.42)))).resize(
            (int(av_s * 0.42), int(av_s * 0.42)), Image.Resampling.LANCZOS
        )
        bx = int(cx - bow_img.width / 2)
        by = int(cy + ring_r - bow_img.height * 0.42)
        canvas.alpha_composite(bow_img, (bx, by))
    else:
        # Santa hat tilted ~20 degrees perched on the upper-right of the avatar
        hat_layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        hdraw = ImageDraw.Draw(hat_layer)
        # Draw unrotated hat centered near top of canvas, then rotate -22 deg (clockwise tilt to right)
        hx = av_x + av_s * 0.58
        hy = av_y + av_s * 0.14
        hw = av_s * 0.72
        hh = av_s * 0.52

        # Soft shadow under brim
        hdraw.rounded_rectangle(
            (hx - hw * 0.52, hy - hh * 0.06, hx + hw * 0.52, hy + hh * 0.24),
            radius=max(2, int(hh * 0.14)),
            fill=(0, 0, 0, 75),
        )
        # Crimson hat cone curving slightly toward the right
        cone = [
            (hx - hw * 0.44, hy + hh * 0.06),
            (hx - hw * 0.14, hy - hh * 0.58),
            (hx + hw * 0.22, hy - hh * 0.68),
            (hx + hw * 0.56, hy - hh * 0.26),
            (hx + hw * 0.44, hy + hh * 0.06),
        ]
        hdraw.polygon(cone, fill=(214, 38, 38, 255))
        # Highlight along left slope of cone
        hdraw.polygon(
            [
                (hx - hw * 0.34, hy + hh * 0.02),
                (hx - hw * 0.10, hy - hh * 0.50),
                (hx + hw * 0.12, hy - hh * 0.56),
                (hx - hw * 0.06, hy + hh * 0.02),
            ],
            fill=(238, 72, 68, 210),
        )
        # Fluffy white fur brim
        hdraw.rounded_rectangle(
            (hx - hw * 0.52, hy - hh * 0.12, hx + hw * 0.52, hy + hh * 0.18),
            radius=max(2, int(hh * 0.14)),
            fill=(248, 251, 255, 255),
        )
        # White pom-pom at hat tip
        pr = max(2.5, av_s * 0.12)
        px, py = hx + hw * 0.56, hy - hh * 0.24
        hdraw.ellipse((px - pr, py - pr, px + pr, py + pr), fill=(252, 254, 255, 255))

        hat_layer = hat_layer.rotate(-20, resample=Image.Resampling.BICUBIC, center=(hx, hy))
        canvas.alpha_composite(hat_layer)

    return canvas.resize((out_side, out_side), Image.Resampling.LANCZOS)


# ---------------------------------------------------------------------------
# 11. Helper to place click-passthrough decorative overlays
# ---------------------------------------------------------------------------

def bind_passthrough(overlay: ctk.CTkLabel, target: Any) -> None:
    """Forward left-clicks on a decorative overlay label to the widget underneath."""
    def _forward(_event=None) -> None:
        try:
            if hasattr(target, "_clicked"):
                target._clicked()
            elif hasattr(target, "invoke"):
                target.invoke()
            else:
                target.event_generate("<Button-1>")
        except Exception:
            pass

    overlay.bind("<Button-1>", _forward)


# ---------------------------------------------------------------------------
# 12. Animated Snowfall ("Snow Down") Event Timer Card
# ---------------------------------------------------------------------------

def render_snow_card_bg_pil(
    width: int,
    height: int = 104,
    *,
    bg_color: str = CARD_DARK,
    outer_bg: str = SIDE_DARK,
    border_color: str = "#2B4239",
    radius: int = 12,
) -> Image.Image:
    """Render the winter-atmosphere rounded background for the snowfall event card.

    Draws at 2x supersampling with a deep evergreen base, a gentle cool winter mist
    under the top snowdrifts, and a whisper of soft frost along the bottom inner rim.
    """
    w = max(60, int(width))
    h = max(48, int(height))
    rad = max(0, int(radius))
    key = ("snow_card_bg", w, h, bg_color, outer_bg, border_color, rad)
    cached = _PIL_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 2
    sw, sh = w * scale, h * scale
    srad = min(rad * scale, sw // 2, sh // 2)

    canvas = Image.new("RGBA", (sw, sh), _hex_rgba(outer_bg, 255))
    card_mask = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(card_mask).rounded_rectangle((0, 0, sw - 1, sh - 1), radius=srad, fill=255)

    br, bg_g, bb, _ = _hex_rgba(bg_color, 255)
    interior = Image.new("RGBA", (sw, sh), (br, bg_g, bb, 255))
    idraw = ImageDraw.Draw(interior)

    # Subtle wintry sky-frost gradient near the top fading seamlessly into card_bg
    top_band = max(1, int(sh * 0.44))
    for ry in range(top_band):
        t = (1.0 - ry / float(top_band)) ** 1.7
        r = max(0, min(255, int(round(br + t * 8))))
        g = max(0, min(255, int(round(bg_g + t * 14))))
        b = max(0, min(255, int(round(bb + t * 16))))
        idraw.line([(0, ry), (sw - 1, ry)], fill=(r, g, b, 255))

    # Very subtle icy glow mist under both top snow caps
    mist = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    mdraw = ImageDraw.Draw(mist)
    mdraw.ellipse((-sw * 0.05, -sh * 0.16, sw * 0.48, sh * 0.34), fill=(176, 224, 240, 26))
    mdraw.ellipse((sw * 0.56, -sh * 0.16, sw * 1.05, sh * 0.32), fill=(176, 224, 240, 22))
    # Delicate settled frost sheen hugging the bottom inner rim
    mdraw.ellipse((sw * 0.04, sh * 0.86, sw * 0.96, sh * 1.12), fill=(210, 238, 248, 28))
    mist = mist.filter(ImageFilter.GaussianBlur(radius=max(4.0, sh * 0.07)))
    interior.alpha_composite(mist)

    canvas.paste(interior, (0, 0), card_mask)

    if border_color:
        ImageDraw.Draw(canvas).rounded_rectangle(
            (0, 0, sw - 1, sh - 1),
            radius=srad,
            outline=_hex_rgba(border_color, 255),
            width=max(2, scale),
        )

    out = canvas.resize((w, h), Image.Resampling.LANCZOS)
    _PIL_CACHE[key] = out
    return out


def render_snow_card_overlay_pil(
    width: int,
    height: int = 104,
    *,
    outer_bg: str = SIDE_DARK,
    border_color: str = "#2B4239",
    radius: int = 12,
) -> Image.Image:
    """Render the transparent-interior top frame overlay for the snowfall event card.

    Provides:
    1. Pixel-perfect rounded-corner clip mask in `outer_bg` so falling flakes stay
       strictly inside the rounded silhouette.
    2. Crisp continuous 1px card border.
    3. Plump billowy top-left and top-right snow caps with cool shading & soft cast
       shadow so snowflakes appear to emerge naturally from underneath the snowdrifts.
    """
    w = max(60, int(width))
    h = max(48, int(height))
    rad = max(0, int(radius))
    key = ("snow_card_overlay", w, h, outer_bg, border_color, rad)
    cached = _PIL_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 2
    sw, sh = w * scale, h * scale
    srad = min(rad * scale, sw // 2, sh // 2)

    # 1. Outer rounded-corner clip mask (opaque outside rounded rect, fully transparent inside)
    canvas = Image.new("RGBA", (sw, sh), _hex_rgba(outer_bg, 255))
    inner_hole = Image.new("L", (sw, sh), 255)
    ImageDraw.Draw(inner_hole).rounded_rectangle((0, 0, sw - 1, sh - 1), radius=srad, fill=0)
    canvas.putalpha(inner_hole)

    # 2. Crisp continuous 1px card border
    if border_color:
        b_layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        ImageDraw.Draw(b_layer).rounded_rectangle(
            (0, 0, sw - 1, sh - 1),
            radius=srad,
            outline=_hex_rgba(border_color, 255),
            width=max(2, scale),
        )
        canvas.alpha_composite(b_layer)

    # 3. Plump billowy snow caps perched cleanly on top-left and top-right corners
    snow_layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(snow_layer)

    cap_h = max(14 * scale, int(sh * 0.165))
    cap_l_w = min(int(sw * 0.43), int(80 * scale))
    cap_r_w = min(int(sw * 0.35), int(66 * scale))

    snow_main = _hex_rgba(SNOW, 255)
    snow_shade = (182, 208, 222, 232)
    snow_hi = (255, 255, 255, 255)
    drop_shadow = (10, 22, 18, 95)

    def _draw_cap_mounds(mounds: list[tuple[float, float, float, float]]) -> None:
        sh_drop = max(2, int(2.4 * scale))
        sh_off = max(1, int(1.4 * scale))
        for cx, cy, rx, ry in mounds:
            sdraw.ellipse((cx - rx, cy - ry + sh_drop, cx + rx, cy + ry + sh_drop), fill=drop_shadow)
        for cx, cy, rx, ry in mounds:
            sdraw.ellipse((cx - rx, cy - ry + sh_off, cx + rx, cy + ry + sh_off), fill=snow_shade)
        for cx, cy, rx, ry in mounds:
            sdraw.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=snow_main)
        for cx, cy, rx, ry in mounds:
            sdraw.ellipse((cx - rx * 0.72, cy - ry * 0.78, cx + rx * 0.72, cy + ry * 0.12), fill=snow_hi)

    # Left billowy snowbank hugging the top-left rounded corner cleanly
    _draw_cap_mounds([
        (cap_l_w * 0.13, cap_h * 0.62, cap_l_w * 0.10, cap_h * 0.28),
        (cap_l_w * 0.29, cap_h * 0.40, cap_l_w * 0.21, cap_h * 0.34),
        (cap_l_w * 0.54, cap_h * 0.32, cap_l_w * 0.21, cap_h * 0.26),
        (cap_l_w * 0.78, cap_h * 0.22, cap_l_w * 0.17, cap_h * 0.16),
    ])

    # Right billowy snowbank hugging the top-right rounded corner cleanly
    rx0 = sw - cap_r_w
    _draw_cap_mounds([
        (rx0 + cap_r_w * 0.22, cap_h * 0.22, cap_r_w * 0.17, cap_h * 0.16),
        (rx0 + cap_r_w * 0.46, cap_h * 0.32, cap_r_w * 0.21, cap_h * 0.26),
        (rx0 + cap_r_w * 0.71, cap_h * 0.40, cap_r_w * 0.21, cap_h * 0.34),
        (rx0 + cap_r_w * 0.87, cap_h * 0.62, cap_r_w * 0.10, cap_h * 0.28),
    ])

    # Subtle frosty rim along the bottom inner curve for a cozy snow-globe feel
    rim = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    rdraw = ImageDraw.Draw(rim)
    rdraw.ellipse((sw * 0.04, sh - 5 * scale, sw * 0.96, sh + 5 * scale), fill=(218, 240, 250, 34))
    rim = rim.filter(ImageFilter.GaussianBlur(radius=max(2.0, 2.6 * scale)))
    rim_mask = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(rim_mask).rounded_rectangle(
        (scale, scale, sw - 1 - scale, sh - 1 - scale),
        radius=max(1, srad - scale),
        fill=255,
    )
    rim_clipped = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    rim_clipped.paste(rim, (0, 0), rim_mask)
    canvas.alpha_composite(rim_clipped)

    canvas.alpha_composite(snow_layer)
    out = canvas.resize((w, h), Image.Resampling.LANCZOS)
    _PIL_CACHE[key] = out
    return out


def render_snow_particle_pil(
    diameter: int = 6,
    *,
    kind: str = "dot",
    alpha: int = 220,
    tint: str = "white",
) -> Image.Image:
    """Render an anti-aliased RGBA falling-snow sprite ('dot' or 6-point 'crystal').

    Cached by parameters so the live canvas animation creates zero Pillow images per frame.
    """
    d = max(3, int(diameter))
    k = "crystal" if kind == "crystal" else "dot"
    a = max(0, min(255, int(alpha)))
    t = tint if tint in ("white", "ice", "gold") else "white"
    key = ("snow_particle", d, k, a, t)
    cached = _PIL_CACHE.get(key)
    if cached is not None:
        return cached

    palette = {
        "white": ((248, 253, 255), (195, 230, 245)),
        "ice": ((214, 238, 248), (156, 206, 224)),
        "gold": ((255, 242, 194), (242, 198, 108)),
    }
    core_rgb, halo_rgb = palette[t]

    scale = 4
    s = d * scale
    cx = cy = s / 2.0
    canvas = Image.new("RGBA", (s, s), (0, 0, 0, 0))

    if k == "crystal":
        # Soft outer winter glow halo
        halo = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        hdraw = ImageDraw.Draw(halo)
        hr = s * 0.36
        hdraw.ellipse((cx - hr, cy - hr, cx + hr, cy + hr), fill=(*halo_rgb, int(a * 0.38)))
        halo = halo.filter(ImageFilter.GaussianBlur(radius=max(1.2, s * 0.08)))
        canvas.alpha_composite(halo)

        draw = ImageDraw.Draw(canvas)
        sw_main = max(2, int(round(s * 0.075)))
        sw_br = max(1, int(round(s * 0.055)))
        r_arm = s * 0.38
        r_br = s * 0.13
        col = (*core_rgb, a)
        for deg in (0, 60, 120, 180, 240, 300):
            rad_a = math.radians(deg)
            ex, ey = cx + r_arm * math.cos(rad_a), cy + r_arm * math.sin(rad_a)
            draw.line([(cx, cy), (ex, ey)], fill=col, width=sw_main)
            bx, by = cx + r_arm * 0.58 * math.cos(rad_a), cy + r_arm * 0.58 * math.sin(rad_a)
            for delta in (-45, 45):
                brad = math.radians(deg + delta)
                draw.line(
                    [(bx, by), (bx + r_br * math.cos(brad), by + r_br * math.sin(brad))],
                    fill=col,
                    width=sw_br,
                )
        cr = s * 0.09
        draw.ellipse((cx - cr, cy - cr, cx + cr, cy + cr), fill=(255, 255, 255, a))
    else:
        # Soft-glow snow orb with bright core and gentle feathered halo
        halo = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        hdraw = ImageDraw.Draw(halo)
        hr = s * 0.38
        hdraw.ellipse((cx - hr, cy - hr, cx + hr, cy + hr), fill=(*halo_rgb, int(a * 0.52)))
        halo = halo.filter(ImageFilter.GaussianBlur(radius=max(1.0, s * 0.10)))
        canvas.alpha_composite(halo)

        core = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        cdraw = ImageDraw.Draw(core)
        cr = s * 0.25
        cdraw.ellipse((cx - cr, cy - cr, cx + cr, cy + cr), fill=(*core_rgb, a))
        core = core.filter(ImageFilter.GaussianBlur(radius=max(0.5, s * 0.04)))
        canvas.alpha_composite(core)

    out = canvas.resize((d, d), Image.Resampling.LANCZOS)
    _PIL_CACHE[key] = out
    return out


@dataclass
class SnowflakeState:
    """Mutable state for a single parallax falling snowflake."""

    x: float
    y: float
    base_x: float
    vy: float
    sway_amp: float
    sway_freq: float
    sway_phase: float
    tier: int  # 0=far mist, 1=mid glow, 2=hero crystal
    diameter: int
    kind: str  # "dot" | "crystal"
    max_alpha: int
    tint: str  # "ice" | "white" | "gold"
    age: float = 0.0
    opacity: float = 1.0


def _pick_snow_spawn_x(width: float, rng: random.Random) -> float:
    """Bias spawns under the left and right snow caps so snow drifts off the caps."""
    margin = max(6.0, width * 0.04)
    inner_w = max(12.0, width - margin * 2)
    roll = rng.random()
    if roll < 0.36:
        # Under left snow cap
        return rng.uniform(margin, margin + inner_w * 0.40)
    if roll < 0.68:
        # Under right snow cap
        return rng.uniform(width - margin - inner_w * 0.36, width - margin)
    # Across middle open gap
    return rng.uniform(margin, width - margin)


def _compute_flake_opacity(y: float, height: float) -> float:
    """Smoothly fade flakes in beneath the snow caps and out above the bottom rim."""
    top_start = 4.0
    top_fade = max(10.0, height * 0.16)
    bot_end = max(top_start + 8.0, height - 4.0)
    bot_fade = max(12.0, height * 0.18)
    fade_in = max(0.0, min(1.0, (y - top_start) / top_fade))
    fade_out = max(0.0, min(1.0, (bot_end - y) / bot_fade))
    return min(fade_in, fade_out)


def create_snowflakes(
    width: float,
    height: float,
    *,
    count: int = 22,
    seed: int = 2026,
) -> list[SnowflakeState]:
    """Create a 3-tier parallax set of falling snowflakes evenly pre-populated across the card."""
    w = max(40.0, float(width))
    h = max(36.0, float(height))
    n = max(6, int(count))
    rng = random.Random(seed)

    flakes: list[SnowflakeState] = []
    # Tier split: ~36% far mist, ~41% mid glowing dots, ~23% foreground hero crystals
    n_hero = max(2, int(round(n * 0.23)))
    n_far = max(2, int(round(n * 0.36)))
    n_mid = max(2, n - n_hero - n_far)

    tier_specs = (
        # (tier, count, size_choices, vy_range, sway_amp, sway_freq, kind, max_alpha, tint)
        (0, n_far, (4, 5), (12.0, 18.0), (2.5, 4.5), (0.8, 1.4), "dot", 98, "ice"),
        (1, n_mid, (5, 6, 7), (20.0, 30.0), (3.8, 6.5), (1.1, 1.9), "dot", 156, "white"),
        (2, n_hero, (7, 8, 9), (27.0, 38.0), (5.0, 8.5), (1.2, 2.1), "crystal", 184, "white"),
    )
    for tier, tier_count, sizes, vy_rng, amp_rng, freq_rng, kind, max_a, tint in tier_specs:
        for idx in range(tier_count):
            bx = _pick_snow_spawn_x(w, rng)
            # Even vertical stratification with organic jitter so frame 0 looks full & balanced
            y = 6.0 + ((idx + rng.uniform(0.1, 0.9)) / max(1, tier_count)) * max(10.0, h - 14.0)
            phase = rng.uniform(0.0, math.tau)
            amp = rng.uniform(*amp_rng)
            freq = rng.uniform(*freq_rng)
            age = rng.uniform(0.0, 8.0)
            x = max(5.0, min(w - 5.0, bx + math.sin(age * freq + phase) * amp))
            flakes.append(
                SnowflakeState(
                    x=x,
                    y=y,
                    base_x=bx,
                    vy=rng.uniform(*vy_rng),
                    sway_amp=amp,
                    sway_freq=freq,
                    sway_phase=phase,
                    tier=tier,
                    diameter=rng.choice(sizes),
                    kind=kind,
                    max_alpha=max_a,
                    tint=tint,
                    age=age,
                    opacity=_compute_flake_opacity(y, h),
                )
            )
    return flakes


def step_snowflakes(
    flakes: list[SnowflakeState],
    dt: float,
    width: float,
    height: float,
    *,
    wind_time: float = 0.0,
    speed_mult: float = 1.0,
    rng: random.Random | None = None,
) -> None:
    """Advance all snowflakes by `dt` seconds with cohesive winter breeze sway & soft fade."""
    w = max(40.0, float(width))
    h = max(36.0, float(height))
    step_dt = max(0.0, min(0.25, float(dt)))
    mult = max(0.2, min(4.0, float(speed_mult)))
    rand = rng if rng is not None else random
    # Gentle cohesive breeze that waves softly left/right with a subtle rightward drift
    wind = (2.8 + 2.4 * math.sin(wind_time * 0.55)) * mult
    margin = 5.0
    inner_span = max(8.0, w - margin * 2)

    for f in flakes:
        f.age += step_dt
        f.y += f.vy * mult * step_dt
        f.base_x += wind * (0.35 + 0.30 * f.tier) * step_dt
        # Wrap gently horizontally if breeze carries a flake past edge
        if f.base_x > w - margin:
            f.base_x = margin + ((f.base_x - margin) % inner_span)
        elif f.base_x < margin:
            f.base_x = w - margin - ((margin - f.base_x) % inner_span)

        if f.y >= h - 3.5:
            f.y = rand.uniform(4.0, 8.5)
            f.base_x = _pick_snow_spawn_x(w, rand)
            f.sway_phase = rand.uniform(0.0, math.tau)

        f.x = max(margin, min(w - margin, f.base_x + math.sin(f.age * f.sway_freq + f.sway_phase) * f.sway_amp))
        f.opacity = _compute_flake_opacity(f.y, h)


class SnowfallEventCard(ctk.CTkFrame):
    """Christmas 'All eggs reset' sidebar card with multi-depth parallax falling snow.

    Uses a single layered tk.Canvas so snowflakes drift seamlessly behind the text,
    icons, and candy-cane bar with zero opaque widget seams, emerging from underneath
    the top snow caps and clipping cleanly inside the rounded card corners.
    """

    _ALPHA_LEVELS: tuple[float, ...] = (0.18, 0.38, 0.58, 0.78, 1.0)
    _FRAME_MS: int = 45  # ~22 FPS gentle snowfall with low main-thread load

    def __init__(
        self,
        master: Any,
        *,
        font_family: str = "Segoe UI",
        period_text: str = "every 5m",
        card_bg: str = CARD_DARK,
        track_bg: str = CARD_2_DARK,
        outer_bg: str = SIDE_DARK,
        border_color: str = "#2B4239",
        text_color: str = "#F1F5F2",
        text_dim: str = "#9FB5AA",
        urgent_color: str = XMAS_GOLD,
        ice_fg: str = XMAS_ICE_FG,
        clock_pil_factory: Any = None,
        card_height: int = 104,
    ) -> None:
        super().__init__(
            master,
            fg_color=outer_bg,
            border_width=0,
            corner_radius=0,
            height=card_height,
        )
        self.pack_propagate(False)

        self._font_family = font_family
        self._card_bg = card_bg
        self._track_bg = track_bg
        self._outer_bg = outer_bg
        self._border_color = border_color
        self._text_color = text_color
        self._text_dim = text_dim
        self._urgent_color = urgent_color
        self._ice_fg = ice_fg
        self._clock_pil_factory = clock_pil_factory
        self._logical_h = card_height

        self._remaining_text = "in --"
        self._period_text = period_text
        self._fraction = 0.0
        self._bar_pct = -1
        self._urgent = False

        self._px_w = 188
        self._px_h = card_height
        self._scale = 1.0
        self._rng = random.Random(20261224)
        self._flakes: list[SnowflakeState] = []
        self._flake_items: list[int] = []
        self._flake_bucket: list[int] = []
        self._sprite_photos: dict[tuple[int, str, str, int], ImageTk.PhotoImage] = {}

        self._bg_photo: ImageTk.PhotoImage | None = None
        self._overlay_photo: ImageTk.PhotoImage | None = None
        self._clock_photo: ImageTk.PhotoImage | None = None
        self._snowflake_photo: ImageTk.PhotoImage | None = None
        self._bar_photo: ImageTk.PhotoImage | None = None

        self._bg_item: int | None = None
        self._overlay_item: int | None = None
        self._clock_item: int | None = None
        self._title_item: int | None = None
        self._period_shadow_item: int | None = None
        self._period_item: int | None = None
        self._time_shadow_item: int | None = None
        self._time_item: int | None = None
        self._flake_icon_item: int | None = None
        self._bar_item: int | None = None

        self._anim_after: str | None = None
        self._last_tick = time.monotonic()
        self._wind_time = 0.0
        self._flurry_until = 0.0
        self._built_size: tuple[int, int] = (0, 0)

        self._canvas = tk.Canvas(
            self,
            bg=outer_bg,
            highlightthickness=0,
            bd=0,
            relief="flat",
        )
        self._canvas.pack(fill="both", expand=True)
        self._canvas.bind("<Configure>", self._on_configure)
        self.bind("<Destroy>", self._on_destroy, add="+")
        self.after_idle(self._ensure_built_and_start)

    def _get_scale(self) -> float:
        try:
            s = float(ctk.ScalingTracker.get_widget_scaling(self) or 1.0)
            return s if s > 0.2 else 1.0
        except Exception:
            return 1.0

    def _ensure_built_and_start(self) -> None:
        if not self.winfo_exists():
            return
        w = self._canvas.winfo_width()
        h = self._canvas.winfo_height()
        if w >= 60 and h >= 48 and (w, h) != self._built_size:
            self._rebuild_scene(w, h)
        if self._anim_after is None:
            self._last_tick = time.monotonic()
            self._schedule_next_frame()

    def _on_configure(self, event=None) -> None:
        w = int(getattr(event, "width", 0) or self._canvas.winfo_width())
        h = int(getattr(event, "height", 0) or self._canvas.winfo_height())
        if w < 60 or h < 48:
            return
        if abs(w - self._built_size[0]) < 2 and abs(h - self._built_size[1]) < 2:
            return
        self._rebuild_scene(w, h)

    def _get_sprite_photo(self, diameter: int, kind: str, tint: str, max_alpha: int, bucket: int) -> ImageTk.PhotoImage:
        key = (diameter, kind, tint, bucket)
        cached = self._sprite_photos.get(key)
        if cached is not None:
            return cached
        eff_alpha = max(12, int(round(max_alpha * self._ALPHA_LEVELS[bucket])))
        pil = render_snow_particle_pil(diameter, kind=kind, alpha=eff_alpha, tint=tint)
        photo = ImageTk.PhotoImage(pil)
        self._sprite_photos[key] = photo
        return photo

    def _rebuild_scene(self, px_w: int, px_h: int) -> None:
        self._built_size = (px_w, px_h)
        self._px_w = px_w
        self._px_h = px_h
        self._scale = self._get_scale()
        s = self._scale
        rad = max(8, int(round(12 * s)))

        self._canvas.delete("all")
        self._sprite_photos.clear()

        # Layer 0: Winter card background
        bg_pil = render_snow_card_bg_pil(
            px_w,
            px_h,
            bg_color=self._card_bg,
            outer_bg=self._outer_bg,
            border_color=self._border_color,
            radius=rad,
        )
        self._bg_photo = ImageTk.PhotoImage(bg_pil)
        self._bg_item = self._canvas.create_image(0, 0, anchor="nw", image=self._bg_photo, tags=("bg",))

        # Layer 1: Multi-depth parallax falling snowflakes
        if not self._flakes:
            self._flakes = create_snowflakes(px_w, px_h, count=22, seed=2026)
        else:
            for f in self._flakes:
                f.base_x = max(5.0, min(px_w - 5.0, f.base_x))
                f.x = max(5.0, min(px_w - 5.0, f.x))
                f.y = max(4.0, min(px_h - 5.0, f.y))

        self._flake_items = []
        self._flake_bucket = []
        for idx, f in enumerate(self._flakes):
            scaled_d = max(3, int(round(f.diameter * s)))
            tint = "gold" if (self._urgent and f.tier == 2 and idx % 2 == 0) else f.tint
            bkt = self._opacity_to_bucket(f.opacity)
            photo = self._get_sprite_photo(scaled_d, f.kind, tint, f.max_alpha, max(0, bkt))
            item = self._canvas.create_image(
                f.x,
                f.y,
                anchor="center",
                image=photo,
                state="hidden" if bkt < 0 else "normal",
                tags=("snow",),
            )
            self._flake_items.append(item)
            self._flake_bucket.append(bkt)

        # Layer 2: Crisp card typography, icons, and candy-cane bar (above snow!)
        pad_x = int(round(12 * s))
        head_y = int(round(26 * s))
        time_y = int(round(56 * s))
        bar_y = px_h - int(round(17 * s))

        # Clock icon + "All eggs reset"
        icon_sz = max(12, int(round(14 * s)))
        if callable(self._clock_pil_factory):
            try:
                clock_pil = self._clock_pil_factory(icon_sz)
            except Exception:
                clock_pil = None
        else:
            clock_pil = None

        text_x = pad_x
        if clock_pil is not None:
            self._clock_photo = ImageTk.PhotoImage(clock_pil)
            self._clock_item = self._canvas.create_image(
                pad_x,
                head_y,
                anchor="w",
                image=self._clock_photo,
                tags=("content",),
            )
            text_x = pad_x + icon_sz + int(round(5 * s))

        head_font = (self._font_family, -max(10, int(round(12 * s))), "bold")
        period_font = (self._font_family, -max(9, int(round(11 * s))))
        time_font = (self._font_family, -max(16, int(round(22 * s))), "bold")
        sh_off = max(1, int(round(1 * s)))

        self._canvas.create_text(
            text_x + sh_off,
            head_y + sh_off,
            anchor="w",
            text="All eggs reset",
            font=head_font,
            fill="#0A1410",
            tags=("content",),
        )
        self._title_item = self._canvas.create_text(
            text_x,
            head_y,
            anchor="w",
            text="All eggs reset",
            font=head_font,
            fill=self._text_dim,
            tags=("content",),
        )
        self._period_shadow_item = self._canvas.create_text(
            px_w - pad_x + sh_off,
            head_y + sh_off,
            anchor="e",
            text=self._period_text,
            font=period_font,
            fill="#0A1410",
            tags=("content",),
        )
        self._period_item = self._canvas.create_text(
            px_w - pad_x,
            head_y,
            anchor="e",
            text=self._period_text,
            font=period_font,
            fill=self._text_dim,
            tags=("content",),
        )

        # Subtle dark drop shadow behind countdown digits so bright snow never reduces contrast
        time_col = self._urgent_color if self._urgent else self._text_color
        self._time_shadow_item = self._canvas.create_text(
            pad_x + sh_off,
            time_y + sh_off,
            anchor="w",
            text=self._remaining_text,
            font=time_font,
            fill="#0A1410",
            tags=("content",),
        )
        self._time_item = self._canvas.create_text(
            pad_x,
            time_y,
            anchor="w",
            text=self._remaining_text,
            font=time_font,
            fill=time_col,
            tags=("content",),
        )

        # Right-side snowflake emblem
        flake_sz = max(14, int(round(18 * s)))
        flake_pil = render_snowflake_icon_pil(flake_sz, self._ice_fg)
        self._snowflake_photo = ImageTk.PhotoImage(flake_pil)
        self._flake_icon_item = self._canvas.create_image(
            px_w - pad_x,
            time_y,
            anchor="e",
            image=self._snowflake_photo,
            tags=("content",),
        )

        # Glossy 3D peppermint candy-cane bar (transparent corners over snow!)
        bar_w = max(60, px_w - pad_x * 2)
        bar_h = max(8, int(round(10 * s)))
        self._bar_pct = -1
        self._bar_item = self._canvas.create_image(
            pad_x,
            bar_y,
            anchor="w",
            tags=("content",),
        )
        self._redraw_bar(bar_w, bar_h, self._fraction)

        # Layer 3: Top-most rounded corner clip mask, border, and billowy snow caps
        ov_pil = render_snow_card_overlay_pil(
            px_w,
            px_h,
            outer_bg=self._outer_bg,
            border_color=self._border_color,
            radius=rad,
        )
        self._overlay_photo = ImageTk.PhotoImage(ov_pil)
        self._overlay_item = self._canvas.create_image(0, 0, anchor="nw", image=self._overlay_photo, tags=("overlay",))

    def _redraw_bar(self, bar_w: int, bar_h: int, fraction: float) -> None:
        pct = int(round(max(0.0, min(1.0, float(fraction))) * 100))
        if pct == self._bar_pct and self._bar_photo is not None:
            return
        self._bar_pct = pct
        bar_pil = render_candy_cane_bar_pil(
            bar_w,
            bar_h,
            pct / 100.0,
            track_color=self._track_bg,
            bg_color=None,
        )
        self._bar_photo = ImageTk.PhotoImage(bar_pil)
        if self._bar_item is not None:
            self._canvas.itemconfigure(self._bar_item, image=self._bar_photo)

    @classmethod
    def _opacity_to_bucket(cls, opacity: float) -> int:
        if opacity <= 0.04:
            return -1
        idx = int(round(max(0.0, min(1.0, opacity)) * (len(cls._ALPHA_LEVELS) - 1)))
        return max(0, min(len(cls._ALPHA_LEVELS) - 1, idx))

    def update_timer(
        self,
        remaining_text: str,
        *,
        fraction: float,
        urgent: bool = False,
        period_text: str | None = None,
    ) -> None:
        """Update displayed countdown text, urgency color, and candy-cane bar progress."""
        self._remaining_text = remaining_text
        self._fraction = max(0.0, min(1.0, float(fraction)))
        urgent_changed = bool(urgent) != self._urgent
        self._urgent = bool(urgent)
        if period_text is not None:
            self._period_text = period_text
        if not self.winfo_exists() or self._time_item is None:
            return

        time_col = self._urgent_color if self._urgent else self._text_color
        self._canvas.itemconfigure(self._time_shadow_item, text=self._remaining_text)
        self._canvas.itemconfigure(self._time_item, text=self._remaining_text, fill=time_col)
        if period_text is not None and self._period_item is not None:
            if self._period_shadow_item is not None:
                self._canvas.itemconfigure(self._period_shadow_item, text=self._period_text)
            self._canvas.itemconfigure(self._period_item, text=self._period_text)

        pad_x = int(round(12 * self._scale))
        bar_w = max(60, self._px_w - pad_x * 2)
        bar_h = max(8, int(round(10 * self._scale)))
        self._redraw_bar(bar_w, bar_h, self._fraction)

        if urgent_changed and self._flake_items:
            # Force hero flakes to refresh tint smoothly when entering/leaving urgent mode
            self._flake_bucket = [-2] * len(self._flake_items)

    def trigger_flurry(self, duration: float = 2.6) -> None:
        """Briefly boost snowfall speed for a cozy flurry burst when a new cycle begins."""
        self._flurry_until = max(self._flurry_until, time.monotonic() + max(0.5, float(duration)))

    def stop(self) -> None:
        if self._anim_after is not None:
            try:
                self.after_cancel(self._anim_after)
            except Exception:
                pass
            self._anim_after = None

    def _on_destroy(self, _event=None) -> None:
        self.stop()

    def _schedule_next_frame(self) -> None:
        if not self.winfo_exists():
            return
        self._anim_after = self.after(self._FRAME_MS, self._animate_tick)

    def _animate_tick(self) -> None:
        self._anim_after = None
        if not self.winfo_exists():
            return

        now = time.monotonic()
        dt = max(0.005, min(0.12, now - self._last_tick))
        self._last_tick = now

        # Pause animation cleanly when the app window is minimized (0% idle CPU)
        try:
            top = self.winfo_toplevel()
            if top.state() == "iconic" or not self.winfo_viewable():
                self._anim_after = self.after(250, self._animate_tick)
                return
        except Exception:
            pass

        # Yield cleanly while the user is switching tabs or scrolling
        try:
            from rbx_manager.ui.themes import base as _theme_base
            if _theme_base.is_ui_busy():
                self._anim_after = self.after(60, self._animate_tick)
                return
        except Exception:
            pass

        if self._flake_items and self._px_w >= 60 and self._px_h >= 48:
            self._wind_time += dt
            mult = 1.25 if self._urgent else 1.0
            if now < self._flurry_until:
                rem = self._flurry_until - now
                mult += min(1.0, rem / 2.6) * 0.95

            step_snowflakes(
                self._flakes,
                dt,
                self._px_w,
                self._px_h,
                wind_time=self._wind_time,
                speed_mult=mult * self._scale,
                rng=self._rng,
            )

            s = self._scale
            canvas = self._canvas
            for idx, (f, item) in enumerate(zip(self._flakes, self._flake_items)):
                canvas.coords(item, f.x, f.y)
                bkt = self._opacity_to_bucket(f.opacity)
                if bkt != self._flake_bucket[idx]:
                    self._flake_bucket[idx] = bkt
                    if bkt < 0:
                        canvas.itemconfigure(item, state="hidden")
                    else:
                        scaled_d = max(3, int(round(f.diameter * s)))
                        tint = "gold" if (self._urgent and f.tier == 2 and idx % 2 == 0) else f.tint
                        photo = self._get_sprite_photo(scaled_d, f.kind, tint, f.max_alpha, bkt)
                        canvas.itemconfigure(item, state="normal", image=photo)

        self._schedule_next_frame()

def render_splash_bg_pil(
    width: int,
    height: int = 280,
    *,
    bg_color: str = BG_DARK,
    card_color: str = CARD_DARK,
    border_color: str = "#2B4239",
) -> Image.Image:
    """Render a deep pine-green wintry background for the Christmas splash screen."""
    w = max(120, int(width))
    h = max(100, int(height))
    key = ("splash_bg_xmas", w, h, bg_color, card_color, border_color)
    cached = _PIL_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 2
    sw, sh = w * scale, h * scale
    br, bg_g, bb, _ = _hex_rgba(bg_color, 255)
    cr, cg, cb, _ = _hex_rgba(card_color, 255)

    canvas = Image.new("RGBA", (sw, sh), (br, bg_g, bb, 255))
    draw = ImageDraw.Draw(canvas)

    # Vertical deep-pine gradient from rich evergreen top to dark charcoal-pine bottom
    for ry in range(sh):
        t = ry / max(1.0, float(sh - 1))
        # Subtle lift near upper third, deepening cleanly toward bottom
        lift = max(0.0, 1.0 - abs(t - 0.24) * 2.2) * 0.55
        r = max(0, min(255, int(round(br + (cr - br) * (1.0 - t * 0.65) + lift * 6))))
        g = max(0, min(255, int(round(bg_g + (cg - bg_g) * (1.0 - t * 0.65) + lift * 12))))
        b = max(0, min(255, int(round(bb + (cb - bb) * (1.0 - t * 0.65) + lift * 10))))
        draw.line([(0, ry), (sw - 1, ry)], fill=(r, g, b, 255))

    # Soft wintry frost mist near top corners & warm subtle festive glow behind logo area
    mist = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    mdraw = ImageDraw.Draw(mist)
    mdraw.ellipse((-sw * 0.08, -sh * 0.14, sw * 0.44, sh * 0.28), fill=(176, 224, 240, 28))
    mdraw.ellipse((sw * 0.56, -sh * 0.14, sw * 1.08, sh * 0.28), fill=(176, 224, 240, 26))
    # Subtle pine-emerald + warm gold halo behind top-center logo
    mdraw.ellipse((sw * 0.26, sh * 0.04, sw * 0.74, sh * 0.48), fill=(46, 125, 82, 30))
    mdraw.ellipse((sw * 0.36, sh * 0.10, sw * 0.64, sh * 0.40), fill=(201, 150, 59, 18))
    # Delicate settled frost sheen along bottom edge
    mdraw.ellipse((sw * 0.05, sh * 0.88, sw * 0.95, sh * 1.08), fill=(206, 236, 248, 24))
    mist = mist.filter(ImageFilter.GaussianBlur(radius=max(8.0, sh * 0.055)))
    canvas.alpha_composite(mist)

    # Crisp 1px pine border around the borderless window edge
    if border_color:
        ImageDraw.Draw(canvas).rectangle(
            (0, 0, sw - 1, sh - 1),
            outline=_hex_rgba(border_color, 255),
            width=max(2, scale),
        )

    out = canvas.resize((w, h), Image.Resampling.LANCZOS)
    _PIL_CACHE[key] = out
    return out


def render_splash_overlay_pil(
    width: int,
    height: int = 280,
    *,
    border_color: str = "#2B4239",
) -> Image.Image:
    """Render billowy top snowdrifts and crisp frame border over the Christmas splash canvas."""
    w = max(120, int(width))
    h = max(100, int(height))
    key = ("splash_overlay_xmas", w, h, border_color)
    cached = _PIL_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 2
    sw, sh = w * scale, h * scale
    canvas = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(canvas)

    # Delicate snow-dusted drifts hugging the top-left and top-right edges
    cap_h = max(18 * scale, int(sh * 0.085))
    cap_l_w = min(int(sw * 0.34), int(150 * scale))
    cap_r_w = min(int(sw * 0.32), int(140 * scale))

    snow_main = _hex_rgba(SNOW, 248)
    snow_shade = (182, 208, 222, 220)
    snow_hi = (255, 255, 255, 255)
    drop_shadow = (8, 20, 16, 88)

    def _draw_mounds(mounds: list[tuple[float, float, float, float]]) -> None:
        sh_drop = max(2, int(2.6 * scale))
        sh_off = max(1, int(1.4 * scale))
        for cx, cy, rx, ry in mounds:
            sdraw.ellipse((cx - rx, cy - ry + sh_drop, cx + rx, cy + ry + sh_drop), fill=drop_shadow)
        for cx, cy, rx, ry in mounds:
            sdraw.ellipse((cx - rx, cy - ry + sh_off, cx + rx, cy + ry + sh_off), fill=snow_shade)
        for cx, cy, rx, ry in mounds:
            sdraw.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=snow_main)
        for cx, cy, rx, ry in mounds:
            sdraw.ellipse((cx - rx * 0.72, cy - ry * 0.78, cx + rx * 0.72, cy + ry * 0.12), fill=snow_hi)

    # Left snowbank
    _draw_mounds([
        (cap_l_w * 0.06, cap_h * 0.48, cap_l_w * 0.10, cap_h * 0.32),
        (cap_l_w * 0.24, cap_h * 0.32, cap_l_w * 0.22, cap_h * 0.34),
        (cap_l_w * 0.50, cap_h * 0.22, cap_l_w * 0.22, cap_h * 0.25),
        (cap_l_w * 0.76, cap_h * 0.12, cap_l_w * 0.18, cap_h * 0.15),
    ])

    # Right snowbank
    rx0 = sw - cap_r_w
    _draw_mounds([
        (rx0 + cap_r_w * 0.24, cap_h * 0.12, cap_r_w * 0.18, cap_h * 0.15),
        (rx0 + cap_r_w * 0.50, cap_h * 0.22, cap_r_w * 0.22, cap_h * 0.25),
        (rx0 + cap_r_w * 0.76, cap_h * 0.32, cap_r_w * 0.22, cap_h * 0.34),
        (rx0 + cap_r_w * 0.94, cap_h * 0.48, cap_r_w * 0.10, cap_h * 0.32),
    ])

    # Subtle frosty top accent shimmer
    sdraw.line([(scale, scale), (sw - 1 - scale, scale)], fill=(232, 246, 254, 90), width=scale)

    # Crisp continuous outer border on top of snow edge
    if border_color:
        sdraw.rectangle(
            (0, 0, sw - 1, sh - 1),
            outline=_hex_rgba(border_color, 255),
            width=max(2, scale),
        )

    out = canvas.resize((w, h), Image.Resampling.LANCZOS)
    _PIL_CACHE[key] = out
    return out


# ------------------------------------------------------------------
# Seasonal vector icons registered into themes.base
# ------------------------------------------------------------------

def _draw_snowflake_vec(draw: ImageDraw.ImageDraw, s: int, w: int, color: str) -> None:
    from rbx_manager.ui.themes.base import _draw_round_polyline
    sw = max(2, int(w * 0.72))
    cx, cy = s * 0.50, s * 0.50
    r_arm = s * 0.38
    r_branch = s * 0.12
    for deg in (0, 60, 120, 180, 240, 300):
        rad = math.radians(deg)
        ex = cx + r_arm * math.cos(rad)
        ey = cy + r_arm * math.sin(rad)
        _draw_round_polyline(draw, [(cx, cy), (ex, ey)], color, sw)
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


def _draw_sparkle_vec(draw: ImageDraw.ImageDraw, s: int, w: int, color: str) -> None:
    del w
    cx, cy = s * 0.48, s * 0.50
    ro, ri = s * 0.36, s * 0.11
    pts = [
        (cx, cy - ro), (cx + ri, cy - ri), (cx + ro, cy), (cx + ri, cy + ri),
        (cx, cy + ro), (cx - ri, cy + ri), (cx - ro, cy), (cx - ri, cy - ri),
    ]
    draw.polygon(pts, fill=color)
    sx, sy = s * 0.80, s * 0.22
    sr, sri = s * 0.12, s * 0.04
    spts = [
        (sx, sy - sr), (sx + sri, sy - sri), (sx + sr, sy), (sx + sri, sy + sri),
        (sx, sy + sr), (sx - sri, sy + sri), (sx - sr, sy), (sx - sri, sy - sri),
    ]
    draw.polygon(spts, fill=color)


def _draw_sleigh_vec(draw: ImageDraw.ImageDraw, s: int, w: int, color: str) -> None:
    from rbx_manager.ui.themes.base import _draw_round_polyline
    sw = max(2, int(w * 0.85))
    def p(nx: float, ny: float) -> tuple[float, float]:
        return (nx * s, ny * s)
    runner = [p(0.14, 0.78), p(0.76, 0.78), p(0.86, 0.72), p(0.90, 0.62)]
    _draw_round_polyline(draw, runner, color, sw)
    _draw_round_polyline(draw, [p(0.30, 0.62), p(0.28, 0.78)], color, sw)
    _draw_round_polyline(draw, [p(0.66, 0.62), p(0.68, 0.78)], color, sw)
    body = [p(0.18, 0.34), p(0.32, 0.34), p(0.42, 0.50), p(0.76, 0.48), p(0.72, 0.64), p(0.24, 0.64)]
    draw.polygon(body, fill=color)
    draw.ellipse((s * 0.22, s * 0.20, s * 0.44, s * 0.42), fill=color)


def _draw_gift_vec(draw: ImageDraw.ImageDraw, s: int, w: int, color: str) -> None:
    from rbx_manager.ui.themes.base import _arc_points, _draw_round_polyline
    sw = max(2, int(w * 0.82))
    def p(nx: float, ny: float) -> tuple[float, float]:
        return (nx * s, ny * s)
    _draw_round_polyline(draw, [p(0.18, 0.40), p(0.82, 0.40), p(0.82, 0.84), p(0.18, 0.84), p(0.18, 0.40)], color, sw)
    _draw_round_polyline(draw, [p(0.14, 0.30), p(0.86, 0.30), p(0.86, 0.42), p(0.14, 0.42), p(0.14, 0.30)], color, sw)
    _draw_round_polyline(draw, [p(0.50, 0.30), p(0.50, 0.84)], color, sw)
    left_loop = _arc_points(s * 0.39, s * 0.22, s * 0.09, 0, 360, steps=24)
    right_loop = _arc_points(s * 0.61, s * 0.22, s * 0.09, 0, 360, steps=24)
    _draw_round_polyline(draw, left_loop, color, max(2, int(sw * 0.82)))
    _draw_round_polyline(draw, right_loop, color, max(2, int(sw * 0.82)))


def register_vector_icons() -> None:
    from rbx_manager.ui.themes import base as _base
    _base.register_vector_icon("snowflake", _draw_snowflake_vec)
    _base.register_vector_icon("sparkle", _draw_sparkle_vec)
    _base.register_vector_icon("sleigh", _draw_sleigh_vec)
    _base.register_vector_icon("gift", _draw_gift_vec)
