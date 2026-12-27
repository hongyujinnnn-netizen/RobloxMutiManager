"""Unit tests for the Treadmill (TAB-only Anti-AFK) farm feature."""

from __future__ import annotations

import json
from pathlib import Path
import threading
import time
from typing import Any

import pytest

from rbx_manager.farm.base import FarmFeature, TaskContext
from rbx_manager.farm.engine import EngineStatus
from rbx_manager.farm.stats import FarmStatsStore
from rbx_manager.features import registry
from rbx_manager.features.treadmill import FEATURE as TREADMILL
from rbx_manager.features.treadmill.config import (
    TREADMILL_KEY,
    TREADMILL_MAX_INTERVAL_SEC,
    TREADMILL_MIN_INTERVAL_SEC,
    TREADMILL_PRESETS,
    TreadmillConfig,
)
from rbx_manager.features.treadmill.task import TreadmillTask, format_countdown
from rbx_manager.models import AppSettings
from rbx_manager.storage import profiles


class _FakeController:
    def __init__(self) -> None:
        self.pressed: list[str] = []
        self.released_all_calls: list[tuple[str, ...]] = []

    def press_key(
        self,
        key: str,
        tap_duration: float = 0.06,
        stop_event: threading.Event | None = None,
    ) -> bool:
        del tap_duration
        if stop_event is not None and stop_event.is_set():
            return False
        self.pressed.append(str(key).strip().lower())
        return True

    def release_all(self, extra_keys: Any = ()) -> None:
        self.released_all_calls.append(tuple(extra_keys))


def test_treadmill_is_first_in_registry_and_implements_contract() -> None:
    feats = registry.get_features()
    assert isinstance(TREADMILL, FarmFeature)
    assert feats[0].id == "treadmill"
    assert feats[0].label == "Treadmill"
    assert registry.get_default_feature().id == "treadmill"
    labels = [f.label for f in feats]
    assert labels[:3] == ["Treadmill", "Switch Hit", "Fishing"]


def test_treadmill_config_defaults_clamping_and_roundtrip() -> None:
    cfg = TreadmillConfig()
    assert cfg.interval_sec == 300
    assert cfg.double_tap_tab is True
    assert cfg.tap_on_start is False
    assert cfg.preset_name() == "5m"

    for name, sec in TREADMILL_PRESETS.items():
        assert TreadmillConfig(interval_sec=sec).preset_name() == name
    assert TreadmillConfig(interval_sec=240).preset_name() == "Custom"

    # Clamping and ignoring unknown keys
    low = TreadmillConfig.from_dict({"interval_sec": 5, "unknown_field": "ignored"})
    assert low.interval_sec == TREADMILL_MIN_INTERVAL_SEC

    high = TreadmillConfig.from_dict({"interval_sec": 99999})
    assert high.interval_sec == TREADMILL_MAX_INTERVAL_SEC

    bad = TreadmillConfig.from_dict({"interval_sec": "not-a-number", "double_tap_tab": False, "tap_on_start": True})
    assert bad.interval_sec == 300
    assert bad.double_tap_tab is False
    assert bad.tap_on_start is True

    rt = TreadmillConfig.from_dict(bad.to_dict())
    assert rt == bad
    assert format_countdown(305) == "05:05"
    assert format_countdown(-5) == "00:00"


