"""Tests for Farm Live Status JSON persistence, engine hydration, controller & UI."""

from __future__ import annotations

import json
from pathlib import Path
import time

import pytest

from rbx_manager.farm.engine import EngineStatus, FarmEngine
from rbx_manager.farm.stats import (
    FarmStatsData,
    FarmStatsStore,
)
from rbx_manager.farm.controller import FarmController
from rbx_manager.features.switch_hit.stats import SwitchHitStats


def test_store_roundtrip_and_atomic_write(tmp_path: Path) -> None:
    stats_file = tmp_path / "farm_stats.json"
    store = FarmStatsStore(path=stats_file)

    # First load on missing file returns zeroed defaults
    initial = store.load()
    assert SwitchHitStats.from_dict(initial.feature_section("switch_hit")).swings == 0
    assert initial.feature_section("fishing").get("catches", 0) == 0
    assert initial.feature_section("auto_mine").get("ores_mined", 0) == 0
    assert not stats_file.exists()

    # Sync milestone updates across all three tasks
    st_sh = EngineStatus(
        running=True,
        state_label="Slot 1 · HUNT",
        task_mode="switch_hit",
        feature_stats={
            "swings": 250,
            "loops": 25,
            "last_hits_per_sec": 4.5,
            "kills": 3,
            "ttk_sum_sec": 18.0,
            "ttk_count": 3,
        },
        feature_live={"active_slot": "1", "hits_per_sec": 4.5},
        stats_milestone=True,
    )
    assert store.sync_from_engine_status(st_sh, runtime_delta_sec=12.4, persist=False) is True
    assert stats_file.is_file()
    assert not stats_file.with_suffix(".json.tmp").exists()

    st_fi = EngineStatus(
        running=True,
        state_label="CAUGHT 8x Void Pearl",
        task_mode="fishing",
        feature_stats={
            "casts": 10,
            "catches": 8,
            "items_total": {"Void Pearl": 24, "Gold Fish": 3},
            "history": [
                {"ts": "2026-12-24 22:01:00", "time": "22:01:00", "item": "Gold Fish", "qty": 3},
                {"ts": "2026-12-24 22:05:12", "time": "22:05:12", "item": "Void Pearl", "qty": 8},
            ],
            "last_item": "8x Void Pearl",
        },
    )
    assert store.sync_from_engine_status(st_fi, runtime_delta_sec=30.0, persist=False) is True

    st_am = EngineStatus(
        running=True,
        state_label="Mining ore",
        task_mode="auto_mine",
        feature_stats={"ores_mined": 14},
    )
    assert store.sync_from_engine_status(st_am, runtime_delta_sec=45.0, persist=False) is True

    # Reload from disk into a brand-new store instance
    reloaded_store = FarmStatsStore(path=stats_file)
    data = reloaded_store.load()
    sh_data = SwitchHitStats.from_dict(data.feature_section("switch_hit"))
    assert sh_data.runtime_sec == 12
    assert sh_data.swings == 250
    assert sh_data.loops == 25
    assert sh_data.kills == 3
    assert sh_data.avg_ttk == pytest.approx(6.0)

    fi_sec = data.feature_section("fishing")
    assert fi_sec["runtime_sec"] == 30
    assert fi_sec["casts"] == 10
    assert fi_sec["catches"] == 8
    assert fi_sec["items_total"] == {"Void Pearl": 24, "Gold Fish": 3}
    assert len(fi_sec["history"]) == 2
    assert fi_sec["history"][-1]["item"] == "Void Pearl"
    assert fi_sec["history"][-1]["qty"] == 8

    assert data.feature_section("auto_mine")["runtime_sec"] == 45
    assert data.feature_section("auto_mine")["ores_mined"] == 14


