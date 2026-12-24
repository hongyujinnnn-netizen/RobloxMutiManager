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


HOTBAR_KEYS: tuple[str, ...] = ("1", "2", "3", "4", "5", "6", "7", "8", "9", "0")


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
