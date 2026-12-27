"""Configuration model and presets for the Treadmill (TAB Anti-AFK) feature."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

TREADMILL_KEY: str = "tab"
TREADMILL_MIN_INTERVAL_SEC: int = 30
TREADMILL_MAX_INTERVAL_SEC: int = 1140  # 19 min (safely below Roblox 20 min idle kick)

TREADMILL_PRESETS: dict[str, int] = {
    "3m": 180,
    "5m": 300,
    "10m": 600,
    "15m": 900,
}


def clamp_interval_sec(value: Any, default: int = 300) -> int:
    """Clamp interval seconds into [30, 1140], falling back to default on bad input."""
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    if parsed != parsed or parsed in (float("inf"), float("-inf")):
        return default
    return max(TREADMILL_MIN_INTERVAL_SEC, min(TREADMILL_MAX_INTERVAL_SEC, int(round(parsed))))


@dataclass
class TreadmillConfig:
    """Configuration for TAB-only Anti-AFK (never presses Space or movement keys)."""

    interval_sec: int = 300
    double_tap_tab: bool = True
    tap_on_start: bool = False

    def preset_name(self) -> str:
        val = clamp_interval_sec(self.interval_sec)
        for name, sec in TREADMILL_PRESETS.items():
            if val == sec:
                return name
        return "Custom"

    def to_dict(self) -> dict[str, Any]:
        return {
            "interval_sec": clamp_interval_sec(self.interval_sec),
            "double_tap_tab": bool(self.double_tap_tab),
            "tap_on_start": bool(self.tap_on_start),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> TreadmillConfig:
        if not isinstance(data, dict) or not data:
            return cls()
        return cls(
            interval_sec=clamp_interval_sec(data.get("interval_sec", 300)),
            double_tap_tab=bool(data.get("double_tap_tab", True)),
            tap_on_start=bool(data.get("tap_on_start", False)),
        )