def test_corrupt_json_recovery(tmp_path: Path) -> None:
    stats_file = tmp_path / "farm_stats.json"
    stats_file.write_text("{broken json!!!", encoding="utf-8")

    store = FarmStatsStore(path=stats_file)
    data = store.load()
    assert SwitchHitStats.from_dict(data.feature_section("switch_hit")).swings == 0
    assert data.feature_section("fishing").get("catches", 0) == 0
    assert stats_file.with_suffix(".json.bak").is_file()
    # Rewritten file is now valid JSON
    parsed = json.loads(stats_file.read_text(encoding="utf-8"))
    assert parsed["version"] == 1


def test_engine_hydration_and_scoped_reset(tmp_path: Path) -> None:
    stats_file = tmp_path / "farm_stats.json"
    store = FarmStatsStore(path=stats_file)
    store.sync_from_engine_status(
        EngineStatus(
            running=False,
            state_label="Stopped",
            task_mode="switch_hit",
            feature_stats={
                "swings": 900,
                "loops": 90,
                "kills": 4,
                "ttk_sum_sec": 32.0,
                "ttk_count": 4,
            },
        ),
        persist=True,
    )
    store.sync_from_engine_status(
        EngineStatus(
            running=False,
            state_label="Stopped",
            task_mode="fishing",
            feature_stats={
                "casts": 20,
                "catches": 15,
                "items_total": {"Void Pearl": 40},
                "history": [{"ts": "2026-12-24 12:00:00", "time": "12:00:00", "item": "Void Pearl", "qty": 4}],
            },
        ),
        persist=True,
    )
    store.sync_from_engine_status(
        EngineStatus(running=False, state_label="Stopped", task_mode="auto_mine", feature_stats={"ores_mined": 19}),
        persist=True,
    )

    engine = FarmEngine()
    engine.load_stats(store.load())
    sh_loaded = SwitchHitStats.from_dict(engine.get_feature_stats("switch_hit"))
    assert sh_loaded.swings == 900
    assert sh_loaded.loops == 90
    assert sh_loaded.kills == 4
    assert sh_loaded.avg_ttk == pytest.approx(8.0)
    fi_loaded = engine.get_feature_stats("fishing")
    assert fi_loaded["casts"] == 20
    assert fi_loaded["catches"] == 15
    assert fi_loaded["items_total"] == {"Void Pearl": 40}
    assert engine.get_feature_stats("auto_mine")["ores_mined"] == 19

    # Reset only Fishing -> Switch Hit and Auto Mine stay intact
    engine.reset_stats("fishing")
    assert engine.get_feature_stats("fishing").get("casts", 0) == 0
    assert engine.get_feature_stats("fishing").get("catches", 0) == 0
    assert engine.get_feature_stats("fishing").get("items_total", {}) == {}
    sh_after_fi = SwitchHitStats.from_dict(engine.get_feature_stats("switch_hit"))
    assert sh_after_fi.swings == 900
    assert sh_after_fi.kills == 4
    assert engine.get_feature_stats("auto_mine")["ores_mined"] == 19

    # Reset all -> everything zeroed
    engine.reset_stats(None)
    sh_after_all = SwitchHitStats.from_dict(engine.get_feature_stats("switch_hit"))
    assert sh_after_all.swings == 0
    assert sh_after_all.kills == 0
    assert engine.get_feature_stats("auto_mine").get("ores_mined", 0) == 0


