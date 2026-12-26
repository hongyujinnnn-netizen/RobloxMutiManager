"""Theme-aware borderless startup splash screen with smooth progress and lightweight animations."""

from __future__ import annotations

import ctypes
import math
import random
import sys
import threading
import time
import tkinter as tk
from tkinter import font as tkfont
from typing import Any, Callable

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageFilter, ImageTk

from rbx_manager.app.version import APP_VERSION
from rbx_manager.ui.themes import base as theme

SPLASH_WIDTH = 440
SPLASH_HEIGHT = 280
DEFAULT_MIN_DISPLAY_MS = 700
DEFAULT_STAGES: tuple[str, ...] = ("Config", "Mutex", "Profiles", "Game Data")

# ~29 FPS animation ceiling to keep startup CPU usage minimal
_FRAME_MS = 34
_GLOW_STEPS = 8
_SNOW_ALPHA_LEVELS: tuple[float, ...] = (0.20, 0.40, 0.62, 0.82, 1.0)


def _hex_rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = (hex_color or "#000000").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        r = int(h[0:2], 16)
        g = int(h[2:4], 16)
        b = int(h[4:6], 16)
    except ValueError:
        r, g, b = 15, 17, 21
    return (r, g, b, max(0, min(255, int(alpha))))


def _try_apply_win11_rounded_corners(win: tk.Misc) -> None:
    """Ask Windows 11 DWM for native anti-aliased rounded corners (safe no-op on Win10)."""
    if sys.platform != "win32":
        return
    try:
        win.update_idletasks()
        hwnd = int(win.wm_frame(), 16)
        if not hwnd:
            hwnd = int(win.winfo_id())
        dwm_corner_pref = 33  # DWMWA_WINDOW_CORNER_PREFERENCE
        dwm_round = ctypes.c_int(2)  # DWMWCP_ROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, dwm_corner_pref, ctypes.byref(dwm_round), ctypes.sizeof(dwm_round)
        )
    except Exception:
        pass


def render_default_splash_bg_pil(
    width: int,
    height: int,
    *,
    dark: bool = True,
    bg_color: str = "#0F1115",
    card_color: str = "#1A1D23",
    border_color: str = "#2A2F38",
    accent_color: str = "#10B981",
) -> Image.Image:
    """Render a sleek 2x-supersampled slate/light splash card background with subtle radial glow."""
    w = max(120, int(width))
    h = max(100, int(height))
    scale = 2
    sw, sh = w * scale, h * scale

    br, bg_g, bb, _ = _hex_rgba(bg_color, 255)
    cr, cg, cb, _ = _hex_rgba(card_color, 255)
    ar, ag, ab, _ = _hex_rgba(accent_color, 255)

    canvas = Image.new("RGBA", (sw, sh), (br, bg_g, bb, 255))
    draw = ImageDraw.Draw(canvas)

    # Subtle vertical surface gradient
    for ry in range(sh):
        t = ry / max(1.0, float(sh - 1))
        if dark:
            mix = 0.55 * (1.0 - t)
            r = max(0, min(255, int(round(br + (cr - br) * mix))))
            g = max(0, min(255, int(round(bg_g + (cg - bg_g) * mix))))
            b = max(0, min(255, int(round(bb + (cb - bb) * mix))))
        else:
            mix = 0.72 * (1.0 - t * 0.45)
            r = max(0, min(255, int(round(br + (cr - br) * mix))))
            g = max(0, min(255, int(round(bg_g + (cg - bg_g) * mix))))
            b = max(0, min(255, int(round(bb + (cb - bb) * mix))))
        draw.line([(0, ry), (sw - 1, ry)], fill=(r, g, b, 255))

    # Soft ambient accent bloom behind top-center logo
    glow = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    glow_alpha = 26 if dark else 18
    gdraw.ellipse((sw * 0.25, -sh * 0.06, sw * 0.75, sh * 0.50), fill=(ar, ag, ab, glow_alpha))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=max(10.0, sh * 0.065)))
    canvas.alpha_composite(glow)

    # Subtle 1px top highlight line + crisp muted 1px outer frame border
    hi_col = (255, 255, 255, 18) if dark else (255, 255, 255, 180)
    draw.line([(scale, scale), (sw - 1 - scale, scale)], fill=hi_col, width=scale)
    draw.rectangle((0, 0, sw - 1, sh - 1), outline=_hex_rgba(border_color, 255), width=max(2, scale))

    return canvas.resize((w, h), Image.Resampling.LANCZOS)


