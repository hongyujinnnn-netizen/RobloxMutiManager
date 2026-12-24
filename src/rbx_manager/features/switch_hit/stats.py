"""Cumulative Switch Hit stats dataclass and helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


def _safe_int(value: Any, default: int = 0, *, minimum: int = 0) -> int:
    try:
        out = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(minimum, out)


def _safe_float(value: Any, default: float = 0.0, *, minimum: float = 0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    if out != out:  # NaN guard
        return default
    return max(minimum, out)


@dataclass
class SwitchHitStats:
    runtime_sec: int = 0
    swings: int = 0
    loops: int = 0
    last_hits_per_sec: float = 0.0
    kills: int = 0
    ttk_sum_sec: float = 0.0
    ttk_count: int = 0
    last_state: str = "Idle"

    @property
    def avg_ttk(self) -> float:
        if self.ttk_count <= 0:
            return 0.0
        return self.ttk_sum_sec / float(self.ttk_count)

    def to_dict(self) -> dict[str, Any]:
        return {
            "runtime_sec": max(0, int(self.runtime_sec)),
            "swings": max(0, int(self.swings)),
            "loops": max(0, int(self.loops)),
            "last_hits_per_sec": round(max(0.0, float(self.last_hits_per_sec)), 2),
            "kills": max(0, int(self.kills)),
            "ttk_sum_sec": round(max(0.0, float(self.ttk_sum_sec)), 3),
            "ttk_count": max(0, int(self.ttk_count)),
            "last_state": str(self.last_state or "Idle"),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> SwitchHitStats:
        if not isinstance(raw, dict):
            return cls()
        kills = _safe_int(raw.get("kills", 0))
        ttk_count = _safe_int(raw.get("ttk_count", 0))
        ttk_sum = _safe_float(raw.get("ttk_sum_sec", 0.0))
        if ttk_count == 0 and kills > 0 and "avg_ttk_sec" in raw:
            avg_v = _safe_float(raw.get("avg_ttk_sec", 0.0))
            if avg_v > 0.0:
                ttk_count = kills
                ttk_sum = avg_v * kills
        return cls(
            runtime_sec=_safe_int(raw.get("runtime_sec", 0)),
            swings=_safe_int(raw.get("swings", 0)),
            loops=_safe_int(raw.get("loops", 0)),
            last_hits_per_sec=_safe_float(raw.get("last_hits_per_sec", 0.0)),
            kills=kills,
            ttk_sum_sec=ttk_sum,
            ttk_count=ttk_count,
            last_state=str(raw.get("last_state") or "Idle"),
        )
