"""Christmas ("Holiday") ThemeSpec implementation and UI decoration hooks."""

from __future__ import annotations

import datetime
from pathlib import Path
import tkinter as tk
from typing import Any

import customtkinter as ctk
from PIL import Image, ImageTk

from rbx_manager.ui.themes import base as theme
from . import decorations
from .tokens import (
    SNOW,
    XMAS_ACCENT_HOVERS,
    XMAS_ACCENTS,
    XMAS_DARK_OVERRIDES,
    XMAS_EXTRA_TOKENS,
    XMAS_GOLD,
    XMAS_GOLD_TEXT,
    XMAS_ICE_FG,
    XMAS_RED,
)


class XmasTheme(theme.ThemeSpec):
    """Seasonal Christmas ("Holiday") skin with frosted cards, garland, and live snowfall."""

    def __init__(self) -> None:
        super().__init__(
            id="christmas",
            label="🎄 Christmas",
            appearance_mode="dark",
            is_seasonal=True,
            dark_overrides=dict(XMAS_DARK_OVERRIDES),
            accents=dict(XMAS_ACCENTS),
            accent_hovers=dict(XMAS_ACCENT_HOVERS),
            tokens=dict(XMAS_EXTRA_TOKENS),
        )
        decorations.register_vector_icons()

    def decorate_window_icon(self, win: tk.Misc, assets_dir: Path) -> bool:
        for name in ("header_logo.png", "logo.png"):
            p = assets_dir / name
            if p.exists():
                src = Image.open(p).convert("RGBA").resize((32, 32), Image.Resampling.LANCZOS)
                dec = decorations.decorate_avatar(src, style="hat").resize(
                    (32, 32), Image.Resampling.LANCZOS
                )
                photo = ImageTk.PhotoImage(dec)
                win.iconphoto(True, photo)
                setattr(win, "_xmas_icon_photo", photo)
                return True
        return False

    def decorate_avatar(self, base_img: Image.Image, *, seed: str = "") -> Image.Image:
        style = decorations.avatar_style_for_seed(seed)
        return decorations.decorate_avatar(base_img, style=style)

    def button_icon(self, role: str, size: int = 18) -> Any:
        if role == "launch":
            return decorations.make_sleigh_icon(size)
        if role == "add_account":
            return decorations.make_gift(size)
        return None

    def decorate(self, widget: Any, role: str, **kwargs: Any) -> Any:
        if role == "frost_corners":
            return self._add_frost_corners(widget, **kwargs)
        if role == "brand_version_sprig":
            return self._decorate_brand_header(widget, **kwargs)
        if role == "sidebar_holly_corner":
            return self._decorate_summary_corner(widget)
        if role == "content_garland":
            return self._setup_content_garland(widget, **kwargs)
        if role == "twinkle_stop":
            return self._stop_twinkle(widget)
        if role == "twinkle_toggle":
            return self._toggle_twinkle(widget, **kwargs)
        if role == "nav_pill_create":
            return self._create_nav_pill(widget, **kwargs)
        if role == "nav_pill_sync":
            return self._sync_nav_pill(widget, **kwargs)
        if role == "server_seg_bow":
            return self._setup_server_seg_bow(widget, **kwargs)
        if role == "server_seg_sync":
            return self._sync_server_seg(widget)
        if role == "launch_sparkle":
            return self._decorate_launch_sparkle(widget, **kwargs)
        if role == "launch_snow_cap":
            return self._decorate_launch_snow_cap(widget, **kwargs)
        if role == "search_snowflake":
            return self._decorate_search_snowflake(widget)
        if role == "add_snow_cap":
            return self._decorate_add_snow_cap(widget)
        if role == "table_header_frost":
            return self._decorate_table_header(widget, **kwargs)
        if role == "event_card":
            return self._build_event_card(widget, **kwargs)
        if role == "event_card_update":
            return self._update_event_card(widget, **kwargs)
        if role == "event_card_flurry":
            card = getattr(widget, "_seasonal_event_card", None)
            if card is not None:
                card.trigger_flurry()
            return None
        if role == "settings_appearance_extra":
            return self._build_settings_extra(widget, **kwargs)
        if role == "startup_seasonal_hint":
            return self._maybe_show_seasonal_hint(widget)
        if role == "splash_bg":
            return decorations.render_splash_bg_pil(
                kwargs.get("width", 440),
                kwargs.get("height", 280),
                bg_color=kwargs.get("bg_color", theme.resolve(theme.BG)),
                card_color=kwargs.get("card_color", theme.resolve(theme.CARD)),
                border_color=kwargs.get("border_color", theme.resolve(theme.BORDER)),
            )
        if role == "splash_overlay":
            return decorations.render_splash_overlay_pil(
                kwargs.get("width", 440),
                kwargs.get("height", 280),
                border_color=kwargs.get("border_color", theme.resolve(theme.BORDER)),
            )
        if role == "splash_progress_bar":
            return decorations.render_candy_cane_bar_pil(
                kwargs.get("width", 376),
                kwargs.get("height", 8),
                kwargs.get("fraction", 0.0),
                track_color=kwargs.get("track_color", theme.resolve(theme.CARD_2)),
                bg_color=None,
            )
        if role == "splash_logo":
            base_img = kwargs.get("base_img")
            if base_img is not None:
                return decorations.decorate_avatar(base_img, style="hat")
            return None
        if role == "splash_snow_create":
            return decorations.create_snowflakes(
                kwargs.get("width", 440),
                kwargs.get("height", 280),
                count=kwargs.get("count", 22),
                seed=kwargs.get("seed", 20261225),
            )
        if role == "splash_snow_step":
            decorations.step_snowflakes(
                kwargs["flakes"],
                kwargs["dt"],
                kwargs["width"],
                kwargs["height"],
                wind_time=kwargs.get("wind_time", 0.0),
                speed_mult=kwargs.get("speed_mult", 1.0),
                rng=kwargs.get("rng"),
            )
            return True
        if role == "splash_snow_sprite":
            return decorations.render_snow_particle_pil(
                kwargs.get("diameter", 6),
                kind=kwargs.get("kind", "dot"),
                alpha=kwargs.get("alpha", 200),
                tint=kwargs.get("tint", "white"),
            )
        if role == "splash_prewarm":
            decorations.render_garland_pil(920, 38, twinkle_phase=0, bg_color=theme.resolve(theme.BG))
            decorations.render_frosted_table_header_pil(
                880,
                42,
                header_bg=theme.token("table_hdr_bg", theme.resolve(theme.CARD_2)),
                outer_bg=theme.resolve(theme.BG),
                border_color=theme.resolve(theme.BORDER),
                radius=12,
            )
            return True
        return None

    # ------------------------------------------------------------------
    # Decoration role implementations (moved verbatim from App/AccountsView/SettingsView)
    # ------------------------------------------------------------------

    @staticmethod
    def _add_frost_corners(
        card: ctk.CTkFrame,
        *,
        corners: tuple[str, ...] = ("tl", "tr", "bl", "br"),
        size: int = 24,
        outer_bg: str | None = None,
        radius: int = 12,
        below: tk.Widget | None = None,
    ) -> None:
        card_bg = theme.resolve(theme.CARD)
        out_bg = outer_bg or theme.resolve(theme.BG)
        bdr_col = theme.resolve(theme.BORDER)
        pos_map = {
            "tl": (0.0, 0.0, "nw"),
            "tr": (1.0, 0.0, "ne"),
            "bl": (0.0, 1.0, "sw"),
            "br": (1.0, 1.0, "se"),
        }
        canvas_child = getattr(card, "_canvas", None)
        existing_content = [w for w in card.winfo_children() if w is not canvas_child]
        target_below = below if below is not None else (existing_content[0] if existing_content else None)
        for c in corners:
            if c not in pos_map:
                continue
            rx, ry, anc = pos_map[c]
            lbl = ctk.CTkLabel(
                card,
                text="",
                width=size,
                height=size,
                fg_color="transparent",
                image=decorations.make_frost_corner(
                    size,
                    corner=c,
                    bg_color=card_bg,
                    outer_bg=out_bg,
                    border_color=bdr_col,
                    radius=radius,
                ),
            )
            lbl.place(relx=rx, rely=ry, anchor=anc, x=0, y=0)
            if target_below is not None:
                try:
                    lbl.lower(target_below)
                except Exception:
                    pass
        for child in existing_content:
            try:
                child.lift()
            except Exception:
                pass

    @staticmethod
    def _decorate_brand_header(brand: ctk.CTkFrame, *, app: Any, version_text: str) -> None:
        btext = ctk.CTkFrame(brand, fg_color="transparent")
        btext.pack(side="left", fill="x", expand=True, anchor="n")
        ctk.CTkLabel(
            btext, text="Multi Manager", height=18, font=(app.font, 13, "bold"), text_color=theme.TEXT
        ).pack(anchor="w")
        ctk.CTkLabel(
            btext, text="Roblox", height=16, font=(app.font, 12), text_color=theme.TEXT_DIM
        ).pack(anchor="w")

        ver_wrap = ctk.CTkFrame(brand, width=62, height=40, fg_color="transparent")
        ver_wrap.pack(side="right", anchor="n")
        ver_wrap.pack_propagate(False)
        sprig_ver = ctk.CTkLabel(
            ver_wrap,
            text="",
            width=62,
            height=40,
            image=decorations.make_version_sprig(62, 40, bg_color=theme.resolve(theme.SIDE)),
            fg_color="transparent",
        )
        sprig_ver.place(x=0, y=0)
        app._brand_version_btn = ctk.CTkButton(
            ver_wrap,
            text=version_text,
            width=44,
            height=19,
            corner_radius=999,
            fg_color="#1B2C26",
            hover_color=theme.HOVER,
            border_width=1,
            border_color="#355046",
            text_color="#DCE7E2",
            font=(app.font, 10, "bold"),
            cursor="hand2",
            command=app._open_app_update_settings,
        )
        app._brand_version_btn.place(x=17, y=1)
        app._brand_version_btn.lift()
        decorations.bind_passthrough(sprig_ver, app._brand_version_btn)

    @staticmethod
    def _decorate_summary_corner(summary: ctk.CTkFrame) -> None:
        corner_art = ctk.CTkLabel(
            summary,
            text="",
            width=94,
            height=56,
            image=decorations.make_snow_holly_corner(
                94,
                56,
                bg_color=theme.resolve(theme.CARD),
                outer_bg=theme.resolve(theme.SIDE),
                border_color=theme.resolve(theme.BORDER),
                radius=12,
            ),
            fg_color="transparent",
        )
        corner_art.place(relx=1.0, rely=0.0, anchor="ne", x=0, y=0)

    def _render_garland(self, app: Any, width: int | None = None) -> None:
        app._seasonal_garland_after = None
        lbl = getattr(app, "_seasonal_garland_lbl", None)
        if lbl is None or not app.root.winfo_exists():
            return
        w = max(200, int(width or getattr(app, "_seasonal_garland_w", 920) or 920))
        app._seasonal_garland_w = w
        img = decorations.make_garland(
            w,
            38,
            twinkle_phase=getattr(app, "_seasonal_twinkle_phase", 0),
            bg_color=theme.resolve(theme.BG),
        )
        theme.set_cfg(lbl, image=img)

    def _stop_twinkle(self, app: Any) -> None:
        after_id = getattr(app, "_seasonal_twinkle_after", None)
        if after_id is not None:
            try:
                app.root.after_cancel(after_id)
            except Exception:
                pass
            app._seasonal_twinkle_after = None

    def _start_twinkle(self, app: Any) -> None:
        self._stop_twinkle(app)
        if not app.storage.get_theme_option("xmas_twinkle", False):
            return

        def _tick() -> None:
            app._seasonal_twinkle_after = None
            if not app.root.winfo_exists() or not app.storage.get_theme_option("xmas_twinkle", False):
                return
            app._seasonal_twinkle_phase = 1 - getattr(app, "_seasonal_twinkle_phase", 0)
            self._render_garland(app, getattr(app, "_seasonal_garland_w", 920))
            app._seasonal_twinkle_after = app.root.after(650, _tick)

        app._seasonal_twinkle_after = app.root.after(650, _tick)

    def _toggle_twinkle(self, app: Any, *, enabled: bool) -> None:
        app.storage.set_theme_option("xmas_twinkle", bool(enabled))
        try:
            app.storage.save()
        except Exception as e:
            app._append_log(f"Could not save twinkle preference: {e}")
        if enabled:
            self._start_twinkle(app)
        else:
            self._stop_twinkle(app)
            app._seasonal_twinkle_phase = 0
            self._render_garland(app, getattr(app, "_seasonal_garland_w", 920))

    def _setup_content_garland(self, content: ctk.CTkFrame, *, app: Any) -> int:
        content.grid_rowconfigure(2, weight=1)
        lbl = ctk.CTkLabel(
            content,
            text="",
            height=38,
            fg_color=theme.BG,
            image=decorations.make_garland(920, 38, twinkle_phase=0, bg_color=theme.resolve(theme.BG)),
        )
        lbl.grid(row=0, column=0, sticky="ew")
        app._seasonal_garland_lbl = lbl
        app._seasonal_garland_w = 920
        app._seasonal_garland_after = None
        app._seasonal_twinkle_phase = 0
        app._seasonal_twinkle_after = None

        def _on_resize(event=None) -> None:
            if getattr(app, "_seasonal_garland_lbl", None) is None:
                return
            try:
                scale = ctk.ScalingTracker.get_widget_scaling(content) or 1.0
                raw_w = int(round((getattr(event, "width", 0) or content.winfo_width()) / scale))
            except Exception:
                return
            if raw_w < 100:
                return
            snapped = max(200, ((raw_w + 25) // 50) * 50)
            if snapped == getattr(app, "_seasonal_garland_w", 0):
                return
            prev_after = getattr(app, "_seasonal_garland_after", None)
            if prev_after is not None:
                try:
                    app.root.after_cancel(prev_after)
                except Exception:
                    pass
            app._seasonal_garland_after = app.root.after(
                150, lambda w=snapped: self._render_garland(app, w)
            )

        content.bind("<Configure>", _on_resize)
        if app.storage.get_theme_option("xmas_twinkle", False):
            self._start_twinkle(app)
        return 1

    @staticmethod
    def _create_nav_pill(row: ctk.CTkFrame, *, app: Any, key: str) -> None:
        pill = ctk.CTkLabel(row, text="", fg_color="transparent")
        app._seasonal_nav_pills[key] = pill
        row.bind(
            "<Configure>",
            lambda _e, k=key: XmasTheme._sync_nav_pill(app, key=k) if app._active_nav == k else None,
            add="+",
        )

    @staticmethod
    def _sync_nav_pill(app: Any, *, key: str) -> None:
        pill = app._seasonal_nav_pills.get(key)
        btn = app._nav_buttons.get(key)
        if pill is None:
            return
        try:
            scale = ctk.ScalingTracker.get_widget_scaling(pill) or 1.0
            row_w = int(round(pill.master.winfo_width() / scale))
            row_h = int(round(pill.master.winfo_height() / scale))
        except Exception:
            row_w, row_h = 0, 0
        pw = max(160, row_w) if row_w > 40 else 188
        ph = max(34, row_h) if row_h > 20 else 38
        if getattr(pill, "_last_pill_size", None) == (pw, ph) and pill.winfo_manager():
            return
        setattr(pill, "_last_pill_size", (pw, ph))
        pill_img = decorations.make_dashed_pill(
            pw,
            ph,
            fill=XMAS_RED,
            dash_color=SNOW,
            bg_color=theme.resolve(theme.SIDE),
            radius=9,
        )
        theme.set_cfg(pill, width=pw, height=ph, image=pill_img)
        pill.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        if btn is not None:
            pill.lower(btn)
            btn.lift()

    def _setup_server_seg_bow(self, seg_wrap: ctk.CTkFrame, *, app: Any) -> None:
        app._seasonal_seg_bow = ctk.CTkLabel(
            seg_wrap,
            text="",
            width=34,
            height=15,
            fg_color="transparent",
            image=decorations.make_seg_bow(
                34,
                15,
                top_bg=theme.resolve(theme.CARD),
                rim_bg=theme.resolve(theme.CARD),
                bottom_bg=XMAS_GOLD,
                split_y=9,
                rim_h=0,
            ),
        )
        seg_wrap.bind("<Configure>", lambda _e: app.root.after_idle(lambda: self._sync_server_seg(app)), add="+")
        self._sync_server_seg(app)
        app.root.after(60, lambda: self._sync_server_seg(app))

    @staticmethod
    def _sync_server_seg(app: Any) -> None:
        if not hasattr(app, "server_seg"):
            return
        cur = app.server_seg_var.get()
        vals = ("Auto", "Random", "Lowest", "Same")
        active_btn = None
        try:
            bdict = getattr(app.server_seg, "_buttons_dict", {})
            for name, b in bdict.items():
                b.configure(text_color=XMAS_GOLD_TEXT if name == cur else theme.TEXT)
            active_btn = bdict.get(cur)
        except Exception:
            pass
        bow = getattr(app, "_seasonal_seg_bow", None)
        if bow is not None:
            placed = False
            if active_btn is not None:
                try:
                    app.server_seg.update_idletasks()
                    bw = active_btn.winfo_width()
                    if bw > 8:
                        scale = ctk.ScalingTracker.get_widget_scaling(app.server_seg) or 1.0
                        cx_logical = int(
                            round((app.server_seg.winfo_x() + active_btn.winfo_x() + bw / 2.0) / scale)
                        )
                        btn_top_logical = int(
                            round((app.server_seg.winfo_y() + active_btn.winfo_y()) / scale)
                        )
                        bow_y = max(0, btn_top_logical - 9)
                        bow.place(relx=0.0, rely=0.0, x=cx_logical, y=bow_y, anchor="n")
                        bow.lift()
                        placed = True
                except Exception:
                    placed = False
            if not placed:
                idx = vals.index(cur) if cur in vals else 0
                relx = (idx + 0.5) / len(vals)
                bow.place(relx=relx, rely=0.0, x=0, y=0, anchor="n")
                bow.lift()

    @staticmethod
    def _decorate_launch_sparkle(btn: ctk.CTkButton, *, bg_color: str) -> None:
        spk = ctk.CTkLabel(
            btn,
            text="",
            width=14,
            height=14,
            fg_color=bg_color,
            image=decorations.make_sparkle_icon(14, decorations.XMAS_GOLD_LIGHT),
        )
        spk.place(relx=1.0, rely=0.50, anchor="e", x=-8)
        decorations.bind_passthrough(spk, btn)

    @staticmethod
    def _decorate_launch_snow_cap(split: ctk.CTkFrame, *, app: Any, launch_bg: str, on_left: Any, on_menu: Any) -> None:
        card_bg = theme.resolve(theme.CARD)
        cap_h = 12
        snow_btn = ctk.CTkLabel(
            split,
            text="",
            width=168,
            height=cap_h,
            fg_color="transparent",
            image=decorations.make_snow_cap(
                168, cap_h, corner="split", bg_color=launch_bg, outer_bg=card_bg, radius=8
            ),
        )
        snow_btn.place(x=0, y=0, anchor="nw")
        snow_btn.lift()
        app._seasonal_launch_cap_w = 168

        def _sync_cap(ev=None) -> None:
            try:
                scale = ctk.ScalingTracker.get_widget_scaling(split) or 1.0
                raw_w = getattr(ev, "width", 0) or split.winfo_width()
                sw = int(round(raw_w / scale))
            except Exception:
                return
            if sw < 60 or abs(sw - app._seasonal_launch_cap_w) < 1:
                return
            app._seasonal_launch_cap_w = sw
            cap_img = decorations.make_snow_cap(
                sw, cap_h, corner="split", bg_color=launch_bg, outer_bg=card_bg, radius=8
            )
            theme.set_cfg(snow_btn, width=sw, image=cap_img)
            snow_btn.lift()

        def _on_click(ev) -> None:
            try:
                w_now = int(split.winfo_width() or app._seasonal_launch_cap_w)
                scale = ctk.ScalingTracker.get_widget_scaling(split) or 1.0
                menu_zone = int(round(34 * scale))
                if ev.x >= max(0, w_now - menu_zone):
                    on_menu()
                else:
                    on_left()
            except Exception:
                pass

        split.bind("<Configure>", _sync_cap, add="+")
        snow_btn.bind("<Button-1>", _on_click)
        app.root.after_idle(_sync_cap)

    @staticmethod
    def _decorate_search_snowflake(entry: ctk.CTkEntry) -> None:
        sf = ctk.CTkLabel(
            entry,
            text="",
            width=16,
            height=16,
            fg_color=theme.CARD_2,
            image=decorations.make_snowflake_icon(14, XMAS_ICE_FG),
        )
        sf.place(relx=1.0, rely=0.5, anchor="e", x=-8)
        sf.bind("<Button-1>", lambda _e: entry.focus_set())

    @staticmethod
    def _decorate_add_snow_cap(btn: ctk.CTkButton) -> None:
        add_cap = ctk.CTkLabel(
            btn,
            text="",
            width=54,
            height=13,
            fg_color="transparent",
            image=decorations.make_snow_cap(
                54,
                13,
                corner="tr",
                bg_color=XMAS_RED,
                outer_bg=theme.resolve(theme.BG),
                border_color="#CE4B53",
                radius=8,
            ),
        )
        add_cap.place(relx=1.0, rely=0.0, anchor="ne", x=0, y=0)
        decorations.bind_passthrough(add_cap, btn)

    @staticmethod
    def _decorate_table_header(hdr: ctk.CTkFrame, *, app: Any, hdr_h: int, hdr_bg_hex: str) -> None:
        app._seasonal_tbl_hdr_w = 880
        hdr_bg_lbl = ctk.CTkLabel(
            hdr,
            text="",
            height=hdr_h,
            fg_color="transparent",
            image=decorations.make_frosted_table_header(
                app._seasonal_tbl_hdr_w,
                hdr_h,
                header_bg=hdr_bg_hex,
                outer_bg=theme.resolve(theme.BG),
                border_color=theme.resolve(theme.BORDER),
                radius=12,
            ),
        )
        hdr_bg_lbl.place(x=0, y=0, relwidth=1.0, relheight=1.0)

        def _sync(ev=None) -> None:
            try:
                scale = ctk.ScalingTracker.get_widget_scaling(hdr) or 1.0
                raw_w = getattr(ev, "width", 0) or hdr.winfo_width()
                hw = int(round(raw_w / scale))
            except Exception:
                return
            if hw < 120 or abs(hw - app._seasonal_tbl_hdr_w) < 2:
                return
            app._seasonal_tbl_hdr_w = hw
            img = decorations.make_frosted_table_header(
                hw,
                hdr_h,
                header_bg=hdr_bg_hex,
                outer_bg=theme.resolve(theme.BG),
                border_color=theme.resolve(theme.BORDER),
                radius=12,
            )
            theme.set_cfg(hdr_bg_lbl, width=hw, image=img)

        hdr.bind("<Configure>", _sync, add="+")
        app.root.after_idle(_sync)

    @staticmethod
    def _build_event_card(sidebar: ctk.CTkFrame, *, app: Any, period_text: str) -> Any:
        card = decorations.SnowfallEventCard(
            sidebar,
            font_family=app.font,
            period_text=period_text,
            card_bg=theme.resolve(theme.CARD),
            track_bg=theme.resolve(theme.CARD_2),
            outer_bg=theme.resolve(theme.SIDE),
            border_color=theme.resolve(theme.BORDER),
            text_color=theme.resolve(theme.TEXT),
            text_dim=theme.resolve(theme.TEXT_DIM),
            urgent_color=XMAS_GOLD,
            ice_fg=XMAS_ICE_FG,
            clock_pil_factory=lambda sz: theme._render_vector_icon("clock", XMAS_ICE_FG, sz),
            card_height=104,
        )
        card.pack(side="bottom", fill="x", padx=12, pady=(0, 0))
        app._seasonal_event_card = card
        return card

    @staticmethod
    def _update_event_card(
        app: Any,
        *,
        remaining_text: str,
        fraction: float,
        urgent: bool = False,
        period_text: str | None = None,
    ) -> bool:
        card = getattr(app, "_seasonal_event_card", None)
        if card is None:
            return False
        card.update_timer(
            remaining_text,
            fraction=fraction,
            urgent=urgent,
            period_text=period_text,
        )
        return True

    def _build_settings_extra(self, card: ctk.CTkFrame, *, app: Any) -> None:
        twinkle_row = ctk.CTkFrame(card, fg_color="transparent")
        twinkle_row.pack(fill="x", padx=16, pady=(0, 14))
        var = tk.BooleanVar(value=bool(app.storage.get_theme_option("xmas_twinkle", False)))
        app._seasonal_twinkle_var = var
        cb = ctk.CTkCheckBox(
            twinkle_row,
            text="Twinkling lights (Christmas only)",
            variable=var,
            command=lambda: self._toggle_twinkle(app, enabled=bool(var.get())),
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=5,
            border_width=2,
            fg_color=theme.accent("primary"),
            hover_color=theme.accent_hover("primary"),
            border_color=theme.BORDER,
            text_color=theme.TEXT if theme.is_seasonal() else theme.TEXT_DIM,
            font=(app.font, 12),
            state="normal" if theme.is_seasonal() else "disabled",
        )
        cb.pack(side="left")

    @staticmethod
    def _maybe_show_seasonal_hint(app: Any) -> None:
        if not app.root.winfo_exists():
            return
        if app.storage.skin != "default":
            return
        today = datetime.date.today()
        in_season = (today.month == 12) or (today.month == 1 and today.day <= 6)
        if not in_season or app.storage.get_theme_option("xmas_hint_shown_year", 0) == today.year:
            return
        app.storage.set_theme_option("xmas_hint_shown_year", today.year)
        try:
            app.storage.save()
        except Exception:
            pass
        app.show_toast("🎄 Christmas theme available in Settings → Appearance", kind="info")


THEME = XmasTheme()