def render_default_progress_bar_pil(
    width: int,
    height: int,
    fraction: float,
    *,
    track_color: str = "#22262E",
    border_color: str = "#2A2F38",
    start_color: str = "#10B981",
    end_color: str = "#22C55E",
) -> Image.Image:
    """Render a 4x-supersampled sleek rounded horizontal progress bar with green/teal gradient."""
    w = max(24, int(width))
    h = max(4, int(height))
    frac = max(0.0, min(1.0, float(fraction)))
    scale = 4
    sw, sh = w * scale, h * scale
    rad = sh // 2

    canvas = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    # Rounded track
    draw.rounded_rectangle(
        (0, 0, sw - 1, sh - 1),
        radius=rad,
        fill=_hex_rgba(track_color, 255),
        outline=_hex_rgba(border_color, 180),
        width=max(2, scale // 2),
    )

    inner_pad = max(2, scale // 2)
    inner_w = max(2, sw - inner_pad * 2)
    inner_h = max(2, sh - inner_pad * 2)
    fill_w = int(round(inner_w * frac))

    if fill_w >= 4:
        sr, sg, sb, _ = _hex_rgba(start_color, 255)
        er, eg, eb, _ = _hex_rgba(end_color, 255)

        grad = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        gdraw = ImageDraw.Draw(grad)
        for rx in range(inner_pad, inner_pad + fill_w):
            t = (rx - inner_pad) / max(1.0, float(inner_w - 1))
            r = int(round(sr + (er - sr) * t))
            g = int(round(sg + (eg - sg) * t))
            b = int(round(sb + (eb - sb) * t))
            gdraw.line([(rx, inner_pad), (rx, inner_pad + inner_h - 1)], fill=(r, g, b, 255))

        # Subtle glossy top highlight along bar fill
        hi_h = max(1, int(inner_h * 0.34))
        gdraw.rectangle(
            (inner_pad, inner_pad, inner_pad + fill_w - 1, inner_pad + hi_h),
            fill=(255, 255, 255, 55),
        )

        # Soft bright tip highlight
        tip_x = inner_pad + fill_w
        tip_r = max(3, int(inner_h * 0.45))
        tip = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        ImageDraw.Draw(tip).ellipse(
            (tip_x - tip_r, inner_pad, tip_x + tip_r * 0.4, inner_pad + inner_h),
            fill=(210, 255, 232, 130),
        )
        tip = tip.filter(ImageFilter.GaussianBlur(radius=max(1.5, scale * 0.55)))
        grad.alpha_composite(tip)

        mask = Image.new("L", (sw, sh), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (inner_pad, inner_pad, inner_pad + fill_w - 1, inner_pad + inner_h - 1),
            radius=min(inner_h // 2, max(2, fill_w // 2)),
            fill=255,
        )
        canvas.paste(grad, (0, 0), mask)

    return canvas.resize((w, h), Image.Resampling.LANCZOS)


def _render_logo_glow_pil(size: int, color_hex: str, intensity: float, *, dark: bool = True) -> Image.Image:
    """Render one frame of the soft pulsing halo behind the splash logo (zero square clip edges)."""
    s = max(48, int(size))
    r, g, b, _ = _hex_rgba(color_hex, 255)
    canvas = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    t = max(0.0, min(1.0, float(intensity)))
    # Keep outer_r + 3 * blur_radius strictly < 0.5 * s so alpha reaches 0 before edges
    outer_r = s * (0.21 + 0.04 * t)
    inner_r = s * (0.14 + 0.03 * t)
    cx = cy = s / 2.0
    a_outer = int(round((24 + 34 * t) if dark else (14 + 18 * t)))
    a_inner = int(round((38 + 42 * t) if dark else (20 + 24 * t)))
    draw.ellipse((cx - outer_r, cy - outer_r, cx + outer_r, cy + outer_r), fill=(r, g, b, a_outer))
    draw.ellipse((cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r), fill=(r, g, b, a_inner))
    return canvas.filter(ImageFilter.GaussianBlur(radius=max(3.0, s * 0.07)))


def _render_version_pill_pil(
    width: int,
    height: int,
    *,
    fill_color: str,
    border_color: str,
) -> Image.Image:
    """Render a crisp 2x-supersampled pill capsule background for the version badge."""
    w = max(24, int(width))
    h = max(14, int(height))
    scale = 2
    sw, sh = w * scale, h * scale
    canvas = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    ImageDraw.Draw(canvas).rounded_rectangle(
        (scale // 2, scale // 2, sw - 1 - scale // 2, sh - 1 - scale // 2),
        radius=sh // 2,
        fill=_hex_rgba(fill_color, 255),
        outline=_hex_rgba(border_color, 255),
        width=max(2, scale),
    )
    return canvas.resize((w, h), Image.Resampling.LANCZOS)


def _load_splash_logo_pil(size: int) -> Image.Image:
    """Load the project app logo (preferring high-res logo.png) scaled cleanly to `size`."""
    sz = max(24, int(size))
    for fname in ("logo.png", "header_logo.png"):
        p = theme.ASSETS_DIR / fname
        if p.is_file():
            try:
                src = Image.open(p).convert("RGBA")
                return src.resize((sz, sz), Image.Resampling.LANCZOS)
            except Exception:
                pass
    # Geometric fallback matching theme.make_game_icon
    s = sz * 2
    canvas = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.22), fill="#10B981")
    cx, cy = s // 2, s // 2
    ro, ri = int(s * 0.30), int(s * 0.13)
    draw.polygon([(cx, cy - ro), (cx + ro, cy), (cx, cy + ro), (cx - ro, cy)], fill="#FFFFFF")
    draw.polygon([(cx, cy - ri), (cx + ri, cy), (cx, cy + ri), (cx - ri, cy)], fill="#10B981")
    return canvas.resize((sz, sz), Image.Resampling.LANCZOS)


class SplashScreen(tk.Toplevel):
    """Borderless, centered, theme-aware startup splash screen.

    Thread-safe interface:
      - `update_progress(progress: float, status: str)`
      - `finish(on_complete: Callable[[], None] | None = None)`
      - `close_immediately()`
      - `set_topmost(enabled: bool)`
    """

    def __init__(
        self,
        master: tk.Misc,
        *,
        app_title: str = "Multi Manager",
        subtitle: str = "Roblox Multi-Account Manager",
        version: str = APP_VERSION,
        min_display_ms: int = DEFAULT_MIN_DISPLAY_MS,
        stages: tuple[str, ...] = DEFAULT_STAGES,
    ) -> None:
        super().__init__(master)
        self.master = master
        self._app_title = app_title
        self._subtitle = subtitle
        self._version_text = f"v{str(version).lstrip('vV')}" if version else ""
        self._min_display_sec = max(0.0, float(min_display_ms) / 1000.0)
        self._stages = tuple(stages) if stages else DEFAULT_STAGES

        self._lock = threading.Lock()
        self._closed = False
        self._finishing = False
        self._finish_begun = False
        self._fading = False
        self._finish_started_at: float = 0.0
        self._on_complete: Callable[[], None] | None = None
        self._pending_update: tuple[float, str] | None = None
        self._update_scheduled = False

        self._target_progress = 0.04
        self._display_progress = 0.0
        self._status_text = "Initializing configuration..."
        self._last_bar_pct = -1
        self._last_glow_idx = -1
        self._last_stage_key: tuple[int, bool] | None = None

        self._self_after_ids: set[str] = set()
        self._master_after_ids: set[str] = set()
        self._anim_after_id: str | None = None
        self._fade_after_id: str | None = None
        self._shown_at = time.monotonic()
        self._last_tick = self._shown_at
        self._pulse_phase = 0.0
        self._wind_time = 0.0
        self._rng = random.Random(20261225)

        self._seasonal = theme.is_seasonal()
        self._dark = theme.CURRENT_MODE == "dark" or self._seasonal
        self._font_family = theme.pick_font_family(master)

        # DPI scale & exact primary-monitor centering
        self._scale = self._detect_scale(master)
        self._px_w = max(280, int(round(SPLASH_WIDTH * self._scale)))
        self._px_h = max(180, int(round(SPLASH_HEIGHT * self._scale)))

        self.withdraw()
        self.overrideredirect(True)
        self.configure(bg=theme.resolve(theme.BG))
        self.resizable(False, False)

        try:
            self.attributes("-topmost", True)
        except tk.TclError:
            pass

        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        x = max(0, (sw - self._px_w) // 2)
        y = max(0, (sh - self._px_h) // 2)
        self.geometry(f"{self._px_w}x{self._px_h}+{x}+{y}")

        # Retain Tk PhotoImage references to prevent garbage collection
        self._bg_photo: ImageTk.PhotoImage | None = None
        self._overlay_photo: ImageTk.PhotoImage | None = None
        self._logo_photo: ImageTk.PhotoImage | None = None
        self._pill_photo: ImageTk.PhotoImage | None = None
        self._glow_photos: list[ImageTk.PhotoImage] = []
        self._bar_photos: dict[int, ImageTk.PhotoImage] = {}
        self._snow_photos: dict[tuple[int, str, str, int], ImageTk.PhotoImage] = {}

        # Snow animation state (Christmas theme only)
        self._flakes: list[Any] = []
        self._flake_items: list[int] = []
        self._flake_buckets: list[int] = []

        # Canvas item handles
        self._glow_item: int | None = None
        self._status_item: int | None = None
        self._counter_item: int | None = None
        self._bar_item: int | None = None
        self._stage_icon_items: list[int] = []
        self._stage_text_items: list[int] = []

        self._canvas = tk.Canvas(
            self,
            width=self._px_w,
            height=self._px_h,
            bg=theme.resolve(theme.BG),
            highlightthickness=0,
            bd=0,
            relief="flat",
        )
        self._canvas.pack(fill="both", expand=True)

        self._build_scene()
        self.bind("<Destroy>", self._on_destroy, add="+")

        # Reveal cleanly with native Win11 rounded corners when supported
        _try_apply_win11_rounded_corners(self)
        self.deiconify()
        self.lift()
        self._shown_at = time.monotonic()
        self._last_tick = self._shown_at
        self._schedule_anim_tick()

    @staticmethod
    def _detect_scale(master: tk.Misc) -> float:
        try:
            s = float(ctk.ScalingTracker.get_window_scaling(master) or 1.0)
            if 0.75 <= s <= 3.0:
                return s
        except Exception:
            pass
        return 1.0

    # ------------------------------------------------------------------
    # Scene Construction
    # ------------------------------------------------------------------

    def _build_scene(self) -> None:
        s = self._scale
        w, h = self._px_w, self._px_h
        bg_hex = theme.resolve(theme.BG)
        card_hex = theme.resolve(theme.CARD)
        card2_hex = theme.resolve(theme.CARD_2)
        border_hex = theme.resolve(theme.BORDER)
        text_hex = theme.resolve(theme.TEXT)
        dim_hex = theme.resolve(theme.TEXT_DIM)

        # Layer 0: Background
        bg_pil = theme.decorate(
            self,
            "splash_bg",
            width=w,
            height=h,
            bg_color=bg_hex,
            card_color=card_hex,
            border_color=border_hex,
        )
        if bg_pil is None:
            bg_pil = render_default_splash_bg_pil(
                w,
                h,
                dark=self._dark,
                bg_color=bg_hex,
                card_color=card_hex,
                border_color=border_hex,
                accent_color=theme.TEAL,
            )
        self._bg_photo = ImageTk.PhotoImage(bg_pil)
        self._canvas.create_image(0, 0, anchor="nw", image=self._bg_photo, tags=("bg",))

        # Layer 1: Optional lightweight snowfall particles (seasonal theme)
        if self._seasonal:
            flakes = theme.decorate(self, "splash_snow_create", width=w, height=h, count=20, seed=20261225)
            if flakes:
                self._flakes = flakes
                for f in self._flakes:
                    scaled_d = max(3, int(round(f.diameter * s)))
                    bkt = self._opacity_to_bucket(f.opacity)
                    photo = self._get_snow_photo(scaled_d, f.kind, f.tint, f.max_alpha, max(0, bkt))
                    item = self._canvas.create_image(
                        f.x,
                        f.y,
                        anchor="center",
                        image=photo,
                        state="hidden" if bkt < 0 else "normal",
                        tags=("snow",),
                    )
                    self._flake_items.append(item)
                    self._flake_buckets.append(bkt)

        # Layer 2: Subtle pulsing logo glow + App logo
        cx = w / 2.0
        logo_cy = int(round(62 * s))
        glow_sz = max(96, int(round(136 * s)))
        glow_col = theme.token("gold", theme.GREEN) if self._seasonal else theme.TEAL
        self._glow_photos = [
            ImageTk.PhotoImage(
                _render_logo_glow_pil(glow_sz, glow_col, i / max(1, _GLOW_STEPS - 1), dark=self._dark)
            )
            for i in range(_GLOW_STEPS)
        ]
        self._glow_item = self._canvas.create_image(
            cx, logo_cy, anchor="center", image=self._glow_photos[0], tags=("brand",)
        )
        self._last_glow_idx = 0

        logo_sz = max(36, int(round(52 * s)))
        logo_pil = _load_splash_logo_pil(logo_sz)
        decorated_logo = theme.decorate(self, "splash_logo", base_img=logo_pil)
        if decorated_logo is not None:
            logo_pil = decorated_logo
        self._logo_photo = ImageTk.PhotoImage(logo_pil)
        self._canvas.create_image(cx, logo_cy, anchor="center", image=self._logo_photo, tags=("brand",))

        # Layer 3: App Title + Pill-shaped Version Badge (centered lockup) + Subtitle
        title_y = int(round(115 * s))
        sub_y = int(round(138 * s))
        title_px = max(14, int(round(18 * s)))
        pill_px = max(9, int(round(10 * s)))
        sub_px = max(10, int(round(11.5 * s)))

        title_font = tkfont.Font(root=self, family=self._font_family, size=-title_px, weight="bold")
        pill_font = tkfont.Font(root=self, family=self._font_family, size=-pill_px, weight="bold")
        title_w = title_font.measure(self._app_title)

        if self._version_text:
            ver_text_w = pill_font.measure(self._version_text)
            pill_w = max(int(round(44 * s)), ver_text_w + int(round(16 * s)))
            pill_h = max(16, int(round(20 * s)))
            gap = int(round(8 * s))
            total_w = title_w + gap + pill_w
            start_x = cx - total_w / 2.0

            self._canvas.create_text(
                start_x,
                title_y,
                anchor="w",
                text=self._app_title,
                font=(self._font_family, -title_px, "bold"),
                fill=text_hex,
                tags=("brand",),
            )

            pill_bg = "#1B2C26" if self._seasonal else theme.resolve(theme.CHIP_IDL_BG)
            pill_bdr = "#355046" if self._seasonal else border_hex
            pill_fg = "#DCE7E2" if self._seasonal else theme.resolve(theme.CHIP_IDL_FG)
            pill_pil = _render_version_pill_pil(pill_w, pill_h, fill_color=pill_bg, border_color=pill_bdr)
            self._pill_photo = ImageTk.PhotoImage(pill_pil)
            pill_cx = start_x + title_w + gap + pill_w / 2.0
            self._canvas.create_image(pill_cx, title_y, anchor="center", image=self._pill_photo, tags=("brand",))
            self._canvas.create_text(
                pill_cx,
                title_y,
                anchor="center",
                text=self._version_text,
                font=(self._font_family, -pill_px, "bold"),
                fill=pill_fg,
                tags=("brand",),
            )
        else:
            self._canvas.create_text(
                cx,
                title_y,
                anchor="center",
                text=self._app_title,
                font=(self._font_family, -title_px, "bold"),
                fill=text_hex,
                tags=("brand",),
            )

        self._canvas.create_text(
            cx,
            sub_y,
            anchor="center",
            text=self._subtitle,
            font=(self._font_family, -sub_px),
            fill=dim_hex,
            tags=("brand",),
        )

        # Layer 4: Middle Real-Time Startup Checklist (mini checkmarks) + Status Line
        pad_x = int(round(32 * s))
        inner_w = max(120, w - pad_x * 2)
        stages_y = int(round(176 * s))
        status_y = int(round(209 * s))
        bar_y = int(round(234 * s))

        # Subtle divider hairline separating brand section from checklist
        div_y = int(round(156 * s))
        self._canvas.create_line(
            pad_x,
            div_y,
            w - pad_x,
            div_y,
            fill=border_hex,
            width=1,
            tags=("chrome",),
        )

        # Compact horizontal stage checklist with mini checkmarks
        n_stages = len(self._stages)
        stage_px = max(9, int(round(11 * s)))
        slot_w = inner_w / max(1, n_stages)
        self._stage_icon_items = []
        self._stage_text_items = []
        for idx, stage_label in enumerate(self._stages):
            slot_cx = pad_x + slot_w * (idx + 0.5)
            icon_item = self._canvas.create_text(
                slot_cx - int(round(4 * s)),
                stages_y,
                anchor="e",
                text="○",
                font=(self._font_family, -stage_px, "bold"),
                fill=dim_hex,
                tags=("checklist",),
            )
            lbl_item = self._canvas.create_text(
                slot_cx - int(round(1 * s)),
                stages_y,
                anchor="w",
                text=stage_label,
                font=(self._font_family, -stage_px),
                fill=dim_hex,
                tags=("checklist",),
            )
            # Re-center the (icon + label) pair neatly within its slot
            try:
                bx0, _, bx1, _ = self._canvas.bbox(icon_item, lbl_item)
                pair_cx = (bx0 + bx1) / 2.0
                dx = slot_cx - pair_cx
                self._canvas.move(icon_item, dx, 0)
                self._canvas.move(lbl_item, dx, 0)
            except Exception:
                pass
            self._stage_icon_items.append(icon_item)
            self._stage_text_items.append(lbl_item)

        # Current status text (left) & step counter + percentage (right)
        status_px = max(10, int(round(11.5 * s)))
        self._status_item = self._canvas.create_text(
            pad_x,
            status_y,
            anchor="w",
            text=self._status_text,
            font=(self._font_family, -status_px),
            fill=dim_hex,
            tags=("status",),
        )
        self._counter_item = self._canvas.create_text(
            w - pad_x,
            status_y,
            anchor="e",
            text=f"1/{n_stages} · 0%",
            font=(self._font_family, -status_px, "bold"),
            fill=text_hex,
            tags=("status",),
        )

        # Layer 5: Sleek Rounded Horizontal Progress Bar (6-8 logical px)
        self._bar_w = inner_w
        self._bar_h = max(6, int(round(8 * s)))
        self._bar_track_hex = card2_hex
        self._bar_border_hex = border_hex
        self._bar_item = self._canvas.create_image(pad_x, bar_y, anchor="w", tags=("bar",))
        self._render_progress_bar(0.0)
        self._sync_stage_indicators(0.0)

        # Layer 6: Optional Seasonal Top Snow-Dusted Overlay
        if self._seasonal:
            ov_pil = theme.decorate(
                self,
                "splash_overlay",
                width=w,
                height=h,
                border_color=border_hex,
            )
            if ov_pil is not None:
                self._overlay_photo = ImageTk.PhotoImage(ov_pil)
                self._canvas.create_image(0, 0, anchor="nw", image=self._overlay_photo, tags=("overlay",))

    # ------------------------------------------------------------------
    # Thread-Safe Public Interface
    # ------------------------------------------------------------------

    @property
    def current_progress(self) -> float:
        return self._display_progress

    @property
    def target_progress(self) -> float:
        return self._target_progress

    @property
    def current_status(self) -> str:
        return self._status_text

    def update_progress(self, progress: float, status: str) -> None:
        """Thread-safe update of target progress (0.0..1.0) and status message."""
        clamped = max(0.0, min(1.0, float(progress)))
        text = str(status or "")
        should_schedule = False
        with self._lock:
            if self._closed:
                return
            self._pending_update = (clamped, text)
            if not self._update_scheduled:
                self._update_scheduled = True
                should_schedule = True
        if should_schedule:
            self._schedule_on_main(self._apply_pending_update)

    def finish(self, on_complete: Callable[[], None] | None = None) -> None:
        """Thread-safe completion handoff respecting min_display_ms before closing splash."""
        with self._lock:
            if self._closed:
                if on_complete is not None:
                    self._schedule_on_main(on_complete)
                return
            self._on_complete = on_complete
            if self._finishing:
                return
            self._finishing = True
            self._finish_started_at = time.monotonic()
            self._pending_update = (1.0, self._status_text or "Ready")
        self._schedule_on_main(self._begin_finish)

    def set_topmost(self, enabled: bool) -> None:
        """Toggle -topmost safely (e.g., before showing a modal startup confirmation dialog)."""
        def _apply() -> None:
            if self._closed:
                return
            try:
                if self.winfo_exists():
                    self.attributes("-topmost", bool(enabled))
            except tk.TclError:
                pass

        self._schedule_on_main(_apply)

    def close_immediately(self) -> None:
        """Cancel all callbacks and destroy the splash screen immediately (must run on main thread)."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._on_complete = None
        self._cancel_all_afters()
        try:
            if self.winfo_exists():
                self.attributes("-topmost", False)
                self.destroy()
        except tk.TclError:
            pass

    def flush_now(self, progress: float | None = None, status: str | None = None) -> None:
        """Synchronously paint latest progress/status on the main thread before heavy UI build."""
        if self._closed:
            return
        self._apply_pending_update()
        if progress is not None:
            p = max(self._display_progress, min(1.0, float(progress)))
            self._target_progress = max(self._target_progress, p)
            self._display_progress = p
        if status:
            self._status_text = str(status)
            if self._status_item is not None and self.winfo_exists():
                try:
                    self._canvas.itemconfigure(self._status_item, text=self._status_text)
                except tk.TclError:
                    return
        self._render_progress_bar(self._display_progress)
        self._sync_stage_indicators(self._display_progress)
        try:
            if self.winfo_exists():
                self.update_idletasks()
                self.update()
        except tk.TclError:
            pass

    # ------------------------------------------------------------------
    # Internal Main-Thread Scheduling & Rendering
    # ------------------------------------------------------------------

    def _schedule_on_main(self, fn: Callable[[], None]) -> None:
        holder: list[str] = []

        def _wrapped() -> None:
            if holder:
                with self._lock:
                    self._master_after_ids.discard(holder[0])
            fn()

        try:
            aid = self.master.after(0, _wrapped)
            holder.append(aid)
            with self._lock:
                self._master_after_ids.add(aid)
        except (tk.TclError, RuntimeError):
            pass

    def _apply_pending_update(self) -> None:
        with self._lock:
            self._update_scheduled = False
            pending = self._pending_update
            self._pending_update = None
            if self._closed or pending is None:
                return
        prog, text = pending
        # Never regress progress bar backward during startup
        if prog > self._target_progress:
            self._target_progress = prog
        if text:
            self._status_text = text
            if self._status_item is not None and self.winfo_exists():
                try:
                    self._canvas.itemconfigure(self._status_item, text=self._status_text)
                except tk.TclError:
                    pass
        self._sync_stage_indicators(max(self._display_progress, self._target_progress))

    def _begin_finish(self) -> None:
        with self._lock:
            if self._closed or self._finish_begun or self._fading:
                return
            self._finish_begun = True
            if self._finish_started_at <= 0.0:
                self._finish_started_at = time.monotonic()
        self._apply_pending_update()
        self._target_progress = 1.0
        if not self._status_text or self._status_text.endswith("..."):
            self._status_text = "Ready"
        if self._status_item is not None and self.winfo_exists():
            try:
                self._canvas.itemconfigure(self._status_item, text=self._status_text)
            except tk.TclError:
                pass
        self._sync_stage_indicators(1.0)
        if not self._fading and self._anim_after_id is None:
            self._schedule_anim_tick()

    def _schedule_anim_tick(self) -> None:
        if self._closed:
            return
        try:
            if not self.winfo_exists():
                return
            aid = self.after(_FRAME_MS, self._animate_tick)
            self._anim_after_id = aid
            with self._lock:
                self._self_after_ids.add(aid)
        except tk.TclError:
            pass

    def _animate_tick(self) -> None:
        fired = self._anim_after_id
        self._anim_after_id = None
        if fired is not None:
            with self._lock:
                self._self_after_ids.discard(fired)
        if self._closed or self._fading:
            return
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return

        # Drain any pending updates/finish state in case a worker call coalesced
        self._apply_pending_update()
        if self._finishing and not self._finish_begun:
            self._begin_finish()

        now = time.monotonic()
        dt = max(0.005, min(0.10, now - self._last_tick))
        self._last_tick = now

        # 1. Smoothly interpolate progress bar toward target (never abrupt, never stalling)
        diff = self._target_progress - self._display_progress
        if diff > 0.0005:
            speed = 0.30 if self._finishing else 0.18
            step = max(diff * speed, 0.012 if self._finishing else 0.004)
            self._display_progress = min(self._target_progress, self._display_progress + step)
            if self._target_progress - self._display_progress < 0.003:
                self._display_progress = self._target_progress
            self._render_progress_bar(self._display_progress)
            self._sync_stage_indicators(self._display_progress)

        # 2. Gentle pulsing logo glow (~0.55 Hz breathing cycle, pre-rendered sprites)
        self._pulse_phase += dt * 3.4
        glow_t = 0.5 + 0.5 * math.sin(self._pulse_phase)
        glow_idx = max(0, min(len(self._glow_photos) - 1, int(round(glow_t * (len(self._glow_photos) - 1)))))
        if glow_idx != self._last_glow_idx and self._glow_item is not None:
            self._last_glow_idx = glow_idx
            try:
                self._canvas.itemconfigure(self._glow_item, image=self._glow_photos[glow_idx])
            except tk.TclError:
                return

        # 3. Lightweight falling snow particles (Christmas theme only)
        if self._seasonal and self._flake_items:
            self._wind_time += dt
            theme.decorate(
                self,
                "splash_snow_step",
                flakes=self._flakes,
                dt=dt,
                width=self._px_w,
                height=self._px_h,
                wind_time=self._wind_time,
                speed_mult=1.0 * self._scale,
                rng=self._rng,
            )
            canvas = self._canvas
            for idx, (f, item) in enumerate(zip(self._flakes, self._flake_items)):
                try:
                    canvas.coords(item, f.x, f.y)
                    bkt = self._opacity_to_bucket(f.opacity)
                    if bkt != self._flake_buckets[idx]:
                        self._flake_buckets[idx] = bkt
                        if bkt < 0:
                            canvas.itemconfigure(item, state="hidden")
                        else:
                            scaled_d = max(3, int(round(f.diameter * self._scale)))
                            photo = self._get_snow_photo(scaled_d, f.kind, f.tint, f.max_alpha, bkt)
                            canvas.itemconfigure(item, state="normal", image=photo)
                except tk.TclError:
                    return

        # 4. Check completion condition once finish() has been invoked
        if self._finishing:
            elapsed_total = now - self._shown_at
            elapsed_finish = now - self._finish_started_at
            min_met = elapsed_total >= self._min_display_sec
            bar_done = self._display_progress >= 0.995
            # Hard upper cap so splash can never hang even under heavy load
            if min_met and (bar_done or elapsed_finish >= 0.45):
                self._display_progress = 1.0
                self._render_progress_bar(1.0)
                self._sync_stage_indicators(1.0)
                self._start_fade_out()
                return

        self._schedule_anim_tick()

    def _render_progress_bar(self, fraction: float) -> None:
        pct = int(round(max(0.0, min(1.0, float(fraction))) * 100))
        if pct == self._last_bar_pct:
            return
        self._last_bar_pct = pct

        photo = self._bar_photos.get(pct)
        if photo is None:
            bar_pil = theme.decorate(
                self,
                "splash_progress_bar",
                width=self._bar_w,
                height=self._bar_h,
                fraction=pct / 100.0,
                track_color=self._bar_track_hex,
            )
            if bar_pil is None:
                bar_pil = render_default_progress_bar_pil(
                    self._bar_w,
                    self._bar_h,
                    pct / 100.0,
                    track_color=self._bar_track_hex,
                    border_color=self._bar_border_hex,
                    start_color=theme.TEAL,
                    end_color=theme.GREEN,
                )
            photo = ImageTk.PhotoImage(bar_pil)
            self._bar_photos[pct] = photo

        if self._bar_item is not None and self.winfo_exists():
            try:
                self._canvas.itemconfigure(self._bar_item, image=photo)
            except tk.TclError:
                pass

    def _sync_stage_indicators(self, progress: float) -> None:
        if not self.winfo_exists():
            return
        n = len(self._stages)
        if n <= 0:
            return
        p = max(0.0, min(1.0, float(progress)))
        pct = int(round(p * 100))
        all_done = p >= 0.995
        completed = n if all_done else min(n - 1, int(p * n))
        step_num = n if all_done else min(n, completed + 1)

        if self._counter_item is not None:
            try:
                self._canvas.itemconfigure(self._counter_item, text=f"{step_num}/{n} · {pct}%")
            except tk.TclError:
                pass

        stage_key = (completed, all_done)
        if stage_key == self._last_stage_key:
            return
        self._last_stage_key = stage_key

        done_col = theme.GREEN if self._dark else "#16A34A"
        active_col = theme.token("gold", theme.GREEN) if self._seasonal else theme.TEAL
        text_hex = theme.resolve(theme.TEXT)
        dim_hex = theme.resolve(theme.TEXT_DIM)
        stage_px = max(9, int(round(11 * self._scale)))

        for idx in range(n):
            icon_item = self._stage_icon_items[idx]
            lbl_item = self._stage_text_items[idx]
            try:
                if idx < completed:
                    self._canvas.itemconfigure(icon_item, text="✓", fill=done_col)
                    self._canvas.itemconfigure(
                        lbl_item, fill=text_hex, font=(self._font_family, -stage_px)
                    )
                elif idx == completed and not all_done:
                    self._canvas.itemconfigure(icon_item, text="●", fill=active_col)
                    self._canvas.itemconfigure(
                        lbl_item, fill=text_hex, font=(self._font_family, -stage_px, "bold")
                    )
                else:
                    self._canvas.itemconfigure(icon_item, text="○", fill=dim_hex)
                    self._canvas.itemconfigure(
                        lbl_item, fill=dim_hex, font=(self._font_family, -stage_px)
                    )
            except tk.TclError:
                return

    @staticmethod
    def _opacity_to_bucket(opacity: float) -> int:
        if opacity <= 0.04:
            return -1
        idx = int(round(max(0.0, min(1.0, opacity)) * (len(_SNOW_ALPHA_LEVELS) - 1)))
        return max(0, min(len(_SNOW_ALPHA_LEVELS) - 1, idx))

    def _get_snow_photo(
        self, diameter: int, kind: str, tint: str, max_alpha: int, bucket: int
    ) -> ImageTk.PhotoImage:
        key = (diameter, kind, tint, bucket)
        cached = self._snow_photos.get(key)
        if cached is not None:
            return cached
        eff_alpha = max(14, int(round(max_alpha * _SNOW_ALPHA_LEVELS[bucket])))
        pil = theme.decorate(
            self,
            "splash_snow_sprite",
            diameter=diameter,
            kind=kind,
            alpha=eff_alpha,
            tint=tint,
        )
        if pil is None:
            pil = Image.new("RGBA", (diameter, diameter), (255, 255, 255, eff_alpha))
        photo = ImageTk.PhotoImage(pil)
        self._snow_photos[key] = photo
        return photo

    def _start_fade_out(self) -> None:
        with self._lock:
            if self._closed or self._fading:
                return
            self._fading = True
        self._cancel_all_afters()

        def _fade_step(alpha: float) -> None:
            fired = self._fade_after_id
            self._fade_after_id = None
            if fired is not None:
                with self._lock:
                    self._self_after_ids.discard(fired)
            if self._closed:
                return
            nxt = max(0.0, alpha - 0.25)
            try:
                if self.winfo_exists():
                    self.attributes("-alpha", nxt)
            except tk.TclError:
                self._complete_handoff()
                return
            if nxt > 0.02:
                try:
                    aid = self.after(22, _fade_step, nxt)
                    self._fade_after_id = aid
                    with self._lock:
                        self._self_after_ids.add(aid)
                except tk.TclError:
                    self._complete_handoff()
            else:
                self._complete_handoff()

        try:
            _fade_step(1.0)
        except Exception:
            self._complete_handoff()

    def _complete_handoff(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            cb = self._on_complete
            self._on_complete = None

        self._cancel_all_afters()
        try:
            if self.winfo_exists():
                self.attributes("-topmost", False)
                self.destroy()
        except tk.TclError:
            pass

        if cb is not None:
            cb()

    def _cancel_all_afters(self) -> None:
        with self._lock:
            self_ids = list(self._self_after_ids)
            master_ids = list(self._master_after_ids)
            self._self_after_ids.clear()
            self._master_after_ids.clear()
        self._anim_after_id = None
        self._fade_after_id = None
        for aid in self_ids:
            try:
                self.after_cancel(aid)
            except Exception:
                pass
        for aid in master_ids:
            try:
                self.master.after_cancel(aid)
            except Exception:
                pass

    def _on_destroy(self, event: Any = None) -> None:
        if event is not None and event.widget is not self:
            return
        with self._lock:
            self._closed = True
        self._cancel_all_afters()
