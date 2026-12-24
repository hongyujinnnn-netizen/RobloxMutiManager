"""Tests for Fishing failure-banner detection, 3x cast-into-water auto-stop, and caught item detection."""

from __future__ import annotations

import json
from pathlib import Path
import threading
import time
from typing import Any

from PIL import Image, ImageDraw
import pytest

from rbx_manager.farm.engine import EngineStatus, FarmEngine
from rbx_manager.farm.stats import FarmStatsStore
from rbx_manager.models import AppSettings
from rbx_manager.features.switch_hit.config import SwitchHitConfig
from rbx_manager.features.fishing.config import FishingConfig
from rbx_manager.features.fishing.detector import (
    CaughtItem,
    ClickFastDetector,
    FishingBannerDetector,
    FishingItemDetector,
)
from rbx_manager.features.fishing.stats import (
    CatchRecord,
    FishingStats,
    MAX_FISHING_HISTORY,
    merge_history,
)
from rbx_manager.features.fishing.task import FishingTask


# ---------------------------------------------------------------------------
# Synthetic frame builders matching Roblox HUD geometry & colors
# ---------------------------------------------------------------------------


def _make_blank_frame(w: int = 1280, h: int = 720) -> Image.Image:
    return Image.new("RGB", (w, h), (72, 24, 96))


def _make_click_fast_frame(w: int = 1280, h: int = 720) -> Image.Image:
    im = _make_blank_frame(w, h)
    draw = ImageDraw.Draw(im)
    # Lime-green bar inside BAR_BOX (0.20..0.56, 0.79..0.93)
    draw.rectangle(
        [int(w * 0.24), int(h * 0.83), int(w * 0.50), int(h * 0.89)],
        fill=(120, 235, 40),
    )
    # Red STOP badge inside STOP_BOX (0.69..0.80, 0.80..0.94)
    draw.rectangle(
        [int(w * 0.71), int(h * 0.83), int(w * 0.78), int(h * 0.91)],
        fill=(230, 35, 35),
    )
    # White 'Click Fast!' text block inside TEXT_BOX (0.36..0.59, 0.745..0.87)
    draw.rectangle(
        [int(w * 0.40), int(h * 0.78), int(w * 0.55), int(h * 0.83)],
        fill=(250, 250, 250),
    )
    return im


def _make_error_banner_frame(tag_color_offset: int = 0, w: int = 1280, h: int = 720) -> Image.Image:
    """Create a frame containing coral-red text with black outline in ERROR_BOX."""
    im = _make_blank_frame(w, h)
    draw = ImageDraw.Draw(im)
    # Black outline box inside ERROR_BOX (0.34..0.66, 0.835..0.892)
    x1, y1 = int(w * 0.41), int(h * 0.848)
    x2, y2 = int(w * 0.59), int(h * 0.880)
    draw.rectangle([x1 - 4, y1 - 4, x2 + 4, y2 + 4], fill=(15, 15, 15))
    # Coral-red stripes resembling text strokes (so dark pixels stay adjacent across full span)
    for sx in range(x1, x2, 12):
        draw.rectangle([sx, y1, sx + 7, y2], fill=(245, 89 + tag_color_offset, 89))
    return im


def _make_reward_banner_frame(w: int = 1280, h: int = 720) -> Image.Image:
    """Create a frame containing white outlined text in REWARD_BOX."""
    im = _make_blank_frame(w, h)
    draw = ImageDraw.Draw(im)
    x1, y1 = int(w * 0.40), int(h * 0.375)
    x2, y2 = int(w * 0.60), int(h * 0.418)
    draw.rectangle([x1 - 5, y1 - 5, x2 + 5, y2 + 5], fill=(12, 12, 12))
    for sx in range(x1, x2, 12):
        draw.rectangle([sx, y1, sx + 7, y2], fill=(252, 252, 252))
    return im


