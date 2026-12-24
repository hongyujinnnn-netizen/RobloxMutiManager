"""Central registry of all configurable application hotkeys and their persistence model."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rbx_manager.platform.keybinds import display_binding, normalize_binding
from rbx_manager.models import RespawnHotkeyConfig


@dataclass(frozen=True)
class HotkeyActionDef:
    """Static definition of one configurable hotkey action."""

    id: str
    label: str
    icon: str
    default_key: str
    trigger: str  # "press" | "tap"
    scope: str  # "global" | "roblox"
    can_disable: bool = True
    allow_chord: bool = True
    supports_double_press: bool = False
    default_double_press: bool = False
    default_enabled: bool = True


HOTKEY_ACTIONS: tuple[HotkeyActionDef, ...] = (
    HotkeyActionDef(
        id="farm_toggle",
        label="Start / Stop Farm",
        icon="▶",
        default_key="f6",
        trigger="press",
        scope="global",
        can_disable=True,
        allow_chord=True,
        supports_double_press=False,
        default_double_press=False,
        default_enabled=True,
    ),
    HotkeyActionDef(
        id="farm_estop",
        label="Emergency Stop",
        icon="■",
        default_key="f8",
        trigger="press",
        scope="global",
        can_disable=False,
        allow_chord=True,
        supports_double_press=False,
        default_double_press=False,
        default_enabled=True,
    ),
    HotkeyActionDef(
        id="respawn",
        label="Fast Respawn",
        icon="↻",
        default_key="shift",
        trigger="tap",
        scope="roblox",
        can_disable=True,
        allow_chord=False,
        supports_double_press=False,
        default_double_press=False,
        default_enabled=True,
    ),
    HotkeyActionDef(
        id="hop_server",
        label="Hop Server",
        icon="⇄",
        default_key="f5",
        trigger="press",
        scope="roblox",
        can_disable=True,
        allow_chord=True,
        supports_double_press=True,
        default_double_press=False,
        default_enabled=True,
    ),
    HotkeyActionDef(
        id="rejoin",
        label="Rejoin Server",
        icon="⟳",
        default_key="",
        trigger="press",
        scope="roblox",
        can_disable=True,
        allow_chord=True,
        supports_double_press=True,
        default_double_press=False,
        default_enabled=False,
    ),
)

HOTKEY_ACTION_MAP: dict[str, HotkeyActionDef] = {a.id: a for a in HOTKEY_ACTIONS}


def _default_options_for(action_id: str) -> dict[str, Any]:
    if action_id == "respawn":
        return {
            "menu_delay_ms": 120,
            "confirm_delay_ms": 80,
            "cooldown_sec": 1.0,
        }
    if action_id == "hop_server":
        return {
            "target": "focused",
            "cooldown_sec": 4.0,
        }
    if action_id == "rejoin":
        return {
            "target": "focused",
            "cooldown_sec": 4.0,
        }
    return {}


def _clamp_options(action_id: str, raw: dict[str, Any] | None) -> dict[str, Any]:
    defaults = _default_options_for(action_id)
    if not defaults:
        return {}
    src = raw if isinstance(raw, dict) else {}
    if action_id == "respawn":
        try:
            menu_ms = int(src.get("menu_delay_ms", defaults["menu_delay_ms"]))
        except (TypeError, ValueError):
            menu_ms = defaults["menu_delay_ms"]
        try:
            confirm_ms = int(src.get("confirm_delay_ms", defaults["confirm_delay_ms"]))
        except (TypeError, ValueError):
            confirm_ms = defaults["confirm_delay_ms"]
        try:
            cooldown = float(src.get("cooldown_sec", defaults["cooldown_sec"]))
        except (TypeError, ValueError):
            cooldown = defaults["cooldown_sec"]
        return {
            "menu_delay_ms": max(30, min(1000, menu_ms)),
            "confirm_delay_ms": max(30, min(1000, confirm_ms)),
            "cooldown_sec": round(max(0.3, min(10.0, cooldown)), 2),
        }
    if action_id in ("hop_server", "rejoin"):
        target = str(src.get("target", defaults["target"]) or defaults["target"]).strip().lower()
        if target not in ("focused", "selected"):
            target = "focused"
        try:
            cooldown = float(src.get("cooldown_sec", defaults["cooldown_sec"]))
        except (TypeError, ValueError):
            cooldown = defaults["cooldown_sec"]
        return {
            "target": target,
            "cooldown_sec": round(max(2.0, min(60.0, cooldown)), 1),
        }
    return {}


@dataclass
class HotkeyBinding:
    """User-configured binding for a single hotkey action."""

    key: str = ""
    enabled: bool = True
    double_press: bool = False
    options: dict[str, Any] = field(default_factory=dict)

    def to_dict(self, action_id: str | None = None) -> dict[str, Any]:
        adef = HOTKEY_ACTION_MAP.get(action_id or "")
        out: dict[str, Any] = {
            "key": normalize_binding(self.key),
            "enabled": True if (adef and not adef.can_disable) else bool(self.enabled),
        }
        if adef and adef.supports_double_press:
            out["double_press"] = bool(self.double_press)
        if action_id:
            opts = _clamp_options(action_id, self.options)
            out.update(opts)
        elif self.options:
            out.update(self.options)
        return out

    @classmethod
    def default_for(cls, action_id: str) -> HotkeyBinding:
        adef = HOTKEY_ACTION_MAP[action_id]
        return cls(
            key=adef.default_key,
            enabled=adef.default_enabled,
            double_press=adef.default_double_press,
            options=_default_options_for(action_id),
        )

    @classmethod
    def from_dict(cls, action_id: str, data: dict[str, Any] | None) -> HotkeyBinding:
        adef = HOTKEY_ACTION_MAP[action_id]
        if not isinstance(data, dict):
            return cls.default_for(action_id)
        raw_key = data.get("key", adef.default_key)
        norm_key = normalize_binding(str(raw_key) if raw_key is not None else "")
        if not adef.can_disable and not norm_key:
            norm_key = adef.default_key
        enabled = True if not adef.can_disable else bool(data.get("enabled", adef.default_enabled))
        double_press = (
            bool(data.get("double_press", adef.default_double_press))
            if adef.supports_double_press
            else False
        )
        opts = _clamp_options(action_id, data)
        return cls(
            key=norm_key,
            enabled=enabled,
            double_press=double_press,
            options=opts,
        )


@dataclass
class HotkeyConfig:
    """Complete mapping of all configurable hotkey bindings."""

    bindings: dict[str, HotkeyBinding] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for adef in HOTKEY_ACTIONS:
            if adef.id not in self.bindings:
                self.bindings[adef.id] = HotkeyBinding.default_for(adef.id)

    @classmethod
    def defaults(cls) -> HotkeyConfig:
        return cls(bindings={a.id: HotkeyBinding.default_for(a.id) for a in HOTKEY_ACTIONS})

    def get(self, action_id: str) -> HotkeyBinding:
        if action_id not in self.bindings and action_id in HOTKEY_ACTION_MAP:
            self.bindings[action_id] = HotkeyBinding.default_for(action_id)
        return self.bindings[action_id]

    def display(self, action_id: str) -> str:
        b = self.get(action_id)
        return display_binding(b.key)

    def to_respawn_config(self) -> RespawnHotkeyConfig:
        """Build a RespawnHotkeyConfig view from `hotkeys.respawn` for RespawnService."""
        b = self.get("respawn")
        opts = _clamp_options("respawn", b.options)
        return RespawnHotkeyConfig(
            enabled=bool(b.enabled and b.key),
            key=b.key or "shift",
            menu_delay_ms=int(opts["menu_delay_ms"]),
            confirm_delay_ms=int(opts["confirm_delay_ms"]),
            cooldown_sec=float(opts["cooldown_sec"]),
        )

    def apply_respawn_config(self, cfg: RespawnHotkeyConfig) -> None:
        """Sync a RespawnHotkeyConfig back into `hotkeys.respawn`."""
        d = cfg.to_dict()
        self.bindings["respawn"] = HotkeyBinding(
            key=normalize_binding(d["key"]),
            enabled=bool(d["enabled"]),
            double_press=False,
            options=_clamp_options("respawn", d),
        )

    def to_dict(self) -> dict[str, dict[str, Any]]:
        return {
            adef.id: self.get(adef.id).to_dict(adef.id)
            for adef in HOTKEY_ACTIONS
        }

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any] | None,
        *,
        legacy_respawn: dict[str, Any] | None = None,
    ) -> HotkeyConfig:
        if isinstance(data, dict):
            bindings = {
                adef.id: HotkeyBinding.from_dict(adef.id, data.get(adef.id))
                for adef in HOTKEY_ACTIONS
            }
            return cls(bindings=bindings)

        cfg = cls.defaults()
        if isinstance(legacy_respawn, dict):
            # Migrate old accounts.json "respawn_hotkey" into hotkeys.respawn
            rc = RespawnHotkeyConfig.from_dict(legacy_respawn)
            cfg.apply_respawn_config(rc)
        return cfg
