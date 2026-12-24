"""Tests for Farm Live Status JSON persistence, engine hydration, controller & UI."""

from __future__ import annotations

import json
from pathlib import Path
import time

import pytest

from core.engine import EngineStatus, FarmEngine
from core.farm_stats import (
    CatchRecord,
    FarmStatsData,
    FarmStatsStore,
    MAX_FISHING_HISTORY,
)
from core.models import TaskMode
from farm_controller import FarmController


def test_store_roundtrip_and_atomic_write(tmp_path: Path) -> None:
    stats_file = tmp_path / "farm_stats.json"
    store = FarmStatsStore(path=stats_file)

    # First load on missing file returns zeroed defaults
    initial = store.load()
    assert initial.switch_hit.swings == 0
    assert initial.fishing.catches == 0
    assert initial.feature_section("auto_mine").get("ores_mined", 0) == 0
    assert not stats_file.exists()

    # Sync milestone updates across all three tasks
    st_sh = EngineStatus(
        running=True,
        state_label="Slot 1 · HUNT",
        task_mode=TaskMode.SWITCH_HIT,
        total_swings=250,
        total_loops=25,
        hits_per_sec=4.5,
        kills=3,
        avg_ttk=6.0,
        ttk_sum_sec=18.0,
        ttk_count=3,
    )
    assert store.sync_from_engine_status(st_sh, runtime_delta_sec=12.4, persist=False) is True
    assert stats_file.is_file()
    assert not stats_file.with_suffix(".json.tmp").exists()

    st_fi = EngineStatus(
        running=True,
        state_label="CAUGHT 8x Void Pearl",
        task_mode=TaskMode.FISHING,
        total_swings=250,
        total_loops=25,
        kills=3,
        ttk_sum_sec=18.0,
        ttk_count=3,
        fishing_loops=10,
        fishing_catches=8,
        fishing_items={"Void Pearl": 24, "Gold Fish": 3},
        fishing_item_history=[
            ("22:01:00", "Gold Fish", 3),
            ("22:05:12", "Void Pearl", 8),
        ],
        fishing_last_item="8x Void Pearl",
    )
    assert store.sync_from_engine_status(st_fi, runtime_delta_sec=30.0, persist=False) is True

    st_am = EngineStatus(
        running=True,
        state_label="Mining ore",
        task_mode="auto_mine",
        total_swings=250,
        total_loops=25,
        kills=3,
        ttk_sum_sec=18.0,
        ttk_count=3,
        fishing_loops=10,
        fishing_catches=8,
        fishing_items={"Void Pearl": 24, "Gold Fish": 3},
        fishing_item_history=[
            ("22:01:00", "Gold Fish", 3),
            ("22:05:12", "Void Pearl", 8),
        ],
        feature_stats={"ores_mined": 14},
    )
    assert store.sync_from_engine_status(st_am, runtime_delta_sec=45.0, persist=False) is True

    # Reload from disk into a brand-new store instance
    reloaded_store = FarmStatsStore(path=stats_file)
    data = reloaded_store.load()
    assert data.switch_hit.runtime_sec == 12
    assert data.switch_hit.swings == 250
    assert data.switch_hit.loops == 25
    assert data.switch_hit.kills == 3
    assert data.switch_hit.avg_ttk == pytest.approx(6.0)

    assert data.fishing.runtime_sec == 30
    assert data.fishing.casts == 10
    assert data.fishing.catches == 8
    assert data.fishing.items_total == {"Void Pearl": 24, "Gold Fish": 3}
    assert len(data.fishing.history) == 2
    assert data.fishing.history[-1].item == "Void Pearl"
    assert data.fishing.history[-1].qty == 8

    assert data.feature_section("auto_mine")["runtime_sec"] == 45
    assert data.feature_section("auto_mine")["ores_mined"] == 14


def test_corrupt_json_recovery(tmp_path: Path) -> None:
    stats_file = tmp_path / "farm_stats.json"
    stats_file.write_text("{broken json!!!", encoding="utf-8")

    store = FarmStatsStore(path=stats_file)
    data = store.load()
    assert data.switch_hit.swings == 0
    assert data.fishing.catches == 0
    assert stats_file.with_suffix(".json.bak").is_file()
    # Rewritten file is now valid JSON
    parsed = json.loads(stats_file.read_text(encoding="utf-8"))
    assert parsed["version"] == 1