def test_controller_persists_and_reloads_across_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("rbx_manager.storage.profiles.get_profiles_dir", lambda: tmp_path / "profiles")
    (tmp_path / "profiles").mkdir(parents=True, exist_ok=True)
    stats_file = tmp_path / "farm_stats.json"
    events: list[tuple] = []

    ctrl1 = FarmController(
        lambda *args: events.append(args),
        enable_hotkeys=False,
        stats_path=stats_file,
    )
    assert ctrl1.available

    # Simulate an active fishing session receiving status updates and stopping
    ctrl1._runtime_last_tick = time.monotonic() - 5.0
    ctrl1.started_at = ctrl1._runtime_last_tick
    ctrl1._running_task_mode = "fishing"

    ctrl1._on_engine_status(
        EngineStatus(
            running=True,
            state_label="CAUGHT 3x Abyssal Coral",
            task_mode="fishing",
            feature_stats={
                "casts": 6,
                "catches": 5,
                "items_total": {"Abyssal Coral": 9},
                "history": [{"ts": "2026-12-24 21:10:00", "time": "21:10:00", "item": "Abyssal Coral", "qty": 3}],
                "last_item": "3x Abyssal Coral",
            },
        )
    )
    ctrl1._on_engine_status(
        EngineStatus(
            running=False,
            state_label="Stopped",
            task_mode="fishing",
            feature_stats={
                "casts": 6,
                "catches": 5,
                "items_total": {"Abyssal Coral": 9},
                "history": [{"ts": "2026-12-24 21:10:00", "time": "21:10:00", "item": "Abyssal Coral", "qty": 3}],
                "last_item": "3x Abyssal Coral",
            },
        )
    )
    ctrl1.shutdown()

    assert stats_file.is_file()

    # Simulate app restart with a brand-new controller pointing to the same JSON file
    ctrl2 = FarmController(
        lambda *args: events.append(args),
        enable_hotkeys=False,
        stats_path=stats_file,
    )
    snap = ctrl2.get_saved_stats(reload_from_disk=True)
    assert snap is not None
    fi_snap = snap.feature_section("fishing")
    assert fi_snap["casts"] == 6
    assert fi_snap["catches"] == 5
    assert fi_snap["items_total"] == {"Abyssal Coral": 9}
    assert fi_snap["runtime_sec"] >= 5
    assert ctrl2._engine is not None
    assert ctrl2._engine.get_feature_stats("fishing")["catches"] == 5
    assert ctrl2._engine.get_feature_stats("fishing")["items_total"] == {"Abyssal Coral": 9}

    # Scoped reset clears only Fishing in JSON, leaving other tasks alone
    ctrl2._stats_store.add_runtime("auto_mine", 90.0, persist=True)
    ctrl2.reset_stats("fishing")
    snap_after = ctrl2.get_saved_stats(reload_from_disk=True)
    assert snap_after is not None
    assert snap_after.feature_section("fishing").get("catches", 0) == 0
    assert snap_after.feature_section("fishing").get("runtime_sec", 0) == 0
    assert snap_after.feature_section("auto_mine")["runtime_sec"] == 90

    ctrl2.shutdown()


