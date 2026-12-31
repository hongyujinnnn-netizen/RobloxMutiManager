"""Configuration model and presets for the Fishing feature."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

FISHING_PRESETS: dict[str, dict[str, Any]] = {
    "Fast": {
        "hold_seconds": 1.0,
        "wait_timeout_seconds": 12.0,
        "click_count": 18,
        "click_interval_ms": 50,
        "cooldown_seconds": 1.5,
    },
    "Balanced": {
        "hold_seconds": 1.2,
        "wait_timeout_seconds": 15.0,
        "click_count": 15,
        "click_interval_ms": 80,
        "cooldown_seconds": 3.0,
    },
    "Safe": {
        "hold_seconds": 1.5,
        "wait_timeout_seconds": 20.0,
        "click_count": 12,
        "click_interval_ms": 110,
        "cooldown_seconds": 4.5,
    },
}


@dataclass
class FishingConfig:
    """Configuration for the Hold Cast -> Detect 'Click Fast!' -> Rapid Burst -> Cooldown loop."""

    hold_seconds: float = 1.2
    wait_timeout_seconds: float = 15.0
    click_count: int = 15
    click_interval_ms: int = 80
    keep_clicking_while_visible: bool = True
    cooldown_seconds: float = 3.0
    cast_x: int = 800
    cast_y: int = 450
    cast_rx: float | None = 0.5
    cast_ry: float | None = 0.5

    def preset_name(self) -> str:
        for name, vals in FISHING_PRESETS.items():
            if (
                abs(self.hold_seconds - vals["hold_seconds"]) < 0.05
                and abs(self.wait_timeout_seconds - vals["wait_timeout_seconds"]) < 0.1
                and self.click_count == vals["click_count"]
                and self.click_interval_ms == vals["click_interval_ms"]
                and abs(self.cooldown_seconds - vals["cooldown_seconds"]) < 0.1
            ):
                return name
        if self.click_interval_ms <= 60:
            return "Fast"
        if self.click_interval_ms >= 100:
            return "Safe"
        return "Balanced"

    def to_dict(self) -> dict[str, Any]:
        return {
            "hold_seconds": round(max(0.1, min(30.0, float(self.hold_seconds))), 2),
            "wait_timeout_seconds": round(max(1.0, min(120.0, float(self.wait_timeout_seconds))), 1),
            "click_count": max(1, min(100, int(self.click_count))),
            "click_interval_ms": max(15, min(1000, int(self.click_interval_ms))),
            "keep_clicking_while_visible": bool(self.keep_clicking_while_visible),
            "cooldown_seconds": round(max(0.0, min(60.0, float(self.cooldown_seconds))), 1),
            "cast_x": max(0, min(10000, int(self.cast_x))),
            "cast_y": max(0, min(10000, int(self.cast_y))),
            "cast_rx": round(max(0.0, min(1.0, float(self.cast_rx))), 4) if self.cast_rx is not None else None,
            "cast_ry": round(max(0.0, min(1.0, float(self.cast_ry))), 4) if self.cast_ry is not None else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> FishingConfig:
        if not isinstance(data, dict) or not data:
            return cls()
        raw_rx = data.get("cast_rx")
        raw_ry = data.get("cast_ry")
        if raw_rx is not None and raw_ry is not None:
            try:
                cast_rx: float | None = round(max(0.0, min(1.0, float(raw_rx))), 4)
                cast_ry: float | None = round(max(0.0, min(1.0, float(raw_ry))), 4)
            except (TypeError, ValueError):
                cast_rx, cast_ry = None, None
        elif "cast_x" not in data and "cast_y" not in data:
            cast_rx, cast_ry = 0.5, 0.5
        else:
            cast_rx, cast_ry = None, None
        return cls(
            hold_seconds=max(0.1, min(30.0, float(data.get("hold_seconds", 1.2)))),
            wait_timeout_seconds=max(1.0, min(120.0, float(data.get("wait_timeout_seconds", 15.0)))),
            click_count=max(1, min(100, int(data.get("click_count", 15)))),
            click_interval_ms=max(15, min(1000, int(data.get("click_interval_ms", 80)))),
            keep_clicking_while_visible=bool(data.get("keep_clicking_while_visible", True)),
            cooldown_seconds=max(0.0, min(60.0, float(data.get("cooldown_seconds", 3.0)))),
            cast_x=max(0, min(10000, int(data.get("cast_x", 800)))),
            cast_y=max(0, min(10000, int(data.get("cast_y", 450)))),
            cast_rx=cast_rx,
            cast_ry=cast_ry,
        )