def test_fishing_history_capped_with_exact_totals_and_preserved_ts(tmp_path: Path) -> None:
    stats_file = tmp_path / "farm_stats.json"
    store = FarmStatsStore(path=stats_file)

    # Pre-seed an entry with a past date timestamp
    raw_seed = FarmStatsData()
    raw_seed.fishing.history.append(
        CatchRecord(ts="2026-12-20 10:00:00", time="10:00:00", item="Old Fish", qty=1)
    )
    raw_seed.fishing.items_total = {"Old Fish": 1}
    raw_seed.fishing.catches = 1
    stats_file.write_text(json.dumps(raw_seed.to_dict()), encoding="utf-8")
    store.load()

    # Sync keeping old entry plus adding 520 new catches
    hist = [("10:00:00", "Old Fish", 1)] + [
        (f"11:{(i // 60) % 60:02d}:{i % 60:02d}", "Void Pearl", 2) for i in range(520)
    ]
    st = EngineStatus(
        running=True,
        state_label="CAUGHT 2x Void Pearl",
        task_mode=TaskMode.FISHING,
        fishing_loops=521,
        fishing_catches=521,
        fishing_items={"Old Fish": 1, "Void Pearl": 1040},
        fishing_item_history=hist,
        fishing_last_item="2x Void Pearl",
    )
    store.sync_from_engine_status(st, persist=True)

    reloaded = FarmStatsStore(path=stats_file).load()
    assert len(reloaded.fishing.history) == MAX_FISHING_HISTORY
    assert reloaded.fishing.items_total == {"Old Fish": 1, "Void Pearl": 1040}
    assert reloaded.fishing.catches == 521

    # Also verify original ts is preserved when entry stays within the 500 window
    stats_file2 = tmp_path / "farm_stats_preserve.json"
    stats_file2.write_text(json.dumps(raw_seed.to_dict()), encoding="utf-8")
    store2 = FarmStatsStore(path=stats_file2)
    store2.load()
    st2 = EngineStatus(
        running=True,
        state_label="CAUGHT 5x Gem",
        task_mode=TaskMode.FISHING,
        fishing_loops=2,
        fishing_catches=2,
        fishing_items={"Old Fish": 1, "Gem": 5},
        fishing_item_history=[("10:00:00", "Old Fish", 1), ("23:00:01", "Gem", 5)],
    )
    store2.sync_from_engine_status(st2, persist=True)
    reloaded2 = FarmStatsStore(path=stats_file2).load()
    assert reloaded2.fishing.history[0].ts == "2026-12-20 10:00:00"
    assert reloaded2.fishing.history[1].item == "Gem"


