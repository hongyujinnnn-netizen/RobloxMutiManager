"""Unit tests for HotkeyConfig, Storage migration, GlobalHotkeyManager, RespawnService, and FarmController."""

from __future__ import annotations

import json
from types import SimpleNamespace

from pynput import keyboard

from rbx_manager.platform.hotkey_registry import HotkeyBinding, HotkeyConfig
from rbx_manager.platform.hotkeys import ArmedBinding, GlobalHotkeyManager, LLKHF_INJECTED, LLKHF_LOWER_IL_INJECTED
from rbx_manager.models import AppSettings, RespawnHotkeyConfig
from rbx_manager.farm.respawn import RespawnService
from rbx_manager.farm.controller import FarmController
from rbx_manager.storage.app_storage import Storage


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.t = start

    def now(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


class _FakeController:
    def __init__(self, *, fail_on: str | None = None) -> None:
        self.events: list[tuple[str, str]] = []
        self.fail_on = fail_on

    def release_all(self, extra_keys=()) -> None:
        self.events.append(("release_all", ""))

    def press_key(self, key: str, tap_duration: float = 0.06, stop_event=None) -> bool:
        if self.fail_on == key:
            raise RuntimeError(f"boom on {key}")
        self.events.append(("press_key", key))
        return True


def test_hotkey_config_defaults_clamping_and_respawn_view():
    cfg = HotkeyConfig.from_dict(
        {
            "farm_toggle": {"key": "Ctrl+F6", "enabled": True},
            "farm_estop": {"key": "", "enabled": False},  # cannot disable/unbind estop -> restored
            "respawn": {
                "key": "  G ",
                "enabled": True,
                "menu_delay_ms": 5,
                "confirm_delay_ms": 9999,
                "cooldown_sec": 0.01,
            },
            "hop_server": {"key": "f5", "enabled": True, "double_press": False, "target": "selected", "cooldown_sec": 999},
            "rejoin": {"key": "ctrl+j", "enabled": True, "double_press": True, "target": "bogus", "cooldown_sec": 1},
        }
    )
    assert cfg.get("farm_toggle").key == "ctrl+f6"
    assert cfg.display("farm_toggle") == "Ctrl+F6"
    assert cfg.get("farm_estop").enabled is True
    assert cfg.get("farm_estop").key == "f8"

    rc = cfg.to_respawn_config()
    assert rc.key == "g"
    assert rc.menu_delay_ms == 30
    assert rc.confirm_delay_ms == 1000
    assert rc.cooldown_sec == 0.3

    hop = cfg.get("hop_server")
    assert hop.double_press is False
    assert hop.options["target"] == "selected"
    assert hop.options["cooldown_sec"] == 60.0

    rej = cfg.get("rejoin")
    assert rej.options["target"] == "focused"
    assert rej.options["cooldown_sec"] == 2.0


def test_storage_migrates_legacy_respawn_hotkey_and_saves_hotkeys(tmp_path):
    data_file = tmp_path / "accounts.json"
    # Legacy accounts.json with old respawn_hotkey and no hotkeys key
    data_file.write_text(
        json.dumps(
            {
                "version": 2,
                "accounts": [],
                "theme": "dark",
                "respawn_hotkey": {
                    "enabled": False,
                    "key": "g",
                    "menu_delay_ms": 150,
                    "confirm_delay_ms": 90,
                    "cooldown_sec": 2.5,
                },
            }
        ),
        encoding="utf-8",
    )
    st = Storage(path=data_file)
    st.load()
    assert st.theme == "dark"
    assert st.respawn_hotkey.enabled is False
    assert st.respawn_hotkey.key == "g"
    assert st.respawn_hotkey.menu_delay_ms == 150
    assert st.hotkeys.get("hop_server").key == "f5"
    assert st.hotkeys.get("hop_server").double_press is False

    # Modify hop hotkey and save -> writes "hotkeys", omits legacy "respawn_hotkey"
    st.hotkeys.get("hop_server").key = "ctrl+h"
    st._vault_locked = True
    st.save()

    raw = json.loads(data_file.read_text(encoding="utf-8"))
    assert "hotkeys" in raw
    assert "respawn_hotkey" not in raw
    assert raw["hotkeys"]["hop_server"]["key"] == "ctrl+h"
    assert raw["hotkeys"]["respawn"]["key"] == "g"

    st2 = Storage(path=data_file)
    st2.load()
    assert st2.hotkeys.get("hop_server").key == "ctrl+h"
    assert st2.respawn_hotkey.key == "g"


def test_dispatcher_chords_double_press_tap_injected_and_live_rebind():
    clock = _FakeClock()
    fired: list[tuple[str, str]] = []

    def _on_action(aid: str, phase: str = "fire") -> None:
        fired.append((aid, phase))

    mgr = GlobalHotkeyManager(
        on_action=_on_action,
        bindings={
            "farm_toggle": ArmedBinding.from_binding("farm_toggle", "ctrl+f6", trigger="press"),
            "farm_estop": ArmedBinding.from_binding("farm_estop", "f8", trigger="press"),
            "respawn": ArmedBinding.from_binding("respawn", "shift", trigger="tap"),
            "hop_server": ArmedBinding.from_binding("hop_server", "f5", trigger="press", double_press=True),
        },
        tap_max_sec=0.35,
        double_press_window_sec=0.40,
        monotonic_fn=clock.now,
    )

    # 1. Chord Ctrl+F6: bare F6 does NOT fire; Ctrl+F6 DOES fire
    mgr._handle_press(keyboard.Key.f6)
    mgr._handle_release(keyboard.Key.f6)
    assert fired == []

    mgr._handle_press(keyboard.Key.ctrl_l)
    mgr._handle_press(keyboard.Key.f6)
    mgr._handle_release(keyboard.Key.f6)
    mgr._handle_release(keyboard.Key.ctrl_l)
    assert fired == [("farm_toggle", "fire")]

    # 2. Double-press F5: 1st press arms; 2nd press within 400 ms fires
    clock.advance(1.0)
    mgr._handle_press(keyboard.Key.f5)
    # OS key-repeat while holding F5 must NOT trigger 2nd press
    clock.advance(0.05)
    mgr._handle_press(keyboard.Key.f5)
    mgr._handle_release(keyboard.Key.f5)
    assert fired[-1] == ("hop_server", "armed")

    clock.advance(0.15)
    mgr._handle_press(keyboard.Key.f5)
    mgr._handle_release(keyboard.Key.f5)
    assert fired[-1] == ("hop_server", "fire")

    # 3. Double-press timeout: 2nd press after 500 ms only re-arms (does NOT fire)
    clock.advance(1.0)
    mgr._handle_press(keyboard.Key.f5)
    mgr._handle_release(keyboard.Key.f5)
    assert fired[-1] == ("hop_server", "armed")
    clock.advance(0.50)
    mgr._handle_press(keyboard.Key.f5)
    mgr._handle_release(keyboard.Key.f5)
    assert fired[-1] == ("hop_server", "armed")

    # 4. Tap-alone Shift: clean tap fires; hold > 350 ms ignored; Shift+A rejected; walking W + Shift tap fires
    clock.advance(1.0)
    count_before = len(fired)
    mgr._handle_press(keyboard.Key.shift_l)
    clock.advance(0.08)
    mgr._handle_release(keyboard.Key.shift_l)
    assert fired[count_before:] == [("respawn", "fire")]

    clock.advance(1.0)
    count_before = len(fired)
    mgr._handle_press(keyboard.Key.shift_l)
    clock.advance(0.45)
    mgr._handle_release(keyboard.Key.shift_l)
    assert fired[count_before:] == []

    clock.advance(1.0)
    mgr._handle_press(keyboard.Key.shift_l)
    clock.advance(0.03)
    mgr._handle_press(keyboard.KeyCode.from_char("A"))
    mgr._handle_release(keyboard.KeyCode.from_char("A"))
    mgr._handle_release(keyboard.Key.shift_l)
    assert fired[count_before:] == []

    clock.advance(1.0)
    mgr._handle_press(keyboard.KeyCode.from_char("w"))
    clock.advance(0.10)
    mgr._handle_press(keyboard.Key.shift_l)
    clock.advance(0.03)
    mgr._handle_press(keyboard.KeyCode.from_char("w"))  # OS key repeat for W
    clock.advance(0.05)
    mgr._handle_release(keyboard.Key.shift_l)
    mgr._handle_release(keyboard.KeyCode.from_char("w"))
    assert fired[count_before:] == [("respawn", "fire")]

    # 5. Injected events ignored
    assert mgr._win32_event_filter(0x0100, SimpleNamespace(flags=LLKHF_INJECTED)) is False
    assert mgr._win32_event_filter(0x0100, SimpleNamespace(flags=LLKHF_LOWER_IL_INJECTED)) is False
    assert mgr._win32_event_filter(0x0100, SimpleNamespace(flags=0)) is True

    clock.advance(1.0)
    count_before = len(fired)
    mgr._handle_press(keyboard.Key.f8, injected=True)
    mgr._handle_release(keyboard.Key.f8, injected=True)
    assert fired[count_before:] == []

    # 6. Live set_bindings switches hop to Ctrl+H and disarms old F5
    clock.advance(1.0)
    mgr.set_bindings(
        {"hop_server": ArmedBinding.from_binding("hop_server", "ctrl+h", trigger="press", double_press=False)}
    )
    mgr._handle_press(keyboard.Key.f5)
    mgr._handle_release(keyboard.Key.f5)
    assert fired[count_before:] == []

    mgr._handle_press(keyboard.Key.ctrl_l)
    mgr._handle_press(keyboard.KeyCode(vk=0x48, char="\x08"))
    mgr._handle_release(keyboard.KeyCode(vk=0x48, char="\x08"))
    mgr._handle_release(keyboard.Key.ctrl_l)
    assert fired[count_before:] == [("hop_server", "fire")]

    # 7. Capture suppression blocks all actions
    clock.advance(1.0)
    count_before = len(fired)
    mgr.set_capture_suppressed(True)
    mgr._handle_press(keyboard.Key.ctrl_l)
    mgr._handle_press(keyboard.KeyCode(vk=0x48, char="\x08"))
    mgr._handle_release(keyboard.KeyCode(vk=0x48, char="\x08"))
    mgr._handle_release(keyboard.Key.ctrl_l)
    assert fired[count_before:] == []


def test_respawn_service_guards_sequence_and_pause_resume():
    clock = _FakeClock()
    sleeps: list[float] = []
    ctrl = _FakeController()
    focused = [False]
    farm_events: list[str] = []

    def _sleep(dt: float) -> None:
        sleeps.append(dt)
        clock.advance(dt)

    svc = RespawnService(
        controller=ctrl,
        is_focused_fn=lambda: focused[0],
        pause_farm_fn=lambda: (farm_events.append("pause"), True)[1],
        resume_farm_fn=lambda: farm_events.append("resume"),
        sleep_fn=_sleep,
        monotonic_fn=clock.now,
    )
    cfg = RespawnHotkeyConfig(enabled=True, key="shift", menu_delay_ms=120, confirm_delay_ms=80, cooldown_sec=1.0)

    res = svc.trigger(cfg, blocking=True)
    assert res is not None and not res.triggered and res.reason == "not_focused"

    focused[0] = True
    res = svc.trigger(RespawnHotkeyConfig(enabled=False), blocking=True)
    assert res is not None and not res.triggered and res.reason == "disabled"

    res = svc.trigger(cfg, blocking=True)
    assert res is not None and res.triggered and res.reason == "ok"
    assert farm_events == ["pause", "resume"]
    assert ctrl.events == [
        ("release_all", ""),
        ("press_key", "esc"),
        ("press_key", "r"),
        ("press_key", "enter"),
    ]
    assert sleeps == [0.03, 0.12, 0.08]

    res2 = svc.trigger(cfg, blocking=True)
    assert res2 is not None and not res2.triggered and res2.reason == "cooldown"

    clock.advance(1.0)
    res3 = svc.trigger(cfg, blocking=True)
    assert res3 is not None and res3.triggered

    err_ctrl = _FakeController(fail_on="r")
    err_farm: list[str] = []
    err_svc = RespawnService(
        controller=err_ctrl,
        is_focused_fn=lambda: True,
        pause_farm_fn=lambda: (err_farm.append("pause"), True)[1],
        resume_farm_fn=lambda: err_farm.append("resume"),
        sleep_fn=_sleep,
        monotonic_fn=clock.now,
    )
    err_res = err_svc.trigger(cfg, blocking=True)
    assert err_res is not None and not err_res.triggered and err_res.reason.startswith("error:")
    assert err_farm == ["pause", "resume"]
    assert not err_svc.is_busy


def test_farm_controller_revalidates_hotkeys_on_farm_and_duplicate_conflicts():
    events: list[tuple] = []
    fc = FarmController(lambda *args: events.append(args), enable_hotkeys=False)
    assert fc.available

    # Defaults have no conflicts and arm farm_toggle, farm_estop, respawn, hop_server
    cfg = HotkeyConfig.defaults()
    assert fc.update_hotkeys(cfg, emit_conflicts=False) == {}
    armed = fc._build_armed_bindings()
    assert set(armed.keys()) == {"farm_toggle", "farm_estop", "respawn", "hop_server"}

    # Changing Farm Anti-AFK key to 'shift' disarms respawn & posts hotkey_conflicts
    fc.settings = AppSettings(anti_afk_key="shift")
    fc.push_config()
    assert "respawn" in fc.get_hotkey_conflicts()
    assert "respawn" not in fc._build_armed_bindings()
    conflict_msgs = [e for e in events if e[0] == "hotkey_conflicts"]
    assert conflict_msgs and "respawn" in conflict_msgs[-1][1]

    # Restoring Anti-AFK key back to 'space' re-arms respawn
    fc.settings = AppSettings(anti_afk_key="space")
    fc.push_config()
    assert fc.get_hotkey_conflicts() == {}
    assert "respawn" in fc._build_armed_bindings()

    # Duplicate key F5 on both hop_server and rejoin disarms BOTH
    dup_cfg = HotkeyConfig.defaults()
    dup_cfg.bindings["rejoin"] = HotkeyBinding(key="f5", enabled=True, double_press=True)
    dup_conflicts = fc.update_hotkeys(dup_cfg, emit_conflicts=False)
    assert "hop_server" in dup_conflicts and "rejoin" in dup_conflicts
    armed_dup = fc._build_armed_bindings()
    assert "hop_server" not in armed_dup and "rejoin" not in armed_dup


def test_stale_modifier_missed_keyup_bare_alt_and_shift_f5():
    clock = _FakeClock()
    fired: list[tuple[str, str]] = []
    physically_down: set[str] = set()

    mgr = GlobalHotkeyManager(
        on_action=lambda aid, phase="fire": fired.append((aid, phase)),
        bindings={
            "hop_server": ArmedBinding.from_binding("hop_server", "f5", trigger="press", double_press=False),
            "farm_estop": ArmedBinding.from_binding("farm_estop", "f8", trigger="press", double_press=False),
        },
        monotonic_fn=clock.now,
        key_state_fn=lambda k: (k in physically_down),
    )

    # 1. Simulate Alt+Tab where Windows swallowed Alt's WM_KEYUP
    physically_down.add("alt")
    mgr._handle_press(keyboard.Key.alt_l)
    # Alt is physically released during task switch, but _handle_release was never delivered
    physically_down.clear()
    clock.advance(0.5)

    # Pressing F5 must prune stale 'alt' and fire hop_server!
    physically_down.add("f5")
    mgr._handle_press(keyboard.Key.f5)
    assert fired == [("hop_server", "fire")]

    # 2. Simulate Roblox closing mid-keypress so F5's own WM_KEYUP was swallowed
    physically_down.clear()
    clock.advance(1.5)  # > 1.2s repeat watchdog
    physically_down.add("f5")
    mgr._handle_press(keyboard.Key.f5)
    mgr._handle_release(keyboard.Key.f5)
    physically_down.clear()
    assert fired == [("hop_server", "fire"), ("hop_server", "fire")]

    # 3. Holding Shift (sprinting in Roblox) + pressing F5 or F8 still fires!
    clock.advance(1.0)
    physically_down.add("shift")
    mgr._handle_press(keyboard.Key.shift_l)
    physically_down.add("f5")
    mgr._handle_press(keyboard.Key.f5)
    mgr._handle_release(keyboard.Key.f5)
    physically_down.discard("f5")
    mgr._handle_release(keyboard.Key.shift_l)
    physically_down.clear()
    assert len(fired) == 3 and fired[-1] == ("hop_server", "fire")

    # 4. Bare 'alt' bound to hop_server auto-upgrades to tap-alone:
    #    Alt+Tab does NOT fire, tapping Alt alone DOES fire (including AltGr synthetic LCtrl)!
    clock.advance(1.0)
    fired.clear()
    mgr.set_bindings(
        {"hop_server": ArmedBinding.from_binding("hop_server", "alt", trigger="press", double_press=False)}
    )
    assert mgr.get_bindings()["hop_server"].trigger == "tap"

    # Alt+Tab -> tainted by Tab -> must NOT fire
    physically_down.add("alt")
    mgr._handle_press(keyboard.Key.alt_l)
    clock.advance(0.05)
    physically_down.add("tab")
    mgr._handle_press(keyboard.Key.tab)
    mgr._handle_release(keyboard.Key.tab)
    physically_down.discard("tab")
    mgr._handle_release(keyboard.Key.alt_l)
    physically_down.clear()
    assert fired == []

    # Clean AltGr tap (Windows injects synthetic LCtrl + RAlt) -> DOES fire
    clock.advance(1.0)
    physically_down.update({"ctrl", "alt"})
    mgr._handle_press(keyboard.Key.ctrl_l)
    mgr._handle_press(keyboard.Key.alt_gr)
    clock.advance(0.08)
    mgr._handle_release(keyboard.Key.ctrl_l)
    mgr._handle_release(keyboard.Key.alt_gr)
    physically_down.clear()
    assert fired == [("hop_server", "fire")]


def test_detect_latest_roblox_session_from_log(tmp_path, monkeypatch):
    from rbx_manager.roblox import launcher

    logs_dir = tmp_path / "AppData" / "Local" / "Roblox" / "logs"
    logs_dir.mkdir(parents=True)

    # CrashHandler log should be ignored even if newer
    player_log = logs_dir / "0.751.0_20261221T063049Z_Player_36C48_last.log"
    player_log.write_text(
        "2026-12-21T06:30:51.441Z [FLog::Output] ! Joining game '01e18bd2-2bdd-43d2-a6f2-938ee6795e49' place 107778070777162 at 10.33.0.218\n"
        "2026-12-21T06:30:51.442Z [FLog::GameJoinLoadTime] Report game_join_loadtime: placeid:107778070777162, userid:11984419967,\n",
        encoding="utf-8",
    )
    crash_log = logs_dir / "0.751.0_20261221T063055Z_Player_DB708_CrashHandler_last.log"
    crash_log.write_text("crashhandler", encoding="utf-8")

    monkeypatch.setattr(launcher.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "AppData" / "Local"))

    info = launcher.detect_latest_roblox_session()
    assert info == {
        "user_id": 11984419967,
        "place_id": "107778070777162",
        "job_id": "01e18bd2-2bdd-43d2-a6f2-938ee6795e49",
    }
