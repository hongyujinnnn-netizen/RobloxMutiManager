"""Data models for visual screen-matching farm rules and engine configuration."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class MatchMode(str, Enum):
    IMAGE = "image"
    COLOR = "color"


class ActionType(str, Enum):
    LEFT_CLICK = "left_click"
    DOUBLE_CLICK = "double_click"
    RIGHT_CLICK = "right_click"
    PRESS_KEY = "press_key"
    HOLD_KEY = "hold_key"
    CLICK_AND_KEY = "click_and_key"
    KEY_SEQUENCE = "key_sequence"


class ScanTarget(str, Enum):
    ROBLOX_WINDOW = "roblox_window"
    PRIMARY_SCREEN = "primary_screen"
    ALL_MONITORS = "all_monitors"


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


class TaskMode(str, Enum):
    SWITCH_HIT = "switch_hit"
    FISHING = "fishing"
    AUTO_MINE = "auto_mine"


TASK_MODE_LABELS: dict[TaskMode, str] = {
    TaskMode.SWITCH_HIT: "Switch Hit",
    TaskMode.FISHING: "Fishing",
    TaskMode.AUTO_MINE: "Auto Mine",
}

AUTO_MINE_WAIT_PRESETS: dict[str, float] = {
    "2s": 2.0,
    "2.5s": 2.5,
    "3s": 3.0,
}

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

HOTBAR_KEYS: tuple[str, ...] = ("1", "2", "3", "4", "5", "6", "7", "8", "9", "0")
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
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> FishingConfig:
        if not isinstance(data, dict) or not data:
            return cls()
        return cls(
            hold_seconds=max(0.1, min(30.0, float(data.get("hold_seconds", 1.2)))),
            wait_timeout_seconds=max(1.0, min(120.0, float(data.get("wait_timeout_seconds", 15.0)))),
            click_count=max(1, min(100, int(data.get("click_count", 15)))),
            click_interval_ms=max(15, min(1000, int(data.get("click_interval_ms", 80)))),
            keep_clicking_while_visible=bool(data.get("keep_clicking_while_visible", True)),
            cooldown_seconds=max(0.0, min(60.0, float(data.get("cooldown_seconds", 3.0)))),
            cast_x=max(0, min(10000, int(data.get("cast_x", 800)))),
            cast_y=max(0, min(10000, int(data.get("cast_y", 450)))),
        )


@dataclass
class AutoMineConfig:
    """Configuration for Auto Mine: move closer to nearest ore, wait while mining, Smart Camera."""

    mine_wait_sec: float = 2.5
    early_leave_on_break: bool = False
    smart_camera: bool = True
    move_step_ms: int = 320
    move_pause_ms: int = 250
    mine_radius: float = 0.09
    wall_stuck_timeout_sec: float = 4.0
    wall_escape_hold_ms: int = 900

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
        )


ACTION_LABELS: dict[ActionType, str] = {
    ActionType.LEFT_CLICK: "Left Click Match",
    ActionType.DOUBLE_CLICK: "Double Click Match",
    ActionType.RIGHT_CLICK: "Right Click Match",
    ActionType.PRESS_KEY: "Press Key",
    ActionType.HOLD_KEY: "Hold Key (e.g. Steal E)",
    ActionType.CLICK_AND_KEY: "Click Match + Key",
    ActionType.KEY_SEQUENCE: "Key Sequence",
}


@dataclass
class Rect:
    """Screen or relative rectangular area in pixels."""

    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def center(self) -> tuple[int, int]:
        return (self.x + self.width // 2, self.y + self.height // 2)

    def is_valid(self) -> bool:
        return self.width > 0 and self.height > 0

    def to_dict(self) -> dict[str, int]:
        return {"x": int(self.x), "y": int(self.y), "width": int(self.width), "height": int(self.height)}

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> Rect | None:
        if not data:
            return None
        return cls(
            x=int(data.get("x", 0)),
            y=int(data.get("y", 0)),
            width=int(data.get("width", 0)),
            height=int(data.get("height", 0)),
        )


@dataclass
class FarmRule:
    """Single visual screen-match rule and its triggered action."""

    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    name: str = "New Farm Rule"
    enabled: bool = True
    match_mode: MatchMode = MatchMode.IMAGE

    # Image template matching settings
    template_path: str = ""
    confidence: float = 0.80
    use_grayscale: bool = False
    multi_scale: bool = False

    # Color matching settings (RGB)
    target_color: tuple[int, int, int] = (255, 220, 40)
    color_tolerance: int = 25
    min_color_area: int = 120

    # Optional ROI relative to the active scan target (x, y, w, h)
    roi: Rect | None = None

    # Action settings
    action_type: ActionType = ActionType.LEFT_CLICK
    action_key: str = "e"
    hold_duration: float = 1.2
    key_sequence: str = "hold:e:1.2, wait:0.25"
    click_offset_x: int = 0
    click_offset_y: int = 0
    cooldown_sec: float = 1.0
    notes: str = ""

    # Runtime stats (not persisted)
    trigger_count: int = 0
    last_confidence: float = 0.0

    def is_configured(self) -> bool:
        if self.match_mode == MatchMode.IMAGE:
            return bool(self.template_path.strip())
        return True

    def action_summary(self) -> str:
        if self.action_type == ActionType.LEFT_CLICK:
            return "Left Click"
        if self.action_type == ActionType.DOUBLE_CLICK:
            return "Double Click"
        if self.action_type == ActionType.RIGHT_CLICK:
            return "Right Click"
        if self.action_type == ActionType.PRESS_KEY:
            return f"Press [{self.action_key.upper()}]"
        if self.action_type == ActionType.HOLD_KEY:
            return f"Hold [{self.action_key.upper()}] {self.hold_duration:.1f}s"
        if self.action_type == ActionType.CLICK_AND_KEY:
            return f"Click + [{self.action_key.upper()}]"
        if self.action_type == ActionType.KEY_SEQUENCE:
            return f"Seq: {self.key_sequence[:22]}"
        return self.action_type.value

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "enabled": self.enabled,
            "match_mode": self.match_mode.value,
            "template_path": self.template_path,
            "confidence": round(float(self.confidence), 3),
            "use_grayscale": bool(self.use_grayscale),
            "multi_scale": bool(self.multi_scale),
            "target_color": [int(c) for c in self.target_color],
            "color_tolerance": int(self.color_tolerance),
            "min_color_area": int(self.min_color_area),
            "roi": self.roi.to_dict() if self.roi else None,
            "action_type": self.action_type.value,
            "action_key": self.action_key,
            "hold_duration": round(float(self.hold_duration), 2),
            "key_sequence": self.key_sequence,
            "click_offset_x": int(self.click_offset_x),
            "click_offset_y": int(self.click_offset_y),
            "cooldown_sec": round(float(self.cooldown_sec), 2),
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FarmRule:
        if not isinstance(data, dict):
            return cls()
        raw_color = data.get("target_color", [255, 220, 40])
        color = (
            int(raw_color[0]) if isinstance(raw_color, (list, tuple)) and len(raw_color) > 0 else 255,
            int(raw_color[1]) if isinstance(raw_color, (list, tuple)) and len(raw_color) > 1 else 220,
            int(raw_color[2]) if isinstance(raw_color, (list, tuple)) and len(raw_color) > 2 else 40,
        )
        try:
            match_mode = MatchMode(data.get("match_mode", MatchMode.IMAGE.value))
        except ValueError:
            match_mode = MatchMode.IMAGE
        try:
            action_type = ActionType(data.get("action_type", ActionType.LEFT_CLICK.value))
        except ValueError:
            action_type = ActionType.LEFT_CLICK
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex[:10]),
            name=str(data.get("name", "Farm Rule")),
            enabled=bool(data.get("enabled", True)),
            match_mode=match_mode,
            template_path=str(data.get("template_path", "")),
            confidence=float(data.get("confidence", 0.80)),
            use_grayscale=bool(data.get("use_grayscale", False)),
            multi_scale=bool(data.get("multi_scale", False)),
            target_color=color,
            color_tolerance=int(data.get("color_tolerance", 25)),
            min_color_area=int(data.get("min_color_area", 120)),
            roi=Rect.from_dict(data.get("roi")),
            action_type=action_type,
            action_key=str(data.get("action_key", "e")),
            hold_duration=float(data.get("hold_duration", 1.2)),
            key_sequence=str(data.get("key_sequence", "hold:e:1.2, wait:0.25")),
            click_offset_x=int(data.get("click_offset_x", 0)),
            click_offset_y=int(data.get("click_offset_y", 0)),
            cooldown_sec=float(data.get("cooldown_sec", 1.0)),
            notes=str(data.get("notes", "")),
        )


@dataclass
class AppSettings:
    """Global engine and Roblox safety settings."""

    scan_target: ScanTarget = ScanTarget.ROBLOX_WINDOW
    scan_interval_ms: int = 120
    only_when_roblox_focused: bool = True
    auto_focus_roblox_on_start: bool = True
    anti_afk_enabled: bool = True
    anti_afk_interval_sec: int = 600
    anti_afk_key: str = "space"
    stop_after_first_match_per_tick: bool = True
    last_profile_name: str = "steal_an_egg_default"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["scan_target"] = self.scan_target.value
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> AppSettings:
        if not isinstance(data, dict) or not data:
            return cls()
        try:
            scan_target = ScanTarget(data.get("scan_target", ScanTarget.ROBLOX_WINDOW.value))
        except ValueError:
            scan_target = ScanTarget.ROBLOX_WINDOW
        return cls(
            scan_target=scan_target,
            scan_interval_ms=max(30, int(data.get("scan_interval_ms", 120))),
            only_when_roblox_focused=bool(data.get("only_when_roblox_focused", True)),
            auto_focus_roblox_on_start=bool(data.get("auto_focus_roblox_on_start", True)),
            anti_afk_enabled=bool(data.get("anti_afk_enabled", True)),
            anti_afk_interval_sec=max(30, int(data.get("anti_afk_interval_sec", 600))),
            anti_afk_key=str(data.get("anti_afk_key", "space")),
            stop_after_first_match_per_tick=bool(data.get("stop_after_first_match_per_tick", True)),
            last_profile_name=str(data.get("last_profile_name", "steal_an_egg_default")),
        )


@dataclass
class RespawnHotkeyConfig:
    """Global quick-respawn hotkey settings (persisted in accounts.json)."""

    enabled: bool = True
    key: str = "shift"
    menu_delay_ms: int = 120
    confirm_delay_ms: int = 80
    cooldown_sec: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": bool(self.enabled),
            "key": str(self.key or "shift").strip().lower() or "shift",
            "menu_delay_ms": max(30, min(1000, int(self.menu_delay_ms))),
            "confirm_delay_ms": max(30, min(1000, int(self.confirm_delay_ms))),
            "cooldown_sec": round(max(0.3, min(10.0, float(self.cooldown_sec))), 2),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> RespawnHotkeyConfig:
        if not isinstance(data, dict):
            return cls()
        raw_key = str(data.get("key") or "shift").strip().lower() or "shift"
        try:
            menu_ms = int(data.get("menu_delay_ms", 120))
        except (TypeError, ValueError):
            menu_ms = 120
        try:
            confirm_ms = int(data.get("confirm_delay_ms", 80))
        except (TypeError, ValueError):
            confirm_ms = 80
        try:
            cooldown = float(data.get("cooldown_sec", 1.0))
        except (TypeError, ValueError):
            cooldown = 1.0
        return cls(
            enabled=bool(data.get("enabled", True)),
            key=raw_key,
            menu_delay_ms=max(30, min(1000, menu_ms)),
            confirm_delay_ms=max(30, min(1000, confirm_ms)),
            cooldown_sec=round(max(0.3, min(10.0, cooldown)), 2),
        )


@dataclass
class MatchResult:
    """Result returned by visual matcher for one rule."""

    found: bool
    confidence: float
    box: Rect | None = None  # Absolute screen coordinates
    relative_box: Rect | None = None  # Coordinates inside the scanned image
    matched_area: int = 0
    message: str = ""

    @property
    def center(self) -> tuple[int, int] | None:
        return self.box.center if self.box else None
