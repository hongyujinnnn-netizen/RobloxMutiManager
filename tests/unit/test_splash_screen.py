"""Unit and integration tests for the theme-aware startup splash screen."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import threading
import time

import customtkinter as ctk
import pytest

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
for _p in (str(ROOT), str(SRC)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from rbx_manager.app import main as app_main
from rbx_manager.app.version import APP_VERSION
from rbx_manager.roblox import api as roblox_api
from rbx_manager.storage.app_storage import peek_saved_theme
from rbx_manager.ui.splash_screen import (
    SPLASH_HEIGHT,
    SPLASH_WIDTH,
    SplashScreen,
    render_default_progress_bar_pil,
    render_default_splash_bg_pil,
)
from rbx_manager.ui.themes import base as theme, registry as theme_registry
from scripts.build_patch import collect_patch_files


@pytest.fixture(autouse=True)
def _reset_theme_after_test():
    theme.apply_skin("default")
    yield
    theme.apply_skin("default")


def test_peek_saved_theme_reads_saved_modes_and_handles_errors(tmp_path: Path):
    missing = tmp_path / "missing.json"
    assert peek_saved_theme(missing) == ("light", "default")

    dark_file = tmp_path / "dark.json"
    dark_file.write_text(json.dumps({"theme": "dark", "skin": "default"}), encoding="utf-8")
    assert peek_saved_theme(dark_file) == ("dark", "default")

    xmas_file = tmp_path / "xmas.json"
    xmas_file.write_text(json.dumps({"theme": "dark", "skin": "christmas"}), encoding="utf-8")
    assert peek_saved_theme(xmas_file) == ("dark", "christmas")

    bad_file = tmp_path / "bad.json"
    bad_file.write_text("{not valid json", encoding="utf-8")
    assert peek_saved_theme(bad_file) == ("light", "default")


@pytest.mark.parametrize("dark", [True, False])
def test_default_splash_renderers(dark: bool):
    bg = render_default_splash_bg_pil(SPLASH_WIDTH, SPLASH_HEIGHT, dark=dark)
    assert bg.mode == "RGBA"
    assert bg.size == (SPLASH_WIDTH, SPLASH_HEIGHT)

    for frac in (-0.2, 0.0, 0.5, 1.0, 1.5):
        bar = render_default_progress_bar_pil(376, 8, frac)
        assert bar.mode == "RGBA"
        assert bar.size == (376, 8)


def test_christmas_splash_theme_hooks():
    assert theme.apply_skin("christmas") == "christmas"
    bg = theme.decorate(None, "splash_bg", width=440, height=280)
    ov = theme.decorate(None, "splash_overlay", width=440, height=280)
    bar = theme.decorate(None, "splash_progress_bar", width=376, height=8, fraction=0.6)
    flakes = theme.decorate(None, "splash_snow_create", width=440, height=280, count=16)

    assert bg is not None and bg.size == (440, 280)
    assert ov is not None and ov.size == (440, 280)
    assert bar is not None and bar.size == (376, 8)
    assert flakes is not None and len(flakes) == 16


@pytest.mark.parametrize(
    "mode,skin,expect_snow",
    [
        ("dark", "default", False),
        ("light", "default", False),
        ("dark", "christmas", True),
    ],
)
def test_splash_screen_thread_safe_lifecycle_and_handoff(mode: str, skin: str, expect_snow: bool):
    root = ctk.CTk()
    root.withdraw()
    tk_errors: list[tuple] = []
    root.report_callback_exception = lambda exc, val, tb: tk_errors.append((exc, val))

    try:
        spec = theme_registry.resolve_saved_theme(mode, skin)
        theme.apply_skin(spec.id if spec.is_seasonal else "default")
        theme.apply_theme(root, spec.appearance_mode)

        min_ms = 180
        splash = SplashScreen(root, version=APP_VERSION, min_display_ms=min_ms)
        splash.update()

        assert bool(splash.overrideredirect()) is True
        assert splash._version_text == f"v{APP_VERSION}"
        assert bool(splash._flake_items) is expect_snow

        completed_at: list[float] = []
        worker_errors: list[BaseException] = []
        started = time.monotonic()

        def _worker() -> None:
            try:
                splash.update_progress(0.25, "Initializing configuration...")
                time.sleep(0.04)
                splash.update_progress(0.55, "Acquiring Roblox mutex...")
                time.sleep(0.04)
                splash.update_progress(0.85, "Connecting to game data...")
                time.sleep(0.04)
                splash.finish(on_complete=lambda: (completed_at.append(time.monotonic()), root.quit()))
            except BaseException as exc:
                worker_errors.append(exc)
                root.after(0, root.quit)

        t = threading.Thread(target=_worker, daemon=True)
        t.start()

        # Hard safety timeout so a broken splash can never hang pytest
        failsafe = root.after(3000, root.quit)
        root.mainloop()
        try:
            root.after_cancel(failsafe)
        except Exception:
            pass
        t.join(timeout=1.0)

        assert not worker_errors, f"Worker thread raised: {worker_errors}"
        assert not tk_errors, f"Tk callback raised: {tk_errors}"
        assert len(completed_at) == 1, "on_complete callback did not fire cleanly"
        assert (completed_at[0] - started) >= (min_ms / 1000.0) - 0.03
        assert not splash.winfo_exists()
        assert len(splash._self_after_ids) == 0
        assert len(splash._master_after_ids) == 0
    finally:
        try:
            root.destroy()
        except Exception:
            pass


def test_splash_close_immediately_cancels_callbacks_cleanly():
    root = ctk.CTk()
    root.withdraw()
    tk_errors: list[tuple] = []
    root.report_callback_exception = lambda exc, val, tb: tk_errors.append((exc, val))

    try:
        theme.apply_skin("default")
        theme.apply_theme(root, "dark")
        splash = SplashScreen(root, version=APP_VERSION, min_display_ms=700)
        splash.update()
        splash.update_progress(0.4, "Acquiring Roblox mutex...")
        splash.close_immediately()

        # Pump a few ticks to verify no stale .after() callback fires TclError
        root.after(120, root.quit)
        root.mainloop()

        assert not splash.winfo_exists()
        assert not tk_errors
        assert len(splash._self_after_ids) == 0
        assert len(splash._master_after_ids) == 0
    finally:
        try:
            root.destroy()
        except Exception:
            pass


def test_prefetch_game_info_bounded_handles_timeout_and_exception(monkeypatch):
    def _slow(_place_id: str):
        time.sleep(3.0)
        return {"name": "Slow"}

    monkeypatch.setattr(roblox_api, "get_game_info", _slow)
    t0 = time.monotonic()
    info, warn = app_main._prefetch_game_info_bounded("123456", timeout=0.15)
    elapsed = time.monotonic() - t0
    assert info is None
    assert warn is not None and "timed out" in warn.lower()
    assert elapsed < 0.6

    def _boom(_place_id: str):
        raise RuntimeError("network offline")

    monkeypatch.setattr(roblox_api, "get_game_info", _boom)
    info2, warn2 = app_main._prefetch_game_info_bounded("123456", timeout=0.5)
    assert info2 is None
    assert warn2 is not None and "network offline" in warn2


def test_patch_packager_includes_splash_screen():
    rels = [rel for _, rel in collect_patch_files(ROOT)]
    assert "rbx_manager/ui/splash_screen.py" in rels


def test_fast_theme_peek_and_lazy_secondary_views(tmp_path: Path):
    cfg = tmp_path / "accounts.json"
    cfg.write_text(json.dumps({"theme": "dark", "skin": "christmas"}), encoding="utf-8")
    assert app_main._peek_saved_theme_fast(cfg) == ("dark", "christmas")
    assert app_main._peek_saved_theme_fast(tmp_path / "missing.json") == ("light", "default")

    from rbx_manager.storage.app_storage import Storage
    from rbx_manager.ui.app_shell import App

    st = Storage(path=cfg)
    st.load()
    root = ctk.CTk()
    root.withdraw()
    try:
        theme_registry.apply_saved_theme(root, st)
        app = App(root, st)
        # Heavy secondary tabs are deferred on initial open for fast startup
        assert "accounts" in app._views
        assert "activity" in app._views
        assert "farm" not in app._views
        assert "settings" not in app._views
        assert "friends" not in app._views
        assert "saved" not in app._views

        # Opening each tab lazily constructs & grids it once
        for tab in ("settings", "farm", "friends", "saved", "accounts"):
            app._switch_nav(tab)
            assert tab in app._views
            assert app._views[tab].winfo_manager() == "grid"
        theme.decorate(app, "twinkle_stop")
        app.farm.shutdown()
    finally:
        root.destroy()