def test_farm_view_reads_json_and_renders_recent_and_summary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import customtkinter as ctk
    from rbx_manager.ui.views.farm import FarmView

    monkeypatch.setattr("rbx_manager.storage.profiles.get_profiles_dir", lambda: tmp_path / "profiles")
    (tmp_path / "profiles").mkdir(parents=True, exist_ok=True)
    stats_file = tmp_path / "farm_stats.json"
    seed = {
        "version": 1,
        "updated_at": "2026-12-23T22:55:00",
        "switch_hit": {
            "runtime_sec": 3661,
            "swings": 4200,
            "loops": 420,
            "last_hits_per_sec": 5.5,
            "kills": 12,
            "ttk_sum_sec": 96.0,
            "ttk_count": 12,
            "last_state": "Stopped",
        },
        "fishing": {
            "runtime_sec": 125,
            "casts": 70,
            "catches": 60,
            "last_item": "4x Void Pearl",
            "last_stop_reason": "",
            "items_total": {"Void Pearl": 120, "Golden Carp": 15},
            "history": [
                {
                    "ts": f"2026-12-23 22:00:{i % 60:02d}",
                    "time": f"22:00:{i % 60:02d}",
                    "item": "Void Pearl" if i % 2 == 0 else "Golden Carp",
                    "qty": 2,
                }
                for i in range(60)
            ],
            "last_state": "Stopped",
        },
        "auto_mine": {
            "runtime_sec": 75,
            "ores_mined": 33,
            "last_state": "Stopped",
        },
    }
    stats_file.write_text(json.dumps(seed, indent=2), encoding="utf-8")

    class _DummyStorage:
        accounts: list = []

    class _DummyApp:
        font = "Segoe UI"
        storage = _DummyStorage()
        _pids_lock = __import__("threading").Lock()
        pids: dict = {}

        def show_toast(self, *_args, **_kwargs) -> None:
            pass

    root = ctk.CTk()
    root.withdraw()
    ctrl = FarmController(lambda *_args: None, enable_hotkeys=False, stats_path=stats_file)
    try:
        ctrl.active_task = "switch_hit"
        view = FarmView(root, _DummyApp(), ctrl)
        root.update_idletasks()

        # Switch Hit hydrated directly from farm_stats.json
        sh_grp = view._feature_status_groups["switch_hit"]
        assert sh_grp.swings_lbl.cget("text") == "4,200"
        assert sh_grp.loops_lbl.cget("text") == "420"
        assert sh_grp.kills_lbl.cget("text") == "12  (8.0s)"
        assert view._st_runtime_lbl.cget("text") == "01:01:01"
        assert view._st_reset_btn.cget("text") == "Reset Switch Hit"

        # Switch to Fishing -> reads Fishing runtime, catches, and Recent/Summary (when registered)
        if "fishing" in view._feature_status_groups:
            ctrl.active_task = "fishing"
            view._sync_task_panel()
            root.update_idletasks()
            fi_grp = view._feature_status_groups["fishing"]
            assert view._st_runtime_lbl.cget("text") == "00:02:05"
            assert fi_grp.casts_lbl.cget("text") == "70"
            assert fi_grp.catches_lbl.cget("text") == "60  (86%)"
            assert view._st_reset_btn.cget("text") == "Reset Fishing"
            # Recent caps to 50 rows + 1 "Showing latest 50..." footer label = 51 children
            assert len(fi_grp.items_scroll.winfo_children()) == 51

            # Toggle to Summary -> renders 2 aggregated item rows sorted by qty desc
            fi_grp.view_var.set("Summary")
            fi_grp.on_view_changed("Summary")
            root.update_idletasks()
            assert fi_grp.items_total_lbl.cget("text") == "2 items"
            assert len(fi_grp.items_scroll.winfo_children()) == 2

            # Reset Fishing only -> Auto Mine & Switch Hit remain intact in JSON
            view._on_reset_stats()
            root.update_idletasks()
            assert fi_grp.casts_lbl.cget("text") == "0"
            assert view._st_runtime_lbl.cget("text") == "00:00:00"

        # Switch to Auto Mine -> saved stats still intact (when registered)
        if "auto_mine" in view._feature_status_groups:
            ctrl.active_task = "auto_mine"
            view._sync_task_panel()
            root.update_idletasks()
            am_grp = view._feature_status_groups["auto_mine"]
            assert am_grp.ores_mined_lbl.cget("text") == "33"
            assert view._st_runtime_lbl.cget("text") == "00:01:15"

        # Reset All clears everything
        view._on_reset_all_stats()
        root.update_idletasks()
        if "auto_mine" in view._feature_status_groups:
            assert view._feature_status_groups["auto_mine"].ores_mined_lbl.cget("text") == "0"
        assert sh_grp.swings_lbl.cget("text") == "0"
        persisted = json.loads(stats_file.read_text(encoding="utf-8"))
        assert persisted["features"].get("switch_hit", {}).get("swings", 0) == 0
        assert persisted["features"].get("fishing", {}).get("catches", 0) == 0
        assert persisted["features"].get("auto_mine", {}).get("ores_mined", 0) == 0
    finally:
        ctrl.shutdown()
        try:
            root.destroy()
        except Exception:
            pass
