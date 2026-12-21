"""JSON profile persistence for Switch Hit, Fishing, Auto Screen Match, and settings."""

from __future__ import annotations

import json
import re
from pathlib import Path

from core.models import (
    ActionType,
    AppSettings,
    AutoMineConfig,
    FarmRule,
    FishingConfig,
    MatchMode,
    SwitchHitConfig,
    TaskMode,
)
from core.paths import get_profiles_dir

DEFAULT_PROFILE_NAME = "steal_an_egg_default"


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
    active_task: TaskMode = TaskMode.SWITCH_HIT,
    auto_mine: AutoMineConfig | None = None,
) -> Path:
    path = get_profile_path(profile_name)
    fish_cfg = fishing if fishing is not None else FishingConfig()
    mine_cfg = auto_mine if auto_mine is not None else AutoMineConfig()
    payload = {
        "version": 4,
        "profile_name": sanitize_profile_name(profile_name),
        "active_task": active_task.value,
        "settings": settings.to_dict(),
        "switch_hit": switch_hit.to_dict(),
        "fishing": fish_cfg.to_dict(),
        "auto_mine": mine_cfg.to_dict(),
        "screen_rule": screen_rule.to_dict(),
    }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def load_profile(
    profile_name: str,
) -> tuple[TaskMode, SwitchHitConfig, FishingConfig, FarmRule, AppSettings, AutoMineConfig]:
    path = get_profile_path(profile_name)
    safe_name = sanitize_profile_name(profile_name)
    if not path.exists():
        return (
            TaskMode.SWITCH_HIT,
            SwitchHitConfig(),
            FishingConfig(),
            create_default_screen_rule(),
            AppSettings(last_profile_name=safe_name),
            AutoMineConfig(),
        )

    raw = json.loads(path.read_text(encoding="utf-8"))
    settings = AppSettings.from_dict(raw.get("settings"))
    settings.last_profile_name = safe_name

    raw_task = str(raw.get("active_task", TaskMode.SWITCH_HIT.value)).strip().lower()
    try:
        active_task = TaskMode(raw_task)
    except ValueError:
        active_task = TaskMode.SWITCH_HIT

    switch_hit = SwitchHitConfig.from_dict(raw.get("switch_hit"))
    fishing = FishingConfig.from_dict(raw.get("fishing"))
    auto_mine = AutoMineConfig.from_dict(raw.get("auto_mine"))

    if "screen_rule" in raw and isinstance(raw["screen_rule"], dict):
        screen_rule = FarmRule.from_dict(raw["screen_rule"])
    elif raw.get("rules"):
        screen_rule = FarmRule.from_dict(raw["rules"][0])
    else:
        screen_rule = create_default_screen_rule()

    return active_task, switch_hit, fishing, screen_rule, settings, auto_mine