def test_treadmill_task_double_tap_sends_only_tab_and_never_space(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "rbx_manager.features.treadmill.task.is_roblox_focused", lambda: True
    )

    ctrl = _FakeController()
    stop_event = threading.Event()
    input_paused = threading.Event()
    statuses: list[tuple[bool, str, dict[str, Any], dict[str, Any], bool | None]] = []
    logs: list[str] = []

    cfg = TreadmillConfig(interval_sec=300, double_tap_tab=True, tap_on_start=True)
    settings = AppSettings(
        only_when_roblox_focused=True,
        anti_afk_enabled=True,
        anti_afk_key="space",
    )

    def _emit_status(
        running: bool,
        label: str,
        hps: float = 0.0,
        *,
        feature_stats: dict[str, Any] | None = None,
        feature_live: dict[str, Any] | None = None,
        stats_milestone: bool | None = None,
    ) -> None:
        del hps
        statuses.append((running, label, dict(feature_stats or {}), dict(feature_live or {}), stats_milestone))
        if stats_milestone:
            stop_event.set()

    ctx = TaskContext(
        controller=ctrl,
        stop_event=stop_event,
        input_paused=input_paused,
        lock=threading.RLock(),
        emit_status=_emit_status,
        log=logs.append,
        stats={},
        get_settings=lambda: settings,
        get_config=lambda: cfg,
    )

    task = TreadmillTask(ctx)
    task.DOUBLE_TAP_GAP_SEC = 0.01
    task.TAP_DURATION_SEC = 0.01
    task.run(stop_event)

    assert ctrl.pressed == [TREADMILL_KEY, TREADMILL_KEY]
    assert "space" not in ctrl.pressed
    assert (TREADMILL_KEY,) in ctrl.released_all_calls
    milestones = [s for s in statuses if s[4] is True]
    assert len(milestones) == 1
    assert milestones[0][2]["pulses"] == 1
    assert milestones[0][2]["last_pulse_at"]
    assert statuses[-1][0] is False
    assert statuses[-1][1] == "Stopped"
    assert any("[TAB x2]" in m for m in logs)


def test_treadmill_task_single_tap_and_focus_gating(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    focused = {"value": False}
    monkeypatch.setattr(
        "rbx_manager.features.treadmill.task.is_roblox_focused",
        lambda: focused["value"],
    )

    ctrl = _FakeController()
    stop_event = threading.Event()
    input_paused = threading.Event()
    seen_waiting = threading.Event()
    statuses: list[tuple[bool, str, dict[str, Any], bool | None]] = []

    cfg = TreadmillConfig(interval_sec=300, double_tap_tab=False, tap_on_start=True)
    settings = AppSettings(only_when_roblox_focused=True)

    def _emit_status(
        running: bool,
        label: str,
        hps: float = 0.0,
        *,
        feature_stats: dict[str, Any] | None = None,
        feature_live: dict[str, Any] | None = None,
        stats_milestone: bool | None = None,
    ) -> None:
        del hps, feature_live
        statuses.append((running, label, dict(feature_stats or {}), stats_milestone))
        if label == "Waiting for Roblox focus":
            seen_waiting.set()
        if stats_milestone:
            stop_event.set()

    ctx = TaskContext(
        controller=ctrl,
        stop_event=stop_event,
        input_paused=input_paused,
        lock=threading.RLock(),
        emit_status=_emit_status,
        log=lambda _m: None,
        stats={"pulses": 4, "last_pulse_at": "12:00:00"},
        get_settings=lambda: settings,
        get_config=lambda: cfg,
    )

    task = TreadmillTask(ctx)
    task.FOCUS_WAIT_SLICE_SEC = 0.02
    task.LOOP_SLICE_SEC = 0.02

    th = threading.Thread(target=task.run, args=(stop_event,), daemon=True)
    th.start()

    assert seen_waiting.wait(timeout=1.5), "Expected task to enter focus wait state"
    assert ctrl.pressed == []

    # Grant Roblox focus -> single TAB fires and increments hydrated pulse count 4 -> 5
    focused["value"] = True
    th.join(timeout=2.0)
    assert not th.is_alive()
    assert ctrl.pressed == [TREADMILL_KEY]
    milestones = [s for s in statuses if s[3] is True]
    assert milestones[-1][2]["pulses"] == 5


def test_treadmill_task_respects_input_paused_and_reset_stats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "rbx_manager.features.treadmill.task.is_roblox_focused", lambda: True
    )

    ctrl = _FakeController()
    stop_event = threading.Event()
    input_paused = threading.Event()
    input_paused.set()

    cfg = TreadmillConfig(interval_sec=300, double_tap_tab=False, tap_on_start=True)
    ctx = TaskContext(
        controller=ctrl,
        stop_event=stop_event,
        input_paused=input_paused,
        lock=threading.RLock(),
        emit_status=lambda *_a, **_kw: None,
        log=lambda _m: None,
        stats={"pulses": 10, "last_pulse_at": "01:02:03"},
        get_settings=lambda: AppSettings(only_when_roblox_focused=True),
        get_config=lambda: cfg,
    )

    task = TreadmillTask(ctx)
    task.reset_stats()
    assert task._stats_dict() == {"pulses": 0, "last_pulse_at": ""}

    th = threading.Thread(target=task.run, args=(stop_event,), daemon=True)
    th.start()
    time.sleep(0.12)
    stop_event.set()
    th.join(timeout=1.5)
    assert ctrl.pressed == []


