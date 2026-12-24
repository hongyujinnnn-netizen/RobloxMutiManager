"""Unit tests for Phase 2 feature contract, registry, fallbacks, and stats migration."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from core.engine import FarmEngine
from core.farm_stats import FarmStatsStore
from core.models import AppSettings, SwitchHitConfig, TaskMode
from rbx_manager.farm.base import FarmFeature
from rbx_manager.features import registry
from rbx_manager.features.fishing import FEATURE as FISHING
from rbx_manager.features.switch_hit import FEATURE as SWITCH_HIT
from rbx_manager.storage import profiles


def test_registry_features_are_unique_and_implement_contract() -> None:
    feats = registry.get_features()
    assert len(feats) >= 3
    ids = [f.id for f in feats]
    labels = [f.label for f in feats]

    assert all(isinstance(f, FarmFeature) for f in feats)
    assert all(isinstance(fid, str) and fid.strip() for fid in ids)
    assert all(isinstance(lbl, str) and lbl.strip() for lbl in labels)
    assert len(ids) == len(set(ids)), f"Duplicate feature ids: {ids}"
    assert len(labels) == len(set(labels)), f"Duplicate feature labels: {labels}"
    assert registry.FEATURES_BY_ID == {f.id: f for f in feats}
    assert registry.DEFAULT_FEATURE_ID in registry.FEATURES_BY_ID


def test_unknown_feature_id_falls_back_in_registry_and_engine() -> None:
    default_feat = registry.get_default_feature()
    resolved, fell_back = registry.resolve_feature("does_not_exist")
    assert resolved is default_feat
    assert fell_back is True

    logs: list[str] = []
    engine = FarmEngine(on_log=logs.append)
    started = engine.start(
        SwitchHitConfig(enabled=False),
        None,
        AppSettings(auto_focus_roblox_on_start=False),
        active_task="does_not_exist",  # type: ignore[arg-type]
    )
    assert started is False
    assert engine._active_task == TaskMode(default_feat.id)
    assert any("does_not_exist" in msg and "falling back" in msg.lower() for msg in logs)


def test_profile_ignores_unknown_keys_and_preserves_unknown_features(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(profiles, "get_profiles_dir", lambda: tmp_path)

    p = tmp_path / "unknown_keys.json"
    p.write_text(
        json.dumps(
            {
                "version": 4,
                "profile_name": "unknown_keys",
                "active_task": "switch_hit",
                "future_top_key": {"hello": "world"},
                "settings": {"scan_target": "bogus_target", "unknown_setting": 123},
                "switch_hit": {"hit_mode": "bogus_hit", "switch_method": "bogus_method", "unknown_sh": True},
                "fishing": {"hold_seconds": 1.4, "unknown_fi": "x"},
                "auto_mine": {"mine_wait_sec": 3.0, "unknown_am": [1, 2]},
                "features": {
                    "removed_event": {"enabled": True, "threshold": 0.77},
                },
            }
        ),
        encoding="utf-8",
    )

    task, sh, _rule, settings, feature_configs = profiles.load_profile("unknown_keys")
    fi = feature_configs["fishing"]
    am = feature_configs["auto_mine"]
    assert task == TaskMode.SWITCH_HIT
    assert fi.hold_seconds == pytest.approx(1.4)
    assert am.mine_wait_sec == pytest.approx(3.0)
    assert sh.enabled is True
    assert settings.last_profile_name == "unknown_keys"

    profiles.save_profile(
        "unknown_keys",
        sh,
        profiles.create_default_screen_rule(),
        settings,
        task,
        feature_configs=feature_configs,
    )
    saved = json.loads(p.read_text(encoding="utf-8"))
    assert saved["future_top_key"] == {"hello": "world"}
    assert saved["features"]["removed_event"] == {"enabled": True, "threshold": 0.77}


def test_profile_with_auto_mine_falls_back_when_removed_from_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(profiles, "get_profiles_dir", lambda: tmp_path)
    monkeypatch.setattr(registry, "FEATURES", [SWITCH_HIT, FISHING])

    # Both "active_task" and "task" keys must fall back cleanly
    for name, payload in (
        ("old_active_task", {"version": 4, "active_task": "auto_mine"}),
        ("old_task_key", {"version": 4, "task": "auto_mine"}),
    ):
        (tmp_path / f"{name}.json").write_text(json.dumps(payload), encoding="utf-8")
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            task, _sh, _rule, _settings, _fcfg = profiles.load_profile(name)
        assert task == TaskMode.SWITCH_HIT
        assert any("auto_mine" in rec.message for rec in caplog.records)

    labels = [f.label for f in registry.get_features()]
    assert "Auto Mine" not in labels
    assert labels == ["Switch Hit", "Fishing"]


def test_stats_per_feature_sections_preserve_unknown_and_migrate_flat_keys(tmp_path: Path) -> None:
    # 1. Per-feature "features" sections + unknown feature preserved across save
    nested_path = tmp_path / "stats_nested.json"
    nested_path.write_text(
        json.dumps(
            {
                "version": 1,
                "features": {
                    "switch_hit": {"swings": 120, "loops": 12, "kills": 3},
                    "fishing": {"casts": 15, "catches": 10},
                    "auto_mine": {"ores_mined": 7},
                    "removed_event": {"points": 42, "last_state": "Archived"},
                },
            }
        ),
        encoding="utf-8",
    )
    store = FarmStatsStore(path=nested_path)
    loaded = store.load()
    assert loaded.switch_hit.swings == 120
    assert loaded.switch_hit.kills == 3
    assert loaded.feature_section("fishing").get("catches") == 10
    assert loaded.feature_section("auto_mine").get("ores_mined") == 7
    assert loaded.feature_section("removed_event") == {"points": 42, "last_state": "Archived"}

    store.save()
    persisted = json.loads(nested_path.read_text(encoding="utf-8"))
    assert persisted["features"]["removed_event"] == {"points": 42, "last_state": "Archived"}
    assert persisted["features"]["switch_hit"]["swings"] == 120
    assert persisted["switch_hit"]["swings"] == 120

    # 2. Legacy flat top-level keys migrated on load
    flat_path = tmp_path / "stats_flat.json"
    flat_path.write_text(
        json.dumps(
            {
                "swings": 33,
                "loops": 4,
                "kills": 2,
                "fishing_catches": 7,
                "fishing_loops": 9,
                "ores_mined": 11,
            }
        ),
        encoding="utf-8",
    )
    flat_data = FarmStatsStore(path=flat_path).load()
    assert flat_data.switch_hit.swings == 33
    assert flat_data.switch_hit.loops == 4
    assert flat_data.switch_hit.kills == 2
    assert flat_data.feature_section("fishing").get("catches") == 7
    assert flat_data.feature_section("fishing").get("casts") == 9
    assert flat_data.feature_section("auto_mine").get("ores_mined") == 11
