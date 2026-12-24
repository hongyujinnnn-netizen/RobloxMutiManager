"""JSON profile persistence for Switch Hit, Fishing, Auto Screen Match, and settings."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from core.models import (
    ActionType,
    AppSettings,
    FarmRule,
    FishingConfig,
    MatchMode,
    SwitchHitConfig,
    TaskMode,
)
from rbx_manager.features import registry as feature_registry
from rbx_manager.storage.paths import get_profiles_dir

logger = logging.getLogger(__name__)
DEFAULT_PROFILE_NAME = "steal_an_egg_default"
_KNOWN_PROFILE_KEYS = frozenset(
    {
        "version",
        "profile_name",
        "active_task",
        "task",
        "settings",
        "switch_hit",
        "fishing",
        "screen_rule",
        "rules",
        "features",
    }
)


def create_default_screen_rule() -> FarmRule:
    """Default optional visual trigger (disabled until the user enables or snips a template)."""
    return FarmRule(
        name="Auto Screen Trigger",
        enabled=False,
        match_mode=MatchMode.IMAGE,
        confidence=0.80,
        use_grayscale=True,
        action_type=ActionType.HOLD_KEY,
        action_key="e",
        hold_duration=1.2,
        cooldown_sec=1.5,
        notes="Optional: Snip an on-screen [E] prompt, Collect, or Reconnect button to trigger automatically.",
    )


def sanitize_profile_name(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_\- ]+", "", name.strip())
    cleaned = re.sub(r"\s+", "_", cleaned).strip("_")
    return cleaned or DEFAULT_PROFILE_NAME


def get_profile_path(profile_name: str) -> Path:
    safe_name = sanitize_profile_name(profile_name)
    return get_profiles_dir() / f"{safe_name}.json"


def list_profiles() -> list[str]:
    profiles_dir = get_profiles_dir()
    return sorted(p.stem for p in profiles_dir.glob("*.json") if p.is_file())


def save_profile(
    profile_name: str,
    switch_hit: SwitchHitConfig,
    screen_rule: FarmRule,
    settings: AppSettings,
    fishing: FishingConfig | None = None,
    active_task: Any = TaskMode.SWITCH_HIT,
    feature_configs: dict[str, Any] | None = None,
) -> Path:
    path = get_profile_path(profile_name)
    fish_cfg = fishing if fishing is not None else FishingConfig()
    active_task_val = str(getattr(active_task, "value", active_task) or feature_registry.DEFAULT_FEATURE_ID)

    existing: dict = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except Exception:
            existing = {}

    payload: dict = {}
    for k, v in existing.items():
        if k not in _KNOWN_PROFILE_KEYS:
            payload[k] = v

    payload.update(
        {
            "version": 4,
            "profile_name": sanitize_profile_name(profile_name),
            "active_task": active_task_val,
            "settings": settings.to_dict(),
            "switch_hit": switch_hit.to_dict(),
            "fishing": fish_cfg.to_dict(),
            "screen_rule": screen_rule.to_dict(),
        }
    )

    existing_features = existing.get("features")
    merged_features: dict = dict(existing_features) if isinstance(existing_features, dict) else {}
    merged_features["switch_hit"] = switch_hit.to_dict()
    merged_features["fishing"] = fish_cfg.to_dict()
    if isinstance(feature_configs, dict):
        for fid, cfg in feature_configs.items():
            if hasattr(cfg, "to_dict"):
                merged_features[str(fid)] = cfg.to_dict()
            elif isinstance(cfg, dict):
                merged_features[str(fid)] = dict(cfg)
    payload["features"] = merged_features

    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def load_profile(
    profile_name: str,
) -> tuple[Any, SwitchHitConfig, FishingConfig, FarmRule, AppSettings, dict[str, Any]]:
    path = get_profile_path(profile_name)
    safe_name = sanitize_profile_name(profile_name)
    if not path.exists():
        default_feature_configs = {
            f.id: f.config_cls() for f in feature_registry.get_features()
        }
        return (
            TaskMode.SWITCH_HIT,
            SwitchHitConfig(),
            FishingConfig(),
            create_default_screen_rule(),
            AppSettings(last_profile_name=safe_name),
            default_feature_configs,
        )

    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raw = {}
    settings = AppSettings.from_dict(raw.get("settings"))
    settings.last_profile_name = safe_name

    raw_task = raw.get("active_task", raw.get("task", feature_registry.DEFAULT_FEATURE_ID))
    feature, fell_back = feature_registry.resolve_feature(raw_task)
    if fell_back:
        logger.warning(
            "Profile '%s' references unknown or disabled task '%s'; falling back to '%s'.",
            safe_name,
            raw_task,
            feature.id,
        )
    try:
        active_task: Any = TaskMode(feature.id)
    except ValueError:
        active_task = feature.id

    raw_features = raw.get("features") if isinstance(raw.get("features"), dict) else {}

    def _feature_cfg(fid: str) -> dict | None:
        nested = raw_features.get(fid)
        if isinstance(nested, dict):
            return nested
        direct = raw.get(fid)
        if isinstance(direct, dict):
            return direct
        return None

    switch_hit = SwitchHitConfig.from_dict(_feature_cfg("switch_hit"))
    fishing = FishingConfig.from_dict(_feature_cfg("fishing"))

    feature_configs: dict[str, Any] = {}
    for feat in feature_registry.get_features():
        raw_cfg = _feature_cfg(feat.id)
        if hasattr(feat.config_cls, "from_dict"):
            feature_configs[feat.id] = feat.config_cls.from_dict(raw_cfg)
        else:
            feature_configs[feat.id] = feat.config_cls()

    if "screen_rule" in raw and isinstance(raw["screen_rule"], dict):
        screen_rule = FarmRule.from_dict(raw["screen_rule"])
    elif raw.get("rules") and isinstance(raw["rules"], list) and isinstance(raw["rules"][0], dict):
        screen_rule = FarmRule.from_dict(raw["rules"][0])
    else:
        screen_rule = create_default_screen_rule()

    return active_task, switch_hit, fishing, screen_rule, settings, feature_configs
