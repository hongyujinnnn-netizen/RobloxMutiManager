"""Switch Hit configuration models, enums, labels, and presets."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from rbx_manager.models import HOTBAR_KEYS


class HitMode(str, Enum):
    CLICK_AT_CURSOR = "click_at_cursor"
    CLICK_WINDOW_CENTER = "click_window_center"
    SWITCH_ONLY = "switch_only"


class SwitchMethod(str, Enum):
    KEYBOARD = "keyboard"
    CLICK_HOTBAR = "click_hotbar"


class MoveMode(str, Enum):
    OFF = "off"
    AUTO_MONSTER = "auto_monster"
    RANDOM = "random"


MOVE_MODE_LABELS: dict[MoveMode, str] = {
    MoveMode.OFF: "Off",
    MoveMode.AUTO_MONSTER: "Auto Monster",
    MoveMode.RANDOM: "Random",
}

MOVE_MODE_DESCRIPTIONS: dict[MoveMode, str] = {
    MoveMode.OFF: "Stand still — Switch Hit hotbar loop only",
    MoveMode.AUTO_MONSTER: "Hunt moving monsters · Smart Camera · avoids walls & portals",
    MoveMode.RANDOM: "Tethered 8-way random patrol · avoids walls & portals",
}


HIT_MODE_LABELS: dict[HitMode, str] = {
    HitMode.CLICK_AT_CURSOR: "Left Click at Cursor (Aim / Shift-Lock)",
    HitMode.CLICK_WINDOW_CENTER: "Left Click Roblox Center",
    HitMode.SWITCH_ONLY: "Switch Slots Only (No Click)",
}

SWITCH_METHOD_LABELS: dict[SwitchMethod, str] = {
    SwitchMethod.KEYBOARD: "Keyboard Keys 1–0 (Recommended)",
    SwitchMethod.CLICK_HOTBAR: "Click Hotbar Slot Coordinates (X, Y)",
}

SPEED_PRESETS_MS: dict[str, tuple[int, int]] = {
    # label -> (switch_delay_ms, equip_delay_ms)
    "Fast": (80, 30),
    "Normal": (200, 45),
    "Slow": (400, 65),
}

DEFAULT_SWITCH_SLOTS: list[str] = ["1", "3", "4", "5", "6", "7", "8", "9", "0"]


@dataclass
class SwitchHitConfig:
    """Configuration for Roblox hotbar auto-switch & hit cycling (Switch Hit)."""

    enabled: bool = True
    slots: list[str] = field(default_factory=lambda: list(DEFAULT_SWITCH_SLOTS))
    switch_method: SwitchMethod = SwitchMethod.KEYBOARD
    hit_mode: HitMode = HitMode.CLICK_AT_CURSOR
    clicks_per_slot: int = 1
    equip_delay_ms: int = 45
    switch_delay_ms: int = 200
    loop_pause_ms: int = 0
    click_hold_ms: int = 30
    auto_detect_hotbar: bool = True
    slot1_x: int = 362
    slot0_x: int = 1238
    hotbar_y: int = 848
    # Concurrent Auto Move flow (ported from Switchhit_core)
    move_mode: MoveMode = MoveMode.OFF
    move_step_ms: int = 350
    move_pause_ms: int = 400
    smart_camera: bool = True
    wall_stuck_timeout_sec: float = 5.0
    wall_escape_hold_ms: int = 1000
    avoid_landmarks: bool = True
    landmark_safe_distance: int = 40
    # Smart Hunt ("Approach -> Engage -> Kill -> Next") settings
    engage_radius: float = 0.11
    engage_max_sec: float = 10.0
    loot_pause_ms: int = 350
    aim_cursor_at_target: bool = True
    hunt_mode: str = "engage"

    def valid_slots(self) -> list[str]:
        return [s for s in self.slots if s in HOTBAR_KEYS]

    def skipped_slots(self) -> list[str]:
        active = set(self.valid_slots())
        return [k for k in HOTBAR_KEYS if k not in active]

    def loop_preview(self) -> str:
        active = self.valid_slots()
        if not active:
            return "Loop: None selected"
        skipped = self.skipped_slots()
        skip_txt = f"  ·  Skip: {', '.join(skipped)}" if skipped else "  ·  All slots"
        return f"Loop: {' › '.join(active)}{skip_txt}"

    def speed_tier(self) -> str:
        if self.switch_delay_ms <= 120:
            return "Fast"
        if self.switch_delay_ms <= 280:
            return "Normal"
        return "Slow"

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": bool(self.enabled),
            "slots": self.valid_slots(),
            "switch_method": self.switch_method.value,
            "hit_mode": self.hit_mode.value,
            "clicks_per_slot": max(1, int(self.clicks_per_slot)),
            "equip_delay_ms": max(10, int(self.equip_delay_ms)),
            "switch_delay_ms": max(5, int(self.switch_delay_ms)),
            "loop_pause_ms": max(0, int(self.loop_pause_ms)),
            "click_hold_ms": max(15, int(self.click_hold_ms)),
            "auto_detect_hotbar": bool(self.auto_detect_hotbar),
            "slot1_x": int(self.slot1_x),
            "slot0_x": int(self.slot0_x),
            "hotbar_y": int(self.hotbar_y),
            "move_mode": self.move_mode.value,
            "move_step_ms": max(120, min(2000, int(self.move_step_ms))),
            "move_pause_ms": max(0, min(60000, int(self.move_pause_ms))),
            "smart_camera": bool(self.smart_camera),
            "wall_stuck_timeout_sec": round(max(1.0, min(30.0, float(self.wall_stuck_timeout_sec))), 1),
            "wall_escape_hold_ms": max(600, min(5000, int(self.wall_escape_hold_ms))),
            "avoid_landmarks": bool(self.avoid_landmarks),
            "landmark_safe_distance": max(15, min(70, int(self.landmark_safe_distance))),
            "engage_radius": round(max(0.05, min(0.25, float(self.engage_radius))), 3),
            "engage_max_sec": round(max(3.0, min(30.0, float(self.engage_max_sec))), 1),
            "loot_pause_ms": max(0, min(2000, int(self.loot_pause_ms))),
            "aim_cursor_at_target": bool(self.aim_cursor_at_target),
            "hunt_mode": self.hunt_mode if self.hunt_mode in ("engage", "legacy") else "engage",
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> SwitchHitConfig:
        if not isinstance(data, dict) or not data:
            return cls()
        raw_slots = data.get("slots", DEFAULT_SWITCH_SLOTS)
        slots = [str(s).strip() for s in raw_slots if str(s).strip() in HOTBAR_KEYS] if isinstance(raw_slots, (list, tuple)) else list(DEFAULT_SWITCH_SLOTS)
        raw_move = str(data.get("move_mode", MoveMode.OFF.value)).strip().lower()
        try:
            move_mode = MoveMode(raw_move)
        except ValueError:
            move_mode = MoveMode.OFF
        try:
            switch_method = SwitchMethod(data.get("switch_method", SwitchMethod.KEYBOARD.value))
        except ValueError:
            switch_method = SwitchMethod.KEYBOARD
        try:
            hit_mode = HitMode(data.get("hit_mode", HitMode.CLICK_AT_CURSOR.value))
        except ValueError:
            hit_mode = HitMode.CLICK_AT_CURSOR
        return cls(
            enabled=bool(data.get("enabled", True)),
            slots=slots if slots else list(DEFAULT_SWITCH_SLOTS),
            switch_method=switch_method,
            hit_mode=hit_mode,
            clicks_per_slot=max(1, min(10, int(data.get("clicks_per_slot", 1)))),
            equip_delay_ms=max(10, min(2000, int(data.get("equip_delay_ms", 45)))),
            switch_delay_ms=max(5, min(5000, int(data.get("switch_delay_ms", 200)))),
            loop_pause_ms=max(0, min(10000, int(data.get("loop_pause_ms", 0)))),
            click_hold_ms=max(15, min(500, int(data.get("click_hold_ms", 30)))),
            auto_detect_hotbar=bool(data.get("auto_detect_hotbar", True)),
            slot1_x=int(data.get("slot1_x", 362)),
            slot0_x=int(data.get("slot0_x", 1238)),
            hotbar_y=int(data.get("hotbar_y", 848)),
            move_mode=move_mode,
            move_step_ms=max(120, min(2000, int(data.get("move_step_ms", 350)))),
            move_pause_ms=max(0, min(60000, int(data.get("move_pause_ms", 400)))),
            smart_camera=bool(data.get("smart_camera", True)),
            wall_stuck_timeout_sec=max(1.0, min(30.0, float(data.get("wall_stuck_timeout_sec", 5.0)))),
            wall_escape_hold_ms=max(600, min(5000, int(data.get("wall_escape_hold_ms", 1000)))),
            avoid_landmarks=bool(data.get("avoid_landmarks", True)),
            landmark_safe_distance=max(15, min(70, int(data.get("landmark_safe_distance", 40)))),
            engage_radius=round(max(0.05, min(0.25, float(data.get("engage_radius", 0.11)))), 3),
            engage_max_sec=round(max(3.0, min(30.0, float(data.get("engage_max_sec", 10.0)))), 1),
            loot_pause_ms=max(0, min(2000, int(data.get("loot_pause_ms", 350)))),
            aim_cursor_at_target=bool(data.get("aim_cursor_at_target", True)),
            hunt_mode=(
                str(data.get("hunt_mode", "engage")).strip().lower()
                if str(data.get("hunt_mode", "engage")).strip().lower() in ("engage", "legacy")
                else "engage"
            ),
        )
