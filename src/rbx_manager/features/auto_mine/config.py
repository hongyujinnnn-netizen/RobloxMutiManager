"""Configuration model and presets for the Auto Mine feature."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

AUTO_MINE_WAIT_PRESETS: dict[str, float] = {
    "2s": 2.0,
    "2.5s": 2.5,
    "3s": 3.0,
}


@dataclass
class AutoMineConfig:
    """Configuration for Auto Mine: ore mining, Smart Camera, Auto Elevator & Ladders."""

    mine_wait_sec: float = 2.5
    early_leave_on_break: bool = False
    smart_camera: bool = True
    move_step_ms: int = 320
    move_pause_ms: int = 250
    mine_radius: float = 0.09
    wall_stuck_timeout_sec: float = 4.0
    wall_escape_hold_ms: int = 900
    auto_elevator: bool = True
    elevator_lead_min: float = 5.0
    elevator_skip_surface_mining: bool = False
    auto_ladder: bool = True

    def wait_preset_name(self) -> str:
        for name, val in AUTO_MINE_WAIT_PRESETS.items():
            if abs(float(self.mine_wait_sec) - float(val)) < 0.05:
                return name
        return "Custom"

    def to_dict(self) -> dict[str, Any]:
        return {
            "mine_wait_sec": round(max(0.0, min(15.0, float(self.mine_wait_sec))), 1),
            "early_leave_on_break": bool(self.early_leave_on_break),
            "smart_camera": bool(self.smart_camera),
            "move_step_ms": max(120, min(2000, int(self.move_step_ms))),
            "move_pause_ms": max(0, min(5000, int(self.move_pause_ms))),
            "mine_radius": round(max(0.05, min(0.25, float(self.mine_radius))), 2),
            "wall_stuck_timeout_sec": round(max(1.0, min(30.0, float(self.wall_stuck_timeout_sec))), 1),
            "wall_escape_hold_ms": max(500, min(5000, int(self.wall_escape_hold_ms))),
            "auto_elevator": bool(self.auto_elevator),
            "elevator_lead_min": round(max(0.5, min(15.0, float(self.elevator_lead_min))), 1),
            "elevator_skip_surface_mining": bool(self.elevator_skip_surface_mining),
            "auto_ladder": bool(self.auto_ladder),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> AutoMineConfig:
        if not isinstance(data, dict) or not data:
            return cls()
        return cls(
            mine_wait_sec=round(max(0.0, min(15.0, float(data.get("mine_wait_sec", 2.5)))), 1),
            early_leave_on_break=bool(data.get("early_leave_on_break", False)),
            smart_camera=bool(data.get("smart_camera", True)),
            move_step_ms=max(120, min(2000, int(data.get("move_step_ms", 320)))),
            move_pause_ms=max(0, min(5000, int(data.get("move_pause_ms", 250)))),
            mine_radius=round(max(0.05, min(0.25, float(data.get("mine_radius", 0.09)))), 2),
            wall_stuck_timeout_sec=round(max(1.0, min(30.0, float(data.get("wall_stuck_timeout_sec", 4.0)))), 1),
            wall_escape_hold_ms=max(500, min(5000, int(data.get("wall_escape_hold_ms", 900)))),
            auto_elevator=bool(data.get("auto_elevator", True)),
            elevator_lead_min=round(max(0.5, min(15.0, float(data.get("elevator_lead_min", 5.0)))), 1),
            elevator_skip_surface_mining=bool(data.get("elevator_skip_surface_mining", False)),
            auto_ladder=bool(data.get("auto_ladder", True)),
        )
