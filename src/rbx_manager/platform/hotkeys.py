"""Global Windows hotkey dispatcher via pynput.

Supports single keys and modifier chords across configurable actions:
  - press: fires on key-down (optionally requiring double-press within 750 ms)
  - tap: fires on key-up only if tapped alone within 350 ms (used for Shift and any bare modifier)
  - verifies live Win32 physical key state via GetAsyncKeyState so missed key-up events
    (e.g. during Alt+Tab, UAC, or window close) never leave modifiers stuck
  - filters out software-injected SendInput events via WH_KEYBOARD_LL flags
"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
import sys
import threading
import time
from typing import Any, Callable

from pynput import keyboard

from rbx_manager.platform.keybinds import MODIFIER_KEYS, parse_binding, pynput_key_to_name

# Windows WH_KEYBOARD_LL flags identifying software-injected keystrokes (SendInput / keybd_event)
LLKHF_INJECTED = 0x00000010
LLKHF_LOWER_IL_INJECTED = 0x00000002
_INJECTED_MASK = LLKHF_INJECTED | LLKHF_LOWER_IL_INJECTED

_user32 = ctypes.windll.user32 if sys.platform == "win32" else None

_NAME_TO_VKS: dict[str, tuple[int, ...]] = {
    "shift": (0x10, 0xA0, 0xA1),
    "ctrl": (0x11, 0xA2, 0xA3),
    "alt": (0x12, 0xA4, 0xA5),
    "win": (0x5B, 0x5C),
    "esc": (0x1B,),
    "enter": (0x0D,),
    "space": (0x20,),
    "tab": (0x09,),
    "backspace": (0x08,),
    "caps_lock": (0x14,),
    "insert": (0x2D,),
    "delete": (0x2E,),
    "home": (0x24,),
    "end": (0x23,),
    "page_up": (0x21,),
    "page_down": (0x22,),
    "left": (0x25,),
    "up": (0x26,),
    "right": (0x27,),
    "down": (0x28,),
    ";": (0xBA,),
    "=": (0xBB,),
    ",": (0xBC,),
    "-": (0xBD,),
    ".": (0xBE,),
    "/": (0xBF,),
    "`": (0xC0,),
    "[": (0xDB,),
    "\\": (0xDC,),
    "]": (0xDD,),
    "'": (0xDE,),
}
for _i in range(1, 13):
    _NAME_TO_VKS[f"f{_i}"] = (0x6F + _i,)
for _c in "abcdefghijklmnopqrstuvwxyz":
    _NAME_TO_VKS[_c] = (ord(_c.upper()),)
for _d in "0123456789":
    _NAME_TO_VKS[_d] = (ord(_d),)

_FUNCTION_KEYS: frozenset[str] = frozenset(f"f{i}" for i in range(1, 13))


def _win32_is_key_down(key_name: str) -> bool | None:
    """Query physical key state via Win32 GetAsyncKeyState (None if key has no VK mapping)."""
    if _user32 is None:
        return None
    vks = _NAME_TO_VKS.get(key_name)
    if not vks:
        return None
    try:
        return any(bool(_user32.GetAsyncKeyState(vk) & 0x8000) for vk in vks)
    except Exception:
        return None


@dataclass(frozen=True)
class ArmedBinding:
    """One active, conflict-free binding registered with GlobalHotkeyManager."""

    action_id: str
    mods: frozenset[str]
    key: str
    trigger: str = "press"  # "press" | "tap"
    double_press: bool = False

    @classmethod
    def from_binding(
        cls,
        action_id: str,
        binding: str | None,
        *,
        trigger: str = "press",
        double_press: bool = False,
    ) -> ArmedBinding | None:
        mods, key = parse_binding(binding)
        if not key:
            return None
        # Any bare modifier key (Alt, Ctrl, Shift) must fire on tap-alone release so
        # combos like Alt+Tab, Ctrl+C, or Shift+W never trigger it on key-down.
        effective_trigger = "tap" if (not mods and key in MODIFIER_KEYS) else trigger
        return cls(
            action_id=action_id,
            mods=mods,
            key=key,
            trigger=effective_trigger,
            double_press=bool(double_press),
        )


class GlobalHotkeyManager:
    """Binding-driven global keyboard listener supporting chords, tap-alone, and double-press."""

    def __init__(
        self,
        on_action: Callable[..., None],
        *,
        bindings: dict[str, ArmedBinding] | None = None,
        tap_max_sec: float = 0.35,
        double_press_window_sec: float = 0.75,
        debounce_sec: float = 0.35,
        monotonic_fn: Callable[[], float] = time.monotonic,
        key_state_fn: Callable[[str], bool | None] | None = None,
    ) -> None:
        self._on_action = on_action
        self._tap_max_sec = max(0.05, float(tap_max_sec))
        self._double_press_window_sec = max(0.15, float(double_press_window_sec))
        self._debounce_sec = max(0.05, float(debounce_sec))
        self._monotonic = monotonic_fn
        self._custom_key_state_fn = key_state_fn

        self._lock = threading.Lock()
        self._listener: keyboard.Listener | None = None
        self._bindings: dict[str, ArmedBinding] = dict(bindings or {})
        self._capture_suppressed: bool = False

        self._pressed_keys: set[str] = set()
        self._last_press_event_at: dict[str, float] = {}
        self._last_fire: dict[str, float] = {}
        self._tap_down: dict[str, tuple[float, bool]] = {}  # action_id -> (down_t, tainted)
        self._double_armed: dict[str, float] = {}  # action_id -> first_press_t

    def set_bindings(self, bindings: dict[str, ArmedBinding]) -> None:
        """Replace active bindings live without restarting the listener."""
        with self._lock:
            self._bindings = dict(bindings)
            self._tap_down.clear()
            self._double_armed.clear()

    def get_bindings(self) -> dict[str, ArmedBinding]:
        with self._lock:
            return dict(self._bindings)

    def set_capture_suppressed(self, suppressed: bool) -> None:
        """Temporarily suppress global hotkeys while the Settings UI captures a new binding."""
        with self._lock:
            self._capture_suppressed = bool(suppressed)
            if suppressed:
                self._tap_down.clear()
                self._double_armed.clear()

    @staticmethod
    def _win32_event_filter(_msg: int, data: Any) -> bool:
        """Skip software-injected keyboard events (SendInput) at the Win32 hook level."""
        try:
            flags = int(getattr(data, "flags", 0))
            if (flags & _INJECTED_MASK) != 0:
                return False
        except Exception:
            pass
        return True

    def start(self) -> None:
        if self._listener is not None:
            return
        self._listener = keyboard.Listener(
            on_press=self._handle_press,
            on_release=self._handle_release,
            win32_event_filter=self._win32_event_filter,
        )
        self._listener.daemon = True
        self._listener.start()

    def stop(self) -> None:
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
            self._listener = None
        with self._lock:
            self._pressed_keys.clear()
            self._last_press_event_at.clear()
            self._tap_down.clear()
            self._double_armed.clear()

    def _prune_stale_pressed_keys(self, incoming_key: str, now: float) -> None:
        """Drop keys whose WM_KEYUP was swallowed by Windows (e.g. Alt+Tab, UAC, window close)."""
        if not self._pressed_keys:
            return

        checker = self._custom_key_state_fn
        if checker is None and self._listener is not None:
            checker = _win32_is_key_down

        stale: list[str] = []
        for k in list(self._pressed_keys):
            if k == incoming_key:
                # Windows OS key-repeat arrives every ~30-50 ms (max repeat delay <= 1.0 s).
                # If > 1.2 s elapsed with no repeat, the previous key-up was lost.
                last_evt = self._last_press_event_at.get(k)
                if last_evt is not None and (now - last_evt) > 1.2:
                    stale.append(k)
                continue
            if checker is not None:
                state = checker(k)
                if state is False:
                    stale.append(k)

        for k in stale:
            self._pressed_keys.discard(k)
            self._last_press_event_at.pop(k, None)
            for aid, ab in list(self._bindings.items()):
                if ab.trigger == "tap" and ab.key == k:
                    self._tap_down.pop(aid, None)

    def _can_fire(self, action_id: str, now: float) -> bool:
        last = self._last_fire.get(action_id)
        if last is not None and (now - last) < self._debounce_sec:
            return False
        self._last_fire[action_id] = now
        return True

    def _trigger_or_arm_double(
        self,
        aid: str,
        double_press: bool,
        now: float,
        to_emit: list[tuple[str, str]],
    ) -> None:
        if double_press:
            last_fired = self._last_fire.get(aid)
            if last_fired is not None and (now - last_fired) < self._debounce_sec:
                return
            first_t = self._double_armed.get(aid)
            if first_t is not None and (now - first_t) <= self._double_press_window_sec:
                self._double_armed.pop(aid, None)
                self._last_fire[aid] = now
                to_emit.append((aid, "fire"))
            else:
                self._double_armed[aid] = now
                to_emit.append((aid, "armed"))
        else:
            if self._can_fire(aid, now):
                to_emit.append((aid, "fire"))

    def _mods_match(self, ab: ArmedBinding, active_mods: frozenset[str]) -> bool:
        if active_mods == ab.mods:
            return True
        # Allow bare F1-F12 hotkeys (e.g. F5 Hop, F6 Start, F8 Stop) to fire even while
        # the player is holding Shift to sprint/shift-lock in Roblox, provided no action
        # is explicitly bound to Shift+<that function key>.
        if (
            not ab.mods
            and ab.key in _FUNCTION_KEYS
            and active_mods == frozenset({"shift"})
            and not any(
                other.key == ab.key and other.mods == frozenset({"shift"})
                for other in self._bindings.values()
            )
        ):
            return True
        return False

    def _emit(self, events: list[tuple[str, str]]) -> None:
        for action_id, phase in events:
            try:
                self._on_action(action_id, phase=phase)
            except TypeError:
                if phase == "fire":
                    try:
                        self._on_action(action_id)
                    except Exception:
                        pass
            except Exception:
                pass

    def _handle_press(
        self,
        key: keyboard.Key | keyboard.KeyCode | None,
        injected: bool = False,
    ) -> None:
        if injected:
            return
        try:
            now = self._monotonic()
            key_name = pynput_key_to_name(key)
            if not key_name:
                return

            to_emit: list[tuple[str, str]] = []
            with self._lock:
                self._prune_stale_pressed_keys(key_name, now)
                is_new_press = key_name not in self._pressed_keys
                self._pressed_keys.add(key_name)
                self._last_press_event_at[key_name] = now

                if self._capture_suppressed:
                    return

                active_mods = frozenset(
                    k for k in self._pressed_keys if k in MODIFIER_KEYS and k != key_name
                )

                for aid, ab in self._bindings.items():
                    if ab.trigger == "tap":
                        if key_name == ab.key:
                            if aid not in self._tap_down:
                                self._tap_down[aid] = (now, False)
                        elif is_new_press and aid in self._tap_down:
                            # Ignore Windows' synthetic LCtrl+RAlt when pressing Right Alt (AltGr)
                            if ab.key == "alt" and key_name == "ctrl":
                                continue
                            down_t, _ = self._tap_down[aid]
                            self._tap_down[aid] = (down_t, True)
                        continue

                    # trigger == "press": only react to fresh presses (ignore OS key-repeat)
                    if not is_new_press:
                        continue
                    if key_name != ab.key or not self._mods_match(ab, active_mods):
                        continue

                    self._trigger_or_arm_double(aid, ab.double_press, now, to_emit)

            if to_emit:
                self._emit(to_emit)
        except Exception:
            pass

    def _handle_release(
        self,
        key: keyboard.Key | keyboard.KeyCode | None,
        injected: bool = False,
    ) -> None:
        if injected:
            return
        try:
            now = self._monotonic()
            key_name = pynput_key_to_name(key)
            if not key_name:
                return

            to_emit: list[tuple[str, str]] = []
            with self._lock:
                self._pressed_keys.discard(key_name)
                self._last_press_event_at.pop(key_name, None)

                for aid, ab in self._bindings.items():
                    if ab.trigger != "tap" or key_name != ab.key:
                        continue
                    entry = self._tap_down.pop(aid, None)
                    if entry is None:
                        continue
                    down_t, tainted = entry
                    if (
                        not tainted
                        and not self._capture_suppressed
                        and (now - down_t) <= self._tap_max_sec
                    ):
                        self._trigger_or_arm_double(aid, ab.double_press, now, to_emit)

            if to_emit:
                self._emit(to_emit)
        except Exception:
            pass
