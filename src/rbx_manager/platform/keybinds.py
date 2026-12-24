"""Key/chord normalization, pynput/Tk conversion, and generalized hotkey conflict engine."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from core.models import AppSettings, FarmRule, HOTBAR_KEYS, SwitchHitConfig


@dataclass(frozen=True)
class KeyConflict:
    """Describes one binding or reserved rule that overlaps with a candidate hotkey."""

    key: str
    source_label: str


MODIFIER_ORDER: tuple[str, ...] = ("ctrl", "alt", "shift", "win")
MODIFIER_KEYS: frozenset[str] = frozenset(MODIFIER_ORDER)

_KEY_ALIASES: dict[str, str] = {
    " ": "space",
    "spacebar": "space",
    "shift_l": "shift",
    "shift_r": "shift",
    "lshift": "shift",
    "rshift": "shift",
    "left shift": "shift",
    "right shift": "shift",
    "shift": "shift",
    "ctrl_l": "ctrl",
    "ctrl_r": "ctrl",
    "control_l": "ctrl",
    "control_r": "ctrl",
    "lctrl": "ctrl",
    "rctrl": "ctrl",
    "control": "ctrl",
    "ctrl": "ctrl",
    "alt_l": "alt",
    "alt_r": "alt",
    "alt_gr": "alt",
    "lalt": "alt",
    "ralt": "alt",
    "menu": "alt",
    "alt": "alt",
    "return": "enter",
    "kp_enter": "enter",
    "enter": "enter",
    "escape": "esc",
    "esc": "esc",
    "back_space": "backspace",
    "backspace": "backspace",
    "bs": "backspace",
    "iso_left_tab": "tab",
    "tab": "tab",
    "slash": "/",
    "kp_divide": "/",
    "grave": "`",
    "quoteleft": "`",
    "asciitilde": "`",
    "~": "`",
    "minus": "-",
    "kp_subtract": "-",
    "equal": "=",
    "equals": "=",
    "plus": "+",
    "kp_add": "+",
    "bracketleft": "[",
    "bracketright": "]",
    "backslash": "\\",
    "semicolon": ";",
    "apostrophe": "'",
    "comma": ",",
    "period": ".",
    "prior": "page_up",
    "pageup": "page_up",
    "page_up": "page_up",
    "next": "page_down",
    "pagedown": "page_down",
    "page_down": "page_down",
    "caps_lock": "caps_lock",
    "capslock": "caps_lock",
    "num_lock": "num_lock",
    "scroll_lock": "scroll_lock",
    "cmd": "win",
    "cmd_l": "win",
    "cmd_r": "win",
    "win_l": "win",
    "win_r": "win",
    "super_l": "win",
    "super_r": "win",
    "meta_l": "win",
    "meta_r": "win",
    "ins": "insert",
    "del": "delete",
}

_VK_TO_NAME: dict[int, str] = {
    0x08: "backspace",
    0x09: "tab",
    0x0D: "enter",
    0x10: "shift",
    0x11: "ctrl",
    0x12: "alt",
    0x14: "caps_lock",
    0x1B: "esc",
    0x20: "space",
    0x21: "page_up",
    0x22: "page_down",
    0x23: "end",
    0x24: "home",
    0x25: "left",
    0x26: "up",
    0x27: "right",
    0x28: "down",
    0x2D: "insert",
    0x2E: "delete",
    0x5B: "win",
    0x5C: "win",
    0xA0: "shift",
    0xA1: "shift",
    0xA2: "ctrl",
    0xA3: "ctrl",
    0xA4: "alt",
    0xA5: "alt",
    0xBA: ";",
    0xBB: "=",
    0xBC: ",",
    0xBD: "-",
    0xBE: ".",
    0xBF: "/",
    0xC0: "`",
    0xDB: "[",
    0xDC: "\\",
    0xDD: "]",
    0xDE: "'",
}

_DISPLAY_LABELS: dict[str, str] = {
    "shift": "SHIFT",
    "ctrl": "CTRL",
    "alt": "ALT",
    "esc": "ESC",
    "enter": "ENTER",
    "space": "SPACE",
    "tab": "TAB",
    "backspace": "BACKSPACE",
    "caps_lock": "CAPS LOCK",
    "num_lock": "NUM LOCK",
    "scroll_lock": "SCROLL LOCK",
    "page_up": "PAGE UP",
    "page_down": "PAGE DOWN",
    "win": "WIN",
    "up": "UP",
    "down": "DOWN",
    "left": "LEFT",
    "right": "RIGHT",
}

_MOD_DISPLAY_LABELS: dict[str, str] = {
    "ctrl": "Ctrl",
    "alt": "Alt",
    "shift": "Shift",
    "win": "Win",
}

RESPAWN_SEQUENCE_KEYS: frozenset[str] = frozenset({"esc", "r", "enter"})

ROBLOX_RESERVED_KEYS: dict[str, str] = {
    "/": "Roblox reserved key (Chat)",
    "tab": "Roblox reserved key (Player list)",
    "f9": "Roblox reserved key (Developer console)",
    "f11": "Roblox reserved key (Fullscreen)",
    "backspace": "Roblox reserved key (Drop tool)",
    "`": "Roblox reserved key (Backpack)",
}

ROBLOX_MOVEMENT_KEYS: frozenset[str] = frozenset(
    {"w", "a", "s", "d", "space", "up", "down", "left", "right", "i", "o"}
)

SYSTEM_RESERVED_KEYS: dict[str, str] = {
    "win": "Windows system key (Start Menu)",
}

SYSTEM_BLOCKED_CHORDS: dict[tuple[frozenset[str], str], str] = {
    (frozenset({"alt"}), "f4"): "Windows system shortcut (Alt+F4)",
    (frozenset({"alt"}), "tab"): "Windows system shortcut (Alt+Tab)",
    (frozenset({"ctrl"}), "esc"): "Windows system shortcut (Ctrl+Esc)",
    (frozenset({"ctrl", "alt"}), "delete"): "Windows system shortcut (Ctrl+Alt+Del)",
}


def normalize_key_name(raw: str | None) -> str:
    """Normalize a single key name or alias into canonical lowercase form."""
    if raw is None:
        return ""
    if raw == " ":
        return "space"
    s = str(raw).strip().lower()
    if not s:
        return ""
    return _KEY_ALIASES.get(s, s)


def parse_binding(raw: str | None) -> tuple[frozenset[str], str]:
    """Parse a binding string like 'ctrl+shift+h' or 'f5' into (modifiers, main_key)."""
    if raw is None:
        return frozenset(), ""
    s = str(raw).strip()
    if not s:
        return frozenset(), ""
    if s == "+":
        return frozenset(), "+"

    # Support trailing literal '+' such as 'ctrl++'
    has_trailing_plus = s.endswith("++")
    if has_trailing_plus:
        prefix = s[:-2]
        raw_parts = [p for p in prefix.split("+") if p.strip()]
        raw_parts.append("+")
    else:
        raw_parts = [p for p in s.split("+") if p.strip()]

    if not raw_parts:
        return frozenset(), ""

    norm_parts = [normalize_key_name(p) for p in raw_parts]
    norm_parts = [p for p in norm_parts if p]
    if not norm_parts:
        return frozenset(), ""

    if len(norm_parts) == 1:
        return frozenset(), norm_parts[0]

    main_key = norm_parts[-1]
    mods = {m for m in norm_parts[:-1] if m in MODIFIER_KEYS and m != main_key}
    return frozenset(mods), main_key


def format_binding(mods: Iterable[str], key: str | None) -> str:
    """Format (modifiers, main_key) into canonical lowercase string like 'ctrl+shift+h'."""
    norm_key = normalize_key_name(key)
    if not norm_key:
        return ""
    norm_mods = {normalize_key_name(m) for m in mods}
    ordered_mods = [m for m in MODIFIER_ORDER if m in norm_mods and m != norm_key]
    if not ordered_mods:
        return norm_key
    return "+".join([*ordered_mods, norm_key])


def normalize_binding(raw: str | None) -> str:
    """Canonicalize any single-key or chord binding string (empty -> '')."""
    mods, key = parse_binding(raw)
    return format_binding(mods, key)


def display_name(key: str | None) -> str:
    """Return a clean human-readable label for one key (e.g. 'shift' -> 'SHIFT')."""
    norm = normalize_key_name(key)
    if not norm:
        return "NONE"
    return _DISPLAY_LABELS.get(norm, norm.upper())


def display_binding(binding: str | None) -> str:
    """Return a clean human-readable label for a key or chord (e.g. 'Ctrl+Shift+H', 'F6', '—')."""
    mods, key = parse_binding(binding)
    if not key:
        return "—"
    if not mods:
        return display_name(key)
    parts = [_MOD_DISPLAY_LABELS[m] for m in MODIFIER_ORDER if m in mods]
    parts.append(display_name(key))
    return "+".join(parts)


def pynput_key_to_name(key: Any) -> str | None:
    """Convert a pynput keyboard.Key or keyboard.KeyCode into a canonical key name."""
    if key is None:
        return None

    name = getattr(key, "name", None)
    if isinstance(name, str) and name:
        norm = normalize_key_name(name)
        return norm or None

    # Prefer VK code for letters/digits first when Ctrl is held (Windows turns Ctrl+H into '\x08'),
    # and for non-ASCII keyboard layouts (e.g. Thai) so physical keys still match reliably.
    vk = getattr(key, "vk", None)
    if isinstance(vk, int):
        if 0x30 <= vk <= 0x39:  # 0-9
            return chr(vk)
        if 0x41 <= vk <= 0x5A:  # A-Z
            return chr(vk).lower()
        if 0x70 <= vk <= 0x7B:  # F1-F12
            return f"f{vk - 0x6F}"
        if vk in _VK_TO_NAME:
            return _VK_TO_NAME[vk]

    char = getattr(key, "char", None)
    if isinstance(char, str) and len(char) == 1 and 32 <= ord(char) <= 126:
        norm = normalize_key_name(char)
        if norm:
            return norm

    return None


def tk_event_modifiers(event: Any) -> frozenset[str]:
    """Extract active modifier keys ('ctrl', 'alt', 'shift') from a Tk event.state bitmask."""
    state = int(getattr(event, "state", 0) or 0)
    mods: set[str] = set()
    if state & 0x0004:  # ControlMask
        mods.add("ctrl")
    if state & 0x0001:  # ShiftMask
        mods.add("shift")
    if state & (0x20000 | 0x0008):  # Windows Alt (Mod1 / 0x20000)
        mods.add("alt")
    return frozenset(mods)


def tk_keysym_to_name(event: Any) -> str | None:
    """Convert a Tk <KeyPress> event (or raw keysym string) to a canonical key name."""
    if event is None:
        return None

    if isinstance(event, str):
        keysym = event
        keycode = None
        char = ""
    else:
        keysym = str(getattr(event, "keysym", "") or "")
        keycode = getattr(event, "keycode", None)
        char = str(getattr(event, "char", "") or "")

    if not keysym or keysym == "??":
        if isinstance(keycode, int):
            if 0x30 <= keycode <= 0x39:
                return chr(keycode)
            if 0x41 <= keycode <= 0x5A:
                return chr(keycode).lower()
            if 0x70 <= keycode <= 0x7B:
                return f"f{keycode - 0x6F}"
            if keycode in _VK_TO_NAME:
                return _VK_TO_NAME[keycode]
        if len(char) == 1 and 32 <= ord(char) <= 126:
            norm = normalize_key_name(char)
            return norm or None
        return None

    low = keysym.lower()
    if low in _KEY_ALIASES:
        return _KEY_ALIASES[low]

    if len(low) == 1 and (low.isalnum() or low in "`-=[]\\;',./"):
        return normalize_key_name(low)

    if low.startswith("f") and low[1:].isdigit():
        num = int(low[1:])
        if 1 <= num <= 12:
            return f"f{num}"

    if low in ("up", "down", "left", "right", "home", "end", "insert", "delete"):
        return low

    # Fallback to Windows VK code for non-Latin keyboard layouts or shifted symbols (e.g. Shift+1 -> 'exclam')
    if isinstance(keycode, int):
        if 0x30 <= keycode <= 0x39:
            return chr(keycode)
        if 0x41 <= keycode <= 0x5A:
            return chr(keycode).lower()
        if 0x70 <= keycode <= 0x7B:
            return f"f{keycode - 0x6F}"
        if keycode in _VK_TO_NAME:
            return _VK_TO_NAME[keycode]

    return None


def parse_key_sequence_keys(sequence_text: str | None) -> list[str]:
    """Extract all normalized key names referenced in a FarmRule.key_sequence string."""
    if not sequence_text:
        return []
    keys: list[str] = []
    seen: set[str] = set()
    for raw_tok in str(sequence_text).split(","):
        tok = raw_tok.strip()
        if not tok:
            continue
        parts = [p.strip() for p in tok.split(":")]
        if not parts:
            continue
        cmd = parts[0].lower()
        if cmd in ("press", "hold") and len(parts) >= 2:
            k = normalize_key_name(parts[1])
            if k and k not in seen:
                seen.add(k)
                keys.append(k)
    return keys


def find_conflicts(
    binding: str | None,
    *,
    action_id: str | None = None,
    all_bindings: dict[str, Any] | None = None,
    action_labels: dict[str, str] | None = None,
    allow_chord: bool = True,
    can_unbind: bool = True,
    app_settings: AppSettings | None = None,
    switch_hit: SwitchHitConfig | None = None,
    screen_rule: FarmRule | None = None,
) -> list[KeyConflict]:
    """Return every conflict for a candidate hotkey binding (empty list = valid).

    Rules enforced:
      1. Duplicate binding with another enabled action in `all_bindings`.
      2. Respawn sequence keys (bare Esc, R, Enter).
      3. Roblox reserved keys (bare /, Tab, F9, F11, Backspace, `).
      4. Roblox movement/camera keys (bare, or Shift+movement since Shift is sprint).
      5. Farm hotbar (1-0), Anti-AFK key, and Auto Screen Match rule keys (bare).
      6. System-blocked chords (Alt+F4, Alt+Tab, Ctrl+Esc, Ctrl+Alt+Del, Win+* / Win).
      7. Modifier chords disallowed for tap-alone actions (`allow_chord=False`).
    """
    mods, key = parse_binding(binding)
    norm = format_binding(mods, key)

    if not norm:
        if can_unbind:
            return []
        return [KeyConflict(key="", source_label="This hotkey cannot be left unbound")]

    conflicts: list[KeyConflict] = []
    seen_labels: set[str] = set()

    def _add(label: str) -> None:
        if label not in seen_labels:
            seen_labels.add(label)
            conflicts.append(KeyConflict(key=norm, source_label=label))

    # Rule 7: Chord not allowed for tap-alone actions
    if mods and not allow_chord:
        _add("Modifier chords are not allowed for tap-alone hotkeys")

    # Rule 6: System chords and Windows key
    if "win" in mods or key == "win":
        _add(SYSTEM_RESERVED_KEYS["win"])
    if (mods, key) in SYSTEM_BLOCKED_CHORDS:
        _add(SYSTEM_BLOCKED_CHORDS[(mods, key)])

    # Rule 1: Duplicate binding with another enabled action
    if all_bindings:
        for other_id, other_val in all_bindings.items():
            if action_id is not None and other_id == action_id:
                continue
            if isinstance(other_val, str):
                other_enabled = True
                other_key_str = other_val
            else:
                other_enabled = bool(getattr(other_val, "enabled", True))
                other_key_str = str(getattr(other_val, "key", "") or "")
            if not other_enabled:
                continue
            other_norm = normalize_binding(other_key_str)
            if other_norm and other_norm == norm:
                other_label = (action_labels or {}).get(other_id, other_id)
                _add(f"Duplicate hotkey with {other_label}")

    is_bare = not mods
    is_shift_only = mods == frozenset({"shift"})

    # Rule 2: Respawn sequence itself (bare keys)
    if is_bare and key in RESPAWN_SEQUENCE_KEYS:
        _add("Respawn sequence key (Esc → R → Enter)")

    # Rule 3: Roblox reserved keys (bare keys)
    if is_bare and key in ROBLOX_RESERVED_KEYS:
        _add(ROBLOX_RESERVED_KEYS[key])

    # Rule 4: Roblox core movement & camera keys (bare, or Shift+movement)
    if (is_bare or is_shift_only) and key in ROBLOX_MOVEMENT_KEYS:
        _add("Roblox movement / camera key")

    # Rule 5: Farm hotbar, Anti-AFK, and Screen rule keys (bare keys)
    if is_bare:
        if key in HOTBAR_KEYS:
            _add("Farm hotbar slot (1–0)")
        elif switch_hit is not None:
            for slot in switch_hit.valid_slots():
                if normalize_key_name(slot) == key:
                    _add("Farm hotbar slot (1–0)")
                    break

        if app_settings is not None:
            afk_key = normalize_key_name(getattr(app_settings, "anti_afk_key", ""))
            if afk_key and key == afk_key:
                _add("Farm Anti-AFK key")

        if screen_rule is not None:
            action_key = normalize_key_name(getattr(screen_rule, "action_key", ""))
            if action_key and key == action_key:
                _add("Farm rule action key (Auto Screen Match)")
            seq_keys = parse_key_sequence_keys(getattr(screen_rule, "key_sequence", ""))
            if key in seq_keys:
                _add("Farm rule key sequence (Auto Screen Match)")

    return conflicts


def find_all_conflicts(
    bindings: Any,
    *,
    app_settings: AppSettings | None = None,
    switch_hit: SwitchHitConfig | None = None,
    screen_rule: FarmRule | None = None,
) -> dict[str, list[KeyConflict]]:
    """Validate every enabled action in a HotkeyConfig or binding mapping.

    Returns a dict mapping each conflicting `action_id` to its non-empty list of KeyConflict.
    """
    from rbx_manager.platform.hotkey_registry import HOTKEY_ACTION_MAP

    binding_map: dict[str, Any] = (
        bindings.bindings if hasattr(bindings, "bindings") else dict(bindings)
    )
    labels = {aid: adef.label for aid, adef in HOTKEY_ACTION_MAP.items()}

    result: dict[str, list[KeyConflict]] = {}
    for aid, b in binding_map.items():
        adef = HOTKEY_ACTION_MAP.get(aid)
        can_disable = adef.can_disable if adef is not None else True
        allow_chord = adef.allow_chord if adef is not None else True

        enabled = True if not can_disable else bool(getattr(b, "enabled", True))
        if not enabled:
            continue

        key_str = b if isinstance(b, str) else str(getattr(b, "key", "") or "")
        conflicts = find_conflicts(
            key_str,
            action_id=aid,
            all_bindings=binding_map,
            action_labels=labels,
            allow_chord=allow_chord,
            can_unbind=can_disable,
            app_settings=app_settings,
            switch_hit=switch_hit,
            screen_rule=screen_rule,
        )
        if conflicts:
            result[aid] = conflicts
    return result
