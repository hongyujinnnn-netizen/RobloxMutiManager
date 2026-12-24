"""Unit tests for core.keybinds chord parsing, normalization, and conflict detection."""

from types import SimpleNamespace

from pynput import keyboard

from rbx_manager.platform.hotkey_registry import HotkeyBinding, HotkeyConfig
from rbx_manager.platform.keybinds import (
    display_binding,
    display_name,
    find_all_conflicts,
    find_conflicts,
    format_binding,
    normalize_binding,
    normalize_key_name,
    parse_binding,
    parse_key_sequence_keys,
    pynput_key_to_name,
    tk_event_modifiers,
    tk_keysym_to_name,
)
from rbx_manager.models import AppSettings, FarmRule
from rbx_manager.features.switch_hit.config import SwitchHitConfig


def test_normalize_aliases():
    assert normalize_key_name("Shift_L") == "shift"
    assert normalize_key_name("RSHIFT") == "shift"
    assert normalize_key_name("lshift") == "shift"
    assert normalize_key_name("Control_R") == "ctrl"
    assert normalize_key_name("lctrl") == "ctrl"
    assert normalize_key_name("Alt_L") == "alt"
    assert normalize_key_name("Return") == "enter"
    assert normalize_key_name("Escape") == "esc"
    assert normalize_key_name(" ") == "space"
    assert normalize_key_name("BackSpace") == "backspace"
    assert normalize_key_name("grave") == "`"
    assert normalize_key_name("slash") == "/"
    assert normalize_key_name("  F12 ") == "f12"
    assert normalize_key_name("") == ""
    assert normalize_key_name(None) == ""


def test_chord_parse_format_and_display_roundtrip():
    mods, key = parse_binding("Shift+Ctrl+H")
    assert mods == frozenset({"ctrl", "shift"})
    assert key == "h"
    assert format_binding(mods, key) == "ctrl+shift+h"
    assert normalize_binding("Shift+Control_L+H") == "ctrl+shift+h"
    assert display_binding("ctrl+shift+h") == "Ctrl+Shift+H"
    assert display_binding("alt+f5") == "Alt+F5"
    assert display_binding("f6") == "F6"
    assert display_binding("shift") == "SHIFT"
    assert display_binding("") == "—"
    assert display_name("caps_lock") == "CAPS LOCK"

    # Bare modifier parses as (empty mods, modifier key)
    assert parse_binding("Shift_L") == (frozenset(), "shift")
    assert format_binding(set(), "Shift_L") == "shift"


def test_pynput_and_tk_key_helpers():
    assert pynput_key_to_name(keyboard.Key.shift_l) == "shift"
    assert pynput_key_to_name(keyboard.Key.ctrl_l) == "ctrl"
    assert pynput_key_to_name(keyboard.Key.f5) == "f5"
    assert pynput_key_to_name(keyboard.KeyCode.from_char("h")) == "h"
    # Ctrl+H on Windows gives control char '\x08' with vk=0x48 -> must resolve to 'h'
    assert pynput_key_to_name(keyboard.KeyCode(vk=0x48, char="\x08")) == "h"
    # Non-ASCII layout fallback via VK code (0x47 == 'G')
    assert pynput_key_to_name(keyboard.KeyCode(vk=0x47, char="เ")) == "g"
    assert pynput_key_to_name(None) is None

    assert tk_keysym_to_name(SimpleNamespace(keysym="Shift_L", keycode=16, char="")) == "shift"
    assert tk_keysym_to_name(SimpleNamespace(keysym="Escape", keycode=27, char="")) == "esc"
    assert tk_keysym_to_name(SimpleNamespace(keysym="F5", keycode=116, char="")) == "f5"
    assert tk_keysym_to_name(SimpleNamespace(keysym="??", keycode=71, char="เ")) == "g"
    assert tk_keysym_to_name(SimpleNamespace(keysym="??", keycode=None, char="")) is None

    assert tk_event_modifiers(SimpleNamespace(state=0x0004 | 0x0001)) == frozenset({"ctrl", "shift"})
    assert tk_event_modifiers(SimpleNamespace(state=0x20000)) == frozenset({"alt"})
    assert tk_event_modifiers(SimpleNamespace(state=0)) == frozenset()