def test_treadmill_profile_and_stats_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(profiles, "get_profiles_dir", lambda: tmp_path)

    cfg = TreadmillConfig(interval_sec=600, double_tap_tab=False, tap_on_start=True)
    profiles.save_profile(
        "tm_test",
        profiles.create_default_screen_rule(),
        AppSettings(),
        active_task="treadmill",
        feature_configs={"treadmill": cfg},
    )
    active_task, _rule, _settings, loaded_cfgs = profiles.load_profile("tm_test")
    assert active_task == "treadmill"
    assert loaded_cfgs["treadmill"] == cfg

    stats_path = tmp_path / "farm_stats.json"
    store = FarmStatsStore(path=stats_path)
    st = EngineStatus(
        running=True,
        state_label="Active · Next TAB in 05:00",
        task_mode="treadmill",
        feature_stats={"pulses": 7, "last_pulse_at": "20:30:00"},
        feature_live={"next_in_sec": 300, "double_tap_tab": True},
        stats_milestone=True,
    )
    assert store.sync_from_engine_status(st, runtime_delta_sec=120.0, persist=False) is True
    reloaded = FarmStatsStore(path=stats_path).load()
    sec = reloaded.feature_section("treadmill")
    assert sec["pulses"] == 7
    assert sec["last_pulse_at"] == "20:30:00"
    assert sec["runtime_sec"] == 120


def test_treadmill_panel_and_status_group_in_farm_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import customtkinter as ctk
    from rbx_manager.farm.controller import FarmController
    from rbx_manager.ui.views.farm import FarmView

    monkeypatch.setattr(
        "rbx_manager.storage.profiles.get_profiles_dir", lambda: tmp_path / "profiles"
    )
    (tmp_path / "profiles").mkdir(parents=True, exist_ok=True)
    stats_file = tmp_path / "farm_stats.json"
    stats_file.write_text(
        json.dumps(
            {
                "version": 1,
                "features": {
                    "treadmill": {
                        "runtime_sec": 615,
                        "pulses": 12,
                        "last_pulse_at": "20:40:00",
                        "last_state": "Stopped",
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    class _DummyStorage:
        accounts: list = []

    class _DummyApp:
        font = "Segoe UI"
        storage = _DummyStorage()
        _pids_lock = threading.Lock()
        pids: dict = {}

        def show_toast(self, *_args, **_kwargs) -> None:
            pass

    root = ctk.CTk()
    root.withdraw()
    ctrl = FarmController(lambda *_a: None, enable_hotkeys=False, stats_path=stats_file)
    try:
        view = FarmView(root, _DummyApp(), ctrl)
        root.update_idletasks()

        # Treadmill is first in segmented bar and default selected
        assert view._active_task_value() == "treadmill"
        assert view.task_seg_var.get() == "Treadmill"
        assert view._st_reset_btn.cget("text") == "Reset Treadmill"

        tm_grp = view._feature_status_groups["treadmill"]
        assert tm_grp.pulses_lbl.cget("text") == "12"
        assert tm_grp.last_pulse_lbl.cget("text") == "20:40:00"
        assert tm_grp.key_lbl.cget("text") == "TAB ×2"
        assert view._st_runtime_lbl.cget("text") == "00:10:15"

        # Panel preset & toggle updates config cleanly
        tm_panel = view._feature_panels["treadmill"]
        tm_panel._tm_on_preset_selected("10m")
        assert ctrl.get_feature_config("treadmill").interval_sec == 600
        tm_panel._tm_double_tap_var.set(False)
        tm_panel._tm_on_double_tap_changed()
        assert ctrl.get_feature_config("treadmill").double_tap_tab is False
    finally:
        ctrl.shutdown()
        try:
            root.destroy()
        except Exception:
            pass