class _FakeController:
    def __init__(self) -> None:
        self.holds: int = 0
        self.fast_clicks: int = 0
        self.released: int = 0

    def hold_mouse(self, x: int, y: int, duration_ms: int, button: str = "left", stop_event: Any = None) -> bool:
        if stop_event is not None and stop_event.is_set():
            return False
        self.holds += 1
        return True

    def fast_click(
        self,
        x: int,
        y: int,
        count: int = 10,
        interval_ms: int = 20,
        stop_event: Any = None,
    ) -> bool:
        if stop_event is not None and stop_event.is_set():
            return False
        self.fast_clicks += 1
        return True

    def press_key(self, key: str, stop_event: Any = None) -> bool:
        return True

    def release_all(self, keys: Any = None) -> None:
        self.released += 1


# ---------------------------------------------------------------------------
# Unit tests: Banner & Item detectors
# ---------------------------------------------------------------------------


def test_error_banner_classification_and_visual_detection() -> None:
    assert FishingBannerDetector.classify_error_text("It got away...") == FishingBannerDetector.KIND_GOT_AWAY
    assert FishingBannerDetector.classify_error_text("it got away") == FishingBannerDetector.KIND_GOT_AWAY
    assert FishingBannerDetector.classify_error_text("Cast into the water!") == FishingBannerDetector.KIND_CAST_WATER
    assert FishingBannerDetector.classify_error_text("cast into water") == FishingBannerDetector.KIND_CAST_WATER
    assert FishingBannerDetector.classify_error_text("Click Fast!") is None
    assert FishingBannerDetector.classify_error_text("") is None

    blank = _make_blank_frame()
    assert FishingBannerDetector.has_error_banner(blank)[0] is False
    assert FishingBannerDetector.detect_error_banner(blank, ocr_fn=lambda _img: "Cast into the water!") == (None, "")

    err_img = _make_error_banner_frame()
    assert FishingBannerDetector.has_error_banner(err_img)[0] is True
    assert FishingBannerDetector.detect_error_banner(err_img, ocr_fn=lambda _img: "Cast into the water!") == (
        FishingBannerDetector.KIND_CAST_WATER,
        "Cast into the water!",
    )
    assert FishingBannerDetector.detect_error_banner(err_img, ocr_fn=lambda _img: "It got away...") == (
        FishingBannerDetector.KIND_GOT_AWAY,
        "It got away...",
    )


def test_item_detector_parsing_and_filtering() -> None:
    c1 = FishingItemDetector.parse_item_text("8x Void Pearl")
    assert c1 == CaughtItem(raw_text="8x Void Pearl", item_name="Void Pearl", quantity=8)
    assert c1.display_text == "8x Void Pearl"

    c2 = FishingItemDetector.parse_item_text("8X void pearl")
    assert c2 is not None
    assert c2.item_name == "Void Pearl"
    assert c2.quantity == 8

    c3 = FishingItemDetector.parse_item_text("x3 Golden Coral")
    assert c3 is not None
    assert c3.item_name == "Golden Coral"
    assert c3.quantity == 3

    c4 = FishingItemDetector.parse_item_text("Mystic Starfish x2")
    assert c4 is not None
    assert c4.item_name == "Mystic Starfish"
    assert c4.quantity == 2

    c5 = FishingItemDetector.parse_item_text("Void Pearl")
    assert c5 is not None
    assert c5.item_name == "Void Pearl"
    assert c5.quantity == 1

    # Non-item HUD text must be ignored
    for bad in ("Hold to Cast", "Click Fast!", "Tap Fast!", "It got away...", "Cast into the water!", "Shop", "x"):
        assert FishingItemDetector.parse_item_text(bad) is None

    blank = _make_blank_frame()
    assert FishingItemDetector.has_reward_banner(blank)[0] is False
    assert FishingItemDetector.detect_caught_item(blank, ocr_fn=lambda _img: "8x Void Pearl") is None

    rew_img = _make_reward_banner_frame()
    assert FishingItemDetector.has_reward_banner(rew_img)[0] is True
    got = FishingItemDetector.detect_caught_item(rew_img, ocr_fn=lambda _img: "8x Void Pearl")
    assert got is not None
    assert got.item_name == "Void Pearl"
    assert got.quantity == 8


# ---------------------------------------------------------------------------
# End-to-end FarmEngine fishing state machine tests
# ---------------------------------------------------------------------------