def test_parse_key_sequence_keys():
    assert parse_key_sequence_keys("hold:e:1.2, wait:0.25, press:q, click") == ["e", "q"]
    assert parse_key_sequence_keys("hold:Shift_L:0.5, press:Return") == ["shift", "enter"]
    assert parse_key_sequence_keys("") == []


def test_default_hotkey_config_has_zero_conflicts():
    cfg = HotkeyConfig.defaults()
    conflicts = find_all_conflicts(
        cfg,
        app_settings=AppSettings(),
        switch_hit=SwitchHitConfig(),
        screen_rule=FarmRule(),
    )
    assert conflicts == {}


def test_duplicate_detection_between_actions():
    cfg = HotkeyConfig.defaults()
    # Give Rejoin the same key F5 as Hop Server and enable it
    cfg.bindings["rejoin"] = HotkeyBinding(key="f5", enabled=True, double_press=True)
    conflicts = find_all_conflicts(cfg, app_settings=AppSettings(), switch_hit=SwitchHitConfig())
    assert "hop_server" in conflicts
    assert "rejoin" in conflicts
    assert any("Rejoin Server" in c.source_label for c in conflicts["hop_server"])
    assert any("Hop Server" in c.source_label for c in conflicts["rejoin"])

    # If Rejoin is disabled, F5 on Hop Server no longer conflicts
    cfg.bindings["rejoin"].enabled = False
    conflicts2 = find_all_conflicts(cfg, app_settings=AppSettings(), switch_hit=SwitchHitConfig())
    assert conflicts2 == {}


def test_chords_allowed_for_movement_except_shift_wasd():
    app_settings = AppSettings()
    switch_hit = SwitchHitConfig()
    screen_rule = FarmRule()

    # Bare movement & hotbar keys are blocked
    for bare in ("w", "a", "s", "d", "space", "1", "0", "r", "esc", "enter", "tab", "f9", "f11", "/", "`"):
        assert find_conflicts(
            bare, app_settings=app_settings, switch_hit=switch_hit, screen_rule=screen_rule
        ), f"Expected bare '{bare}' to be blocked"

    # Ctrl/Alt chords with movement or hotbar keys ARE allowed
    for chord in ("ctrl+w", "ctrl+h", "alt+f5", "ctrl+shift+j", "ctrl+1", "alt+space"):
        assert (
            find_conflicts(
                chord, app_settings=app_settings, switch_hit=switch_hit, screen_rule=screen_rule
            )
            == []
        ), f"Expected chord '{chord}' to be allowed"

    # Exception: Shift+movement IS blocked because Shift is often sprint
    for sprint_chord in ("shift+w", "shift+a", "shift+s", "shift+d", "shift+space"):
        cs = find_conflicts(sprint_chord, app_settings=app_settings)
        assert any("movement" in c.source_label.lower() for c in cs), f"Expected '{sprint_chord}' blocked"


def test_system_chords_blocked():
    for bad in ("alt+f4", "alt+tab", "ctrl+esc", "ctrl+alt+delete", "win", "win+h", "ctrl+win+f5"):
        cs = find_conflicts(bad)
        assert cs, f"Expected system shortcut '{bad}' to be blocked"


def test_chord_rejected_for_tap_alone_actions():
    cs = find_conflicts("ctrl+g", allow_chord=False)
    assert any("tap-alone" in c.source_label.lower() for c in cs)
    assert find_conflicts("g", allow_chord=False) == []


def test_unbound_behavior():
    assert find_conflicts("", can_unbind=True) == []
    cs = find_conflicts("", can_unbind=False)
    assert cs and any("unbound" in c.source_label.lower() for c in cs)


def test_multiple_conflicts_all_reported():
    cfg = HotkeyConfig.defaults()
    cfg.bindings["farm_toggle"].key = "r"
    app_settings = AppSettings(anti_afk_key="r")
    screen_rule = FarmRule(action_key="r", key_sequence="press:r")

    conflicts = find_conflicts(
        "R",
        action_id="hop_server",
        all_bindings=cfg.bindings,
        action_labels={"farm_toggle": "Start / Stop Farm"},
        app_settings=app_settings,
        screen_rule=screen_rule,
    )
    labels = [c.source_label for c in conflicts]
    assert len(labels) == 5
    assert any("Duplicate" in s for s in labels)
    assert any("Respawn sequence" in s for s in labels)
    assert any("Anti-AFK" in s for s in labels)
    assert any("action key" in s for s in labels)
    assert any("key sequence" in s for s in labels)