def test_engine_hydration_and_scoped_reset(tmp_path: Path) -> None:
    stats_file = tmp_path / "farm_stats.json"
    store = FarmStatsStore(path=stats_file)
    st = EngineStatus(
        running=False,
        state_label="Stopped",
        task_mode=TaskMode.FISHING,
        total_swings=900,
        total_loops=90,
        kills=4,
        ttk_sum_sec=32.0,
        ttk_count=4,
        fishing_loops=20,
        fishing_catches=15,
        fishing_items={"Void Pearl": 40},
        fishing_item_history=[("12:00:00", "Void Pearl", 4)],
    )
    store.sync_from_engine_status(st, persist=True)
    store.sync_from_engine_status(
        EngineStatus(running=False, state_label="Stopped", task_mode="auto_mine", feature_stats={"ores_mined": 19}),
        persist=True,
    )

    engine = FarmEngine()
    engine.load_stats(store.load())
    assert engine._total_swings == 900
    assert engine._total_loops == 90
    assert engine._hunt.kills == 4
    assert engine._hunt.avg_ttk == pytest.approx(8.0)
    assert engine._fishing_loops == 20
    assert engine._fishing_catches == 15
    assert engine._fishing_items == {"Void Pearl": 40}
    assert engine.get_feature_stats("auto_mine")["ores_mined"] == 19

    # Reset only Fishing -> Switch Hit and Auto Mine stay intact
    engine.reset_stats(TaskMode.FISHING)
    assert engine._fishing_loops == 0
    assert engine._fishing_catches == 0
    assert engine._fishing_items == {}
    assert engine._total_swings == 900
    assert engine._hunt.kills == 4
    assert engine.get_feature_stats("auto_mine")["ores_mined"] == 19

    # Reset all -> everything zeroed
    engine.reset_stats(None)
    assert engine._total_swings == 0
    assert engine._hunt.kills == 0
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
    ctrl1._running_task_mode = TaskMode.FISHING

    ctrl1._on_engine_status(
        EngineStatus(
            running=True,
            state_label="CAUGHT 3x Abyssal Coral",
            task_mode=TaskMode.FISHING,
            fishing_loops=6,
            fishing_catches=5,
            fishing_items={"Abyssal Coral": 9},
            fishing_item_history=[("21:10:00", "Abyssal Coral", 3)],
            fishing_last_item="3x Abyssal Coral",
        )
    )
    ctrl1._on_engine_status(
        EngineStatus(
            running=False,
            state_label="Stopped",
            task_mode=TaskMode.FISHING,
            fishing_loops=6,
            fishing_catches=5,
            fishing_items={"Abyssal Coral": 9},
            fishing_item_history=[("21:10:00", "Abyssal Coral", 3)],
            fishing_last_item="3x Abyssal Coral",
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
    assert snap.fishing.casts == 6
    assert snap.fishing.catches == 5
    assert snap.fishing.items_total == {"Abyssal Coral": 9}
    assert snap.fishing.runtime_sec >= 5
    assert ctrl2._engine is not None
    assert ctrl2._engine._fishing_catches == 5
    assert ctrl2._engine._fishing_items == {"Abyssal Coral": 9}

    # Scoped reset clears only Fishing in JSON, leaving other tasks alone
    ctrl2._stats_store.add_runtime("auto_mine", 90.0, persist=True)
    ctrl2.reset_stats("fishing")
    snap_after = ctrl2.get_saved_stats(reload_from_disk=True)
    assert snap_after is not None
    assert snap_after.fishing.catches == 0
    assert snap_after.fishing.runtime_sec == 0
    assert snap_after.feature_section("auto_mine")["runtime_sec"] == 90

    ctrl2.shutdown()


def test_farm_view_reads_json_and_renders_recent_and_summary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import customtkinter as ctk
    from farm_view import FarmView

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
        ctrl.active_task = TaskMode.SWITCH_HIT
        view = FarmView(root, _DummyApp(), ctrl)
        root.update_idletasks()

        # Switch Hit hydrated directly from farm_stats.json
        assert view._st_swings_lbl.cget("text") == "4,200"
        assert view._st_loops_lbl.cget("text") == "420"
        assert view._st_kills_lbl.cget("text") == "12  (8.0s)"
        assert view._st_runtime_lbl.cget("text") == "01:01:01"
        assert view._st_reset_btn.cget("text") == "Reset Switch Hit"

        # Switch to Fishing -> reads Fishing runtime, catches, and Recent/Summary
        ctrl.active_task = TaskMode.FISHING
        view._sync_task_panel()
        root.update_idletasks()
        assert view._st_runtime_lbl.cget("text") == "00:02:05"
        assert view._st_casts_lbl.cget("text") == "70"
        assert view._st_catches_lbl.cget("text") == "60  (86%)"
        assert view._st_reset_btn.cget("text") == "Reset Fishing"
        # Recent caps to 50 rows + 1 "Showing latest 50..." footer label = 51 children
        assert len(view._st_fi_items_scroll.winfo_children()) == 51

        # Toggle to Summary -> renders 2 aggregated item rows sorted by qty desc
        view._st_fi_view_var.set("Summary")
        view._st_on_fi_view_changed("Summary")
        root.update_idletasks()
        assert view._st_fi_items_total_lbl.cget("text") == "2 items"
        assert len(view._st_fi_items_scroll.winfo_children()) == 2

        # Reset Fishing only -> Auto Mine & Switch Hit remain intact in JSON
        view._on_reset_stats()
        root.update_idletasks()
        assert view._st_casts_lbl.cget("text") == "0"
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
        assert view._st_swings_lbl.cget("text") == "0"
        persisted = json.loads(stats_file.read_text(encoding="utf-8"))
        assert persisted["switch_hit"]["swings"] == 0
        assert persisted["fishing"]["catches"] == 0
        assert persisted["features"].get("auto_mine", {}).get("ores_mined", 0) == 0
    finally:
        ctrl.shutdown()
        try:
            root.destroy()
        except Exception:
            pass