def _run_scripted_fishing(
    monkeypatch: pytest.MonkeyPatch,
    script: list[tuple[Image.Image, str]],
    *,
    stop_after_loops: int | None = None,
) -> tuple[FarmEngine, _FakeController, list[EngineStatus], list[str]]:
    """Run FarmEngine._run_fishing_loop over a scripted sequence of (frame, ocr_text)."""
    ctrl = _FakeController()
    statuses: list[EngineStatus] = []
    logs: list[str] = []

    idx = {"i": 0}
    last_ocr = {"text": ""}

    def fake_ocr(_img: Image.Image) -> str:
        return last_ocr["text"]

    engine = FarmEngine(
        controller=ctrl,  # type: ignore[arg-type]
        on_log=logs.append,
        on_status=statuses.append,
        ocr_fn=fake_ocr,
    )
    monkeypatch.setattr(FishingTask, "FISHING_POST_REEL_SCAN_SEC", 0.35)
    monkeypatch.setattr(FishingTask, "FISHING_BANNER_CLEAR_MAX_SEC", 0.25)

    def fake_capture(_sct: Any, _settings: Any) -> Image.Image:
        i = idx["i"]
        if stop_after_loops is not None and engine.get_feature_stats("fishing").get("casts", 0) > stop_after_loops:
            engine._stop_event.set()
            return _make_blank_frame()
        if i >= len(script):
            engine._stop_event.set()
            return _make_blank_frame()
        frame, txt = script[i]
        idx["i"] = i + 1
        last_ocr["text"] = txt
        return frame

    monkeypatch.setattr(engine, "_capture_pil_frame", fake_capture)
    monkeypatch.setattr("rbx_manager.features.fishing.task.resolve_scan_rect", lambda _t: (None, "test"))
    monkeypatch.setattr("rbx_manager.features.fishing.task.is_roblox_focused", lambda: True)

    fish_cfg = FishingConfig(
        hold_seconds=0.05,
        wait_timeout_seconds=1.5,
        click_count=5,
        click_interval_ms=5,
        cooldown_seconds=0.0,
        keep_clicking_while_visible=False,
    )
    settings = AppSettings(only_when_roblox_focused=False, anti_afk_enabled=False)
    engine.start(
        {"fishing": fish_cfg},
        None,
        settings,
        active_task="fishing",
    )
    assert engine._thread is not None
    engine._thread.join(timeout=6.0)
    assert not engine._thread.is_alive()
    return engine, ctrl, statuses, logs


def test_fishing_stops_after_three_consecutive_cast_into_water(monkeypatch: pytest.MonkeyPatch) -> None:
    err = _make_error_banner_frame()
    blank = _make_blank_frame()
    # 3 loops, each seeing 'Cast into the water!' then banner clearing before next cast
    script = [
        (err, "Cast into the water!"),
        (blank, ""),
        (err, "Cast into the water!"),
        (blank, ""),
        (err, "Cast into the water!"),
        (blank, ""),
        (err, "Cast into the water!"),  # Should never be reached (stopped at 3)
    ]
    engine, ctrl, statuses, logs = _run_scripted_fishing(monkeypatch, script)

    fi_stats = engine.get_feature_stats("fishing")
    assert fi_stats["casts"] == 3
    assert fi_stats["catches"] == 0
    assert "3x" in fi_stats["last_stop_reason"]
    assert ctrl.holds == 3
    assert ctrl.fast_clicks == 0
    assert statuses[-1].running is False
    assert "Cast into the water" in statuses[-1].feature_stats["last_stop_reason"]
    assert any("Auto-stopped" in line for line in logs)


