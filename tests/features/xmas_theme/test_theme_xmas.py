"""Unit tests for the Christmas ("Holiday") UI theme, Pillow renderers, and persistence."""

from __future__ import annotations

import json
from pathlib import Path
import sys

from PIL import Image
import pytest

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "src"
for _p in (str(ROOT), str(SRC)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from rbx_manager.storage.app_storage import Storage
from rbx_manager.ui.themes import base as theme, registry as theme_registry
from rbx_manager.ui.themes.seasonal import xmas as theme_xmas
from scripts.build_patch import collect_patch_files


@pytest.fixture(autouse=True)
def _reset_skin_after_test():
    """Ensure every test leaves theme.py in its clean default skin."""
    theme.apply_skin("default")
    theme_xmas.clear_cache()
    yield
    theme.apply_skin("default")
    theme_xmas.clear_cache()


def test_apply_skin_overrides_and_restores_tokens():
    orig_bg = theme.BG
    orig_card = theme.CARD
    orig_border = theme.BORDER
    orig_chip_run = theme.CHIP_RUN_BG
    orig_chip_idl = theme.CHIP_IDL_BG

    assert not theme.is_seasonal()
    assert theme.accent("primary") == theme.BLUE
    assert theme.accent("segment_selected") == theme.BLUE

    assert theme.apply_skin("christmas") == "christmas"
    assert theme.is_seasonal()
    # Light side preserved, dark side overridden to charcoal-pine / deep forest palette
    assert theme.BG == (orig_bg[0], "#0F1916")
    assert theme.CARD == (orig_card[0], "#14221D")
    assert theme.BORDER == (orig_border[0], "#2B4239")
    assert theme.CHIP_RUN_BG == (orig_chip_run[0], "#123A25")
    assert theme.CHIP_IDL_BG == (orig_chip_idl[0], "#1C3340")
    assert theme.accent("primary") == theme_xmas.XMAS_RED
    assert theme.accent("launch") == theme_xmas.XMAS_GREEN
    assert theme.accent("hop") == theme_xmas.XMAS_BURGUNDY
    assert theme.accent("rejoin") == theme_xmas.XMAS_ICE
    assert theme.accent("segment_selected") == theme_xmas.XMAS_GOLD
    assert theme.accent_hover("primary") == theme_xmas.XMAS_RED_HOVER

    # Restoring default skin restores exact original tuples
    assert theme.apply_skin("default") == "default"
    assert not theme.is_seasonal()
    assert theme.BG == orig_bg
    assert theme.CARD == orig_card
    assert theme.BORDER == orig_border
    assert theme.CHIP_RUN_BG == orig_chip_run
    assert theme.CHIP_IDL_BG == orig_chip_idl


@pytest.mark.parametrize("width", [12, 180, 920, 1600])
def test_garland_renderer_sizes_and_caching(width: int):
    img1 = theme_xmas.render_garland_pil(width, 30, twinkle_phase=0)
    img2 = theme_xmas.render_garland_pil(width, 30, twinkle_phase=0)
    img_p1 = theme_xmas.render_garland_pil(width, 30, twinkle_phase=1)

    assert img1.mode == "RGBA"
    assert img1.size == (width, 30)
    assert img1 is img2
    assert img_p1.size == (width, 30)
    assert img_p1 is not img1


@pytest.mark.parametrize("corner", ["top", "tr", "tl"])
def test_snow_cap_renderer_and_cache(corner: str):
    img1 = theme_xmas.render_snow_cap_pil(120, 14, corner=corner)
    img2 = theme_xmas.render_snow_cap_pil(120, 14, corner=corner)
    assert img1.mode == "RGBA"
    assert img1.size == (120, 14)
    assert img1 is img2


@pytest.mark.parametrize("corner", ["tl", "tr", "bl", "br"])
def test_frost_corner_renderer_and_cache(corner: str):
    img1 = theme_xmas.render_frost_corner_pil(22, corner=corner)
    img2 = theme_xmas.render_frost_corner_pil(22, corner=corner)
    assert img1.mode == "RGBA"
    assert img1.size == (22, 22)
    assert img1 is img2


def test_misc_decorations_and_vector_icons():
    for fn, args in (
        (theme_xmas.render_holly_pil, (28,)),
        (theme_xmas.render_bow_pil, (18,)),
        (theme_xmas.render_gift_pil, (24,)),
        (theme_xmas.render_sleigh_icon_pil, (18,)),
        (theme_xmas.render_snowflake_icon_pil, (14,)),
        (theme_xmas.render_sparkle_icon_pil, (14,)),
    ):
        a = fn(*args)
        b = fn(*args)
        assert a.mode == "RGBA"
        assert a.size == (args[0], args[0])
        assert a is b

    pill1 = theme_xmas.render_dashed_pill_pil(188, 38)
    pill2 = theme_xmas.render_dashed_pill_pil(188, 38)
    assert pill1.size == (188, 38)
    assert pill1 is pill2

    # Vector icons registered in theme.py (T7)
    for icon_name in ("sleigh", "snowflake", "gift", "sparkle"):
        rendered = theme._render_vector_icon(icon_name, "#FFFFFF", 16)
        assert rendered.mode == "RGBA"
        assert rendered.size == (16, 16)
        # Ensure non-empty pixels were drawn
        assert rendered.getbbox() is not None


@pytest.mark.parametrize("fraction", [-0.5, 0.0, 0.5, 1.0, 2.5])
def test_candy_cane_bar_clamping_and_caching(fraction: float):
    bar1 = theme_xmas.render_candy_cane_bar_pil(162, 8, fraction)
    bar2 = theme_xmas.render_candy_cane_bar_pil(162, 8, fraction)
    assert bar1.mode == "RGBA"
    assert bar1.size == (162, 8)
    assert bar1 is bar2


@pytest.mark.parametrize("style", ["hat", "wreath"])
def test_decorate_avatar_transparent_and_safe_edges(style: str):
    # Normal 36x36 avatar
    src = Image.new("RGBA", (36, 36), (40, 120, 200, 255))
    dec = theme_xmas.decorate_avatar(src, style=style)
    assert dec.mode == "RGBA"
    assert dec.size == (45, 45)
    # Corner pixel stays transparent (no opaque box background)
    assert dec.getpixel((0, 0))[3] == 0

    # None input does not crash
    dec_none = theme_xmas.decorate_avatar(None, style=style)
    assert dec_none.mode == "RGBA"
    assert dec_none.size[0] >= 15

    # Tiny 4x4 input does not crash
    tiny = Image.new("RGBA", (4, 4), (255, 0, 0, 255))
    dec_tiny = theme_xmas.decorate_avatar(tiny, style=style)
    assert dec_tiny.mode == "RGBA"
    assert dec_tiny.size[0] >= 15


def test_avatar_style_for_seed_deterministic():
    styles = {theme_xmas.avatar_style_for_seed(f"acc-{i}") for i in range(40)}
    assert styles == {"hat", "wreath"}
    assert theme_xmas.avatar_style_for_seed("fixed-id") == theme_xmas.avatar_style_for_seed("fixed-id")


def test_storage_skin_roundtrip_and_legacy_fallback(tmp_path: Path):
    # Legacy accounts.json without skin / xmas_twinkle / xmas_hint_shown_year
    acc_file = tmp_path / "accounts.json"
    acc_file.write_text(json.dumps({"version": 2, "accounts": [], "theme": "dark"}), encoding="utf-8")

    st = Storage(path=acc_file)
    st.load()
    assert st.theme == "dark"
    assert st.skin == "default"
    assert st.get_theme_option("xmas_twinkle", False) is False
    assert st.get_theme_option("xmas_hint_shown_year", 0) == 0

    # Round-trip Christmas settings via generic theme_options
    st.skin = "christmas"
    st.set_theme_option("xmas_twinkle", True)
    st.set_theme_option("xmas_hint_shown_year", 2026)
    st.save()

    st2 = Storage(path=acc_file)
    st2.load()
    assert st2.theme == "dark"
    assert st2.skin == "christmas"
    assert st2.get_theme_option("xmas_twinkle", False) is True
    assert st2.get_theme_option("xmas_hint_shown_year", 0) == 2026


def test_storage_preserves_unknown_theme_keys_at_top_level(tmp_path: Path):
    acc_file = tmp_path / "accounts.json"
    acc_file.write_text(
        json.dumps(
            {
                "version": 2,
                "accounts": [],
                "theme": "dark",
                "skin": "christmas",
                "xmas_twinkle": True,
                "xmas_hint_shown_year": 2025,
            }
        ),
        encoding="utf-8",
    )
    st = Storage(path=acc_file)
    st.load()
    assert st.get_theme_option("xmas_twinkle", False) is True
    assert st.get_theme_option("xmas_hint_shown_year", 0) == 2025
    st.save()
    raw = json.loads(acc_file.read_text(encoding="utf-8"))
    assert raw["xmas_twinkle"] is True
    assert raw["xmas_hint_shown_year"] == 2025


def test_unknown_or_removed_christmas_theme_falls_back_to_dark(monkeypatch):
    reduced = {k: v for k, v in theme_registry.THEMES.items() if k != "christmas"}
    monkeypatch.setattr(theme_registry, "THEMES", reduced)
    assert theme_registry.get_theme("christmas").id == "dark"
    assert theme_registry.resolve_saved_theme("light", "christmas").id == "dark"
    assert theme_registry.resolve_saved_theme("dark", "christmas").id == "dark"
    assert theme_registry.resolve_saved_theme("light", "default").id == "light"


def test_patch_packager_includes_theme_xmas():
    rels = [rel for _, rel in collect_patch_files(ROOT)]
    assert "rbx_manager/ui/themes/seasonal/xmas/decorations.py" in rels


def test_snow_card_bg_overlay_and_transparent_candy_bar():
    bg1 = theme_xmas.render_snow_card_bg_pil(188, 104)
    bg2 = theme_xmas.render_snow_card_bg_pil(188, 104)
    assert bg1.mode == "RGBA"
    assert bg1.size == (188, 104)
    assert bg1 is bg2

    ov1 = theme_xmas.render_snow_card_overlay_pil(188, 104)
    ov2 = theme_xmas.render_snow_card_overlay_pil(188, 104)
    assert ov1.mode == "RGBA"
    assert ov1.size == (188, 104)
    assert ov1 is ov2
    # Center of the overlay must stay fully transparent so snow & text show through
    assert ov1.getpixel((94, 52))[3] == 0
    # Outer corner pixel is opaque outer_bg to clip snowflakes to rounded corners
    assert ov1.getpixel((0, 0))[3] == 255

    # Transparent-corner candy-cane bar for compositing over live snow
    bar = theme_xmas.render_candy_cane_bar_pil(164, 10, 0.65, bg_color=None)
    assert bar.mode == "RGBA"
    assert bar.size == (164, 10)
    assert bar.getpixel((0, 0))[3] <= 8


@pytest.mark.parametrize("kind", ["dot", "crystal"])
@pytest.mark.parametrize("tint", ["white", "ice", "gold"])
def test_snow_particle_renderer_and_cache(kind: str, tint: str):
    p1 = theme_xmas.render_snow_particle_pil(8, kind=kind, alpha=200, tint=tint)
    p2 = theme_xmas.render_snow_particle_pil(8, kind=kind, alpha=200, tint=tint)
    assert p1.mode == "RGBA"
    assert p1.size == (8, 8)
    assert p1 is p2
    assert p1.getbbox() is not None


def test_snowflake_physics_fall_sway_respawn_and_fade():
    flakes = theme_xmas.create_snowflakes(188, 104, count=22, seed=42)
    assert len(flakes) == 22
    tiers = {f.tier for f in flakes}
    assert tiers == {0, 1, 2}

    # Place one flake near bottom to verify clean respawn at top + fade envelope
    flakes[0].y = 100.0
    prev_y_mid = flakes[10].y
    theme_xmas.step_snowflakes(flakes, 0.2, 188, 104, wind_time=1.0, speed_mult=1.0)
    assert flakes[0].y < 20.0
    assert flakes[10].y != prev_y_mid
    for f in flakes:
        assert 0.0 <= f.opacity <= 1.0
        assert 4.0 <= f.x <= 184.0


def test_christmas_event_card_timer_updates_from_tick(tmp_path: Path):
    import time
    import customtkinter as ctk
    from rbx_manager.ui.app_shell import App

    acc_file = tmp_path / "accounts.json"
    st = Storage(path=acc_file)
    st.theme = "dark"
    st.skin = "christmas"
    st.event_period = 300
    st.event_anchor = time.time() - 120.0
    st.save()

    st2 = Storage(path=acc_file)
    st2.load()

    win = ctk.CTk()
    win.withdraw()
    try:
        spec = theme_registry.apply_saved_theme(win, st2)
        assert spec.id == "christmas"
        app = App(win, st2)
        win.update_idletasks()
        card = app._seasonal_event_card
        assert card is not None
        assert card._remaining_text != "in --"
        assert card._remaining_text.startswith("in ")
        assert 0.3 <= card._fraction <= 0.5
        if card._canvas is not None and card._time_item is not None:
            assert card._canvas.itemcget(card._time_item, "text") == card._remaining_text
        theme.decorate(app, "twinkle_stop")
    finally:
        win.destroy()


@pytest.mark.parametrize("skin", ["default", "christmas"])
def test_ui_busy_redraw_helpers_and_stacked_tab_switching(tmp_path: Path, skin: str):
    import customtkinter as ctk
    from rbx_manager.ui.app_shell import App

    theme.notify_ui_busy(120)
    assert theme.is_ui_busy() is True

    acc_file = tmp_path / f"accounts_{skin}.json"
    st = Storage(path=acc_file)
    st.theme = "dark"
    st.skin = skin
    st.save()

    st2 = Storage(path=acc_file)
    st2.load()

    win = ctk.CTk()
    win.withdraw()
    try:
        theme_registry.apply_saved_theme(win, st2)
        app = App(win, st2)
        # All 6 views remain stacked under grid (no grid_remove reflow on switch)
        for frame in app._views.values():
            assert frame.winfo_manager() == "grid"
        for tab in ("farm", "accounts", "friends", "saved", "activity", "settings", "accounts"):
            app._switch_nav(tab)
            assert app._active_nav == tab
        # Redraw helpers and smooth-scroll stop must be safe on withdrawn/mapped widgets
        assert theme.freeze_redraw(app.views_container) is None or isinstance(
            theme.freeze_redraw(app.views_container), int
        )
        theme.thaw_redraw(app.views_container, target=app._views["accounts"])
        theme.flush_dirty_paint(app.views_container)
        theme.stop_all_smooth_scroll()
        theme.decorate(app, "twinkle_stop")
    finally:
        win.destroy()