def test_fishing_restarts_on_got_away_and_cast_water_without_counting_catch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    err = _make_error_banner_frame()
    cf = _make_click_fast_frame()
    rew = _make_reward_banner_frame()
    blank = _make_blank_frame()

    script = [
        # Loop 1: Cast into water (1/3) -> restart, NOT a catch
        (err, "Cast into the water!"),
        (blank, ""),
        # Loop 2: Cast into water (2/3) -> restart, NOT a catch
        (err, "Cast into the water!"),
        (blank, ""),
        # Loop 3: It got away -> resets water streak to 0, restart, NOT a catch
        (err, "It got away..."),
        (blank, ""),
        # Loop 4: Cast into water (1/3 again, NOT 3/3!) -> restart, NOT a catch
        (err, "Cast into the water!"),
        (blank, ""),
        # Loop 5: Click Fast! -> Caught 8x Void Pearl!
        (cf, ""),
        (rew, "8x Void Pearl"),
        # Loop 6: Click Fast! -> Caught 4x Void Pearl! (accumulates to 12)
        (cf, ""),
        (rew, "4x Void Pearl"),
    ]
    engine, ctrl, statuses, _logs = _run_scripted_fishing(monkeypatch, script, stop_after_loops=6)

    fi_stats = engine.get_feature_stats("fishing")
    assert fi_stats["catches"] == 2
    assert fi_stats["last_stop_reason"] == ""
    assert fi_stats["items_total"] == {"Void Pearl": 12}
    assert fi_stats["last_item"] == "4x Void Pearl"
    assert len(fi_stats["history"]) == 2
    assert (fi_stats["history"][0]["item"], fi_stats["history"][0]["qty"]) == ("Void Pearl", 8)
    assert (fi_stats["history"][1]["item"], fi_stats["history"][1]["qty"]) == ("Void Pearl", 4)
    assert ctrl.fast_clicks == 2
    assert statuses[-1].feature_stats["items_total"] == {"Void Pearl": 12}
    assert len(statuses[-1].feature_stats["history"]) == 2
    assert statuses[-1].feature_stats["last_item"] == "4x Void Pearl"


def test_fishing_got_away_after_click_fast_is_not_a_catch(monkeypatch: pytest.MonkeyPatch) -> None:
    cf = _make_click_fast_frame()
    err = _make_error_banner_frame()
    blank = _make_blank_frame()

    script = [
        # Loop 1: Click Fast! burst happens, but fish still gets away right after
        (cf, ""),
        (err, "It got away..."),
        (blank, ""),
    ]
    engine, ctrl, _statuses, _logs = _run_scripted_fishing(monkeypatch, script, stop_after_loops=1)

    fi_stats = engine.get_feature_stats("fishing")
    assert ctrl.fast_clicks == 1
    assert fi_stats["catches"] == 0
    assert fi_stats["items_total"] == {}


def test_fishing_history_capped_with_exact_totals_and_preserved_ts(tmp_path: Path) -> None:
    stats_file = tmp_path / "farm_stats.json"
    store = FarmStatsStore(path=stats_file)

    seed = FishingStats(
        catches=1,
        items_total={"Old Fish": 1},
        history=[CatchRecord(ts="2026-12-20 10:00:00", time="10:00:00", item="Old Fish", qty=1)],
    )
    stats_file.write_text(
        json.dumps({"version": 1, "features": {"fishing": seed.to_dict()}}),
        encoding="utf-8",
    )
    loaded = store.load()
    existing = FishingStats.from_dict(loaded.feature_section("fishing"))

    hist_in = [("10:00:00", "Old Fish", 1)] + [
        (f"11:{(i // 60) % 60:02d}:{i % 60:02d}", "Void Pearl", 2) for i in range(520)
    ]
    merged = merge_history(existing.history, hist_in)
    updated = FishingStats(
        casts=521,
        catches=521,
        items_total={"Old Fish": 1, "Void Pearl": 1040},
        history=merged,
        last_item="2x Void Pearl",
    )
    store.sync_from_engine_status(
        EngineStatus(running=True, state_label="CAUGHT 2x Void Pearl", task_mode="fishing", feature_stats=updated.to_dict()),
        persist=True,
    )

    reloaded = FishingStats.from_dict(FarmStatsStore(path=stats_file).load().feature_section("fishing"))
    assert len(reloaded.history) == MAX_FISHING_HISTORY
    assert reloaded.items_total == {"Old Fish": 1, "Void Pearl": 1040}
    assert reloaded.catches == 521

    # Original full timestamp preserved when entry stays within the 500 window
    preserved = merge_history(
        existing.history,
        [("10:00:00", "Old Fish", 1), ("23:00:01", "Gem", 5)],
    )
    assert preserved[0].ts == "2026-12-20 10:00:00"
    assert preserved[1].item == "Gem"
