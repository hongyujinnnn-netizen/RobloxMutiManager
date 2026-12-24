"""Roblox-compatible Windows hardware scan-code keyboard and mouse input controller.

Roblox Player uses DirectInput/RawInput, so standard virtual-key events often fail.
This module sends Win32 SendInput hardware scan codes (KEYEVENTF_SCANCODE) for keys
and adds a tiny 1px relative mouse wiggle before clicks so Roblox GuiButtons register hover.
"""

from __future__ import annotations

import ctypes
import threading
import time
from typing import Iterable

user32 = ctypes.windll.user32

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_uint32),
        ("wParamL", ctypes.c_uint16),
        ("wParamH", ctypes.c_uint16),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("_union",)
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("_union", _INPUT_UNION),
    ]


# DirectInput / IBM PC Set 1 hardware scan codes
SCAN_CODES: dict[str, tuple[int, bool]] = {
    "esc": (0x01, False),
    "escape": (0x01, False),
    "1": (0x02, False),
    "2": (0x03, False),
    "3": (0x04, False),
    "4": (0x05, False),
    "5": (0x06, False),
    "6": (0x07, False),
    "7": (0x08, False),
    "8": (0x09, False),
    "9": (0x0A, False),
    "0": (0x0B, False),
    "minus": (0x0C, False),
    "equals": (0x0D, False),
    "backspace": (0x0E, False),
    "tab": (0x0F, False),
    "q": (0x10, False),
    "w": (0x11, False),
    "e": (0x12, False),
    "r": (0x13, False),
    "t": (0x14, False),
    "y": (0x15, False),
    "u": (0x16, False),
    "i": (0x17, False),
    "o": (0x18, False),
    "p": (0x19, False),
    "enter": (0x1C, False),
    "return": (0x1C, False),
    "ctrl": (0x1D, False),
    "lctrl": (0x1D, False),
    "a": (0x1E, False),
    "s": (0x1F, False),
    "d": (0x20, False),
    "f": (0x21, False),
    "g": (0x22, False),
    "h": (0x23, False),
    "j": (0x24, False),
    "k": (0x25, False),
    "l": (0x26, False),
    "shift": (0x2A, False),
    "lshift": (0x2A, False),
    "z": (0x2C, False),
    "x": (0x2D, False),
    "c": (0x2E, False),
    "v": (0x2F, False),
    "b": (0x30, False),
    "n": (0x31, False),
    "m": (0x32, False),
    "alt": (0x38, False),
    "space": (0x39, False),
    "f1": (0x3B, False),
    "f2": (0x3C, False),
    "f3": (0x3D, False),
    "f4": (0x3E, False),
    "f5": (0x3F, False),
    "f6": (0x40, False),
    "f7": (0x41, False),
    "f8": (0x42, False),
    "f9": (0x43, False),
    "f10": (0x44, False),
    "f11": (0x57, False),
    "f12": (0x58, False),
    "up": (0x48, True),
    "left": (0x4B, True),
    "right": (0x4D, True),
    "down": (0x50, True),
}

COMMON_KEY_CHOICES = [
    "e",
    "space",
    "f",
    "q",
    "r",
    "w",
    "a",
    "s",
    "d",
    "1",
    "2",
    "3",
    "4",
    "5",
    "shift",
    "tab",
    "enter",
    "esc",
]


def _send_input(*inputs: INPUT) -> int:
    arr = (INPUT * len(inputs))(*inputs)
    return int(user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)))


def interruptible_sleep(seconds: float, stop_event: threading.Event | None = None) -> bool:
    """Sleep in small slices; returns False if interrupted by stop_event."""
    if seconds <= 0:
        return not (stop_event and stop_event.is_set())
    deadline = time.perf_counter() + seconds
    while True:
        if stop_event and stop_event.is_set():
            return False
        remaining = deadline - time.perf_counter()
        if remaining <= 0:
            return True
        time.sleep(min(0.025, remaining))


class RobloxInputController:
    """Thread-safe hardware input sender with automatic held-key tracking and failsafe release."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._held_keys: set[str] = set()
        self._left_mouse_held: bool = False

    def normalize_key(self, key: str) -> str:
        k = key.strip().lower()
        if k == " ":
            return "space"
        return k

    def key_down(self, key: str) -> bool:
        k = self.normalize_key(key)
        entry = SCAN_CODES.get(k)
        if not entry:
            return False
        scan_code, is_extended = entry
        flags = KEYEVENTF_SCANCODE | (KEYEVENTF_EXTENDEDKEY if is_extended else 0)
        inp = INPUT(
            type=INPUT_KEYBOARD,
            ki=KEYBDINPUT(wVk=0, wScan=scan_code, dwFlags=flags, time=0, dwExtraInfo=0),
        )
        with self._lock:
            _send_input(inp)
            self._held_keys.add(k)
        return True

    def key_up(self, key: str) -> bool:
        k = self.normalize_key(key)
        entry = SCAN_CODES.get(k)
        if not entry:
            return False
        scan_code, is_extended = entry
        flags = KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if is_extended else 0)
        inp = INPUT(
            type=INPUT_KEYBOARD,
            ki=KEYBDINPUT(wVk=0, wScan=scan_code, dwFlags=flags, time=0, dwExtraInfo=0),
        )
        with self._lock:
            _send_input(inp)
            self._held_keys.discard(k)
        return True

    def press_key(
        self,
        key: str,
        tap_duration: float = 0.06,
        stop_event: threading.Event | None = None,
    ) -> bool:
        if not self.key_down(key):
            return False
        try:
            interruptible_sleep(max(0.03, tap_duration), stop_event)
        finally:
            self.key_up(key)
        return True

    def hold_key(
        self,
        key: str,
        duration: float,
        stop_event: threading.Event | None = None,
    ) -> bool:
        if not self.key_down(key):
            return False
        try:
            interruptible_sleep(max(0.05, duration), stop_event)
        finally:
            self.key_up(key)
        return True

    def hold_movement_keys(
        self,
        keys: Iterable[str],
        duration_ms: int,
        stop_event: threading.Event | None = None,
    ) -> bool:
        """Hold 1–2 WASD keys simultaneously for duration_ms using hardware scan codes."""
        normalized = [self.normalize_key(k) for k in keys if self.normalize_key(k) in SCAN_CODES]
        if not normalized:
            return False
        pressed: list[str] = []
        try:
            for k in normalized:
                if self.key_down(k):
                    pressed.append(k)
            if not pressed:
                return False
            interruptible_sleep(max(0.04, duration_ms / 1000.0), stop_event)
            return True
        finally:
            for k in pressed:
                self.key_up(k)

    def release_movement_keys(self) -> None:
        """Release all WASD and camera keys cleanly."""
        for k in ("w", "a", "s", "d", "left", "right", "i", "o"):
            self.key_up(k)

    def rotate_camera(
        self,
        direction: str,
        duration_ms: int = 400,
        stop_event: threading.Event | None = None,
    ) -> bool:
        """Rotate Roblox PC camera using Left/Right arrow scan codes (zero mouse conflict)."""
        key = "left" if direction.strip().lower() == "left" else "right"
        return self.hold_key(key, max(0.08, duration_ms / 1000.0), stop_event=stop_event)

    def zoom_camera(
        self,
        direction: str = "out",
        duration_ms: int = 260,
        stop_event: threading.Event | None = None,
    ) -> bool:
        """Zoom Roblox PC camera using built-in O (out) / I (in) keys."""
        key = "o" if direction.strip().lower() == "out" else "i"
        return self.hold_key(key, max(0.08, duration_ms / 1000.0), stop_event=stop_event)

    def set_camera_overview(
        self,
        center_xy: tuple[int, int] | None = None,
        stop_event: threading.Event | None = None,
    ) -> bool:
        """Zoom out and tilt camera downward into a bird's-eye overview for Auto Monster."""
        if stop_event and stop_event.is_set():
            return False
        self.zoom_camera("out", duration_ms=520, stop_event=stop_event)
        if stop_event and stop_event.is_set():
            return False
        if center_xy is not None:
            user32.SetCursorPos(int(center_xy[0]), int(center_xy[1]))
            if not interruptible_sleep(0.04, stop_event):
                return False
            rdown = INPUT(
                type=INPUT_MOUSE,
                mi=MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=MOUSEEVENTF_RIGHTDOWN, time=0, dwExtraInfo=0),
            )
            rup = INPUT(
                type=INPUT_MOUSE,
                mi=MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=MOUSEEVENTF_RIGHTUP, time=0, dwExtraInfo=0),
            )
            _send_input(rdown)
            try:
                for _ in range(12):
                    if stop_event and stop_event.is_set():
                        return False
                    drag = INPUT(
                        type=INPUT_MOUSE,
                        mi=MOUSEINPUT(dx=0, dy=14, mouseData=0, dwFlags=MOUSEEVENTF_MOVE, time=0, dwExtraInfo=0),
                    )
                    _send_input(drag)
                    time.sleep(0.014)
            finally:
                _send_input(rup)
        return True

    def move_cursor(self, x: int, y: int) -> None:
        """Move cursor to absolute screen pixel (x, y) without clicking (for aim-at-target)."""
        user32.SetCursorPos(int(x), int(y))

    def move_mouse(self, x: int, y: int, roblox_wiggle: bool = True) -> None:
        """Move cursor to absolute physical screen pixel (x, y) with optional Roblox hover wiggle."""
        user32.SetCursorPos(int(x), int(y))
        if roblox_wiggle:
            # Tiny relative delta forces Roblox Lua GuiButtons to update hover/hit-test state
            wiggle_right = INPUT(
                type=INPUT_MOUSE,
                mi=MOUSEINPUT(dx=1, dy=0, mouseData=0, dwFlags=MOUSEEVENTF_MOVE, time=0, dwExtraInfo=0),
            )
            wiggle_left = INPUT(
                type=INPUT_MOUSE,
                mi=MOUSEINPUT(dx=-1, dy=0, mouseData=0, dwFlags=MOUSEEVENTF_MOVE, time=0, dwExtraInfo=0),
            )
            _send_input(wiggle_right)
            time.sleep(0.012)
            _send_input(wiggle_left)

    def click_in_place(
        self,
        button: str = "left",
        clicks: int = 1,
        hold_sec: float = 0.03,
        stop_event: threading.Event | None = None,
    ) -> None:
        """Click at the current cursor position without moving the mouse (Shift-Lock / aim friendly)."""
        if button == "right":
            down_flag, up_flag = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
        else:
            down_flag, up_flag = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP

        down_inp = INPUT(
            type=INPUT_MOUSE,
            mi=MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=down_flag, time=0, dwExtraInfo=0),
        )
        up_inp = INPUT(
            type=INPUT_MOUSE,
            mi=MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=up_flag, time=0, dwExtraInfo=0),
        )

        hold = max(0.015, min(0.5, float(hold_sec)))
        for idx in range(max(1, clicks)):
            if stop_event and stop_event.is_set():
                return
            _send_input(down_inp)
            try:
                interruptible_sleep(hold, stop_event)
            finally:
                _send_input(up_inp)
            if idx + 1 < clicks:
                if not interruptible_sleep(0.045, stop_event):
                    return

    def click(
        self,
        x: int,
        y: int,
        button: str = "left",
        clicks: int = 1,
        stop_event: threading.Event | None = None,
    ) -> None:
        self.move_mouse(x, y, roblox_wiggle=True)
        if not interruptible_sleep(0.035, stop_event):
            return
        self.click_in_place(button=button, clicks=clicks, hold_sec=0.035, stop_event=stop_event)

    def hold_mouse(
        self,
        x: int,
        y: int,
        duration_ms: int,
        button: str = "left",
        stop_event: threading.Event | None = None,
    ) -> bool:
        """Move to (x, y) and hold left/right mouse button for duration_ms (interruptible)."""
        self.move_mouse(x, y, roblox_wiggle=True)
        if not interruptible_sleep(0.035, stop_event):
            return False

        if button == "right":
            down_flag, up_flag = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
        else:
            down_flag, up_flag = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP

        down_inp = INPUT(
            type=INPUT_MOUSE,
            mi=MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=down_flag, time=0, dwExtraInfo=0),
        )
        up_inp = INPUT(
            type=INPUT_MOUSE,
            mi=MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=up_flag, time=0, dwExtraInfo=0),
        )

        with self._lock:
            _send_input(down_inp)
            if button == "left":
                self._left_mouse_held = True
        try:
            interruptible_sleep(max(0.05, duration_ms / 1000.0), stop_event)
            return not (stop_event and stop_event.is_set())
        finally:
            with self._lock:
                _send_input(up_inp)
                if button == "left":
                    self._left_mouse_held = False

    def fast_click(
        self,
        x: int,
        y: int,
        count: int = 15,
        interval_ms: int = 80,
        stop_event: threading.Event | None = None,
    ) -> bool:
        """Send a rapid burst of left clicks at (x, y) spaced by interval_ms (Fishing reel burst)."""
        self.move_mouse(x, y, roblox_wiggle=True)
        if not interruptible_sleep(0.025, stop_event):
            return False

        down_inp = INPUT(
            type=INPUT_MOUSE,
            mi=MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=MOUSEEVENTF_LEFTDOWN, time=0, dwExtraInfo=0),
        )
        up_inp = INPUT(
            type=INPUT_MOUSE,
            mi=MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=MOUSEEVENTF_LEFTUP, time=0, dwExtraInfo=0),
        )

        tap_hold = min(0.028, max(0.015, (interval_ms / 1000.0) * 0.35))
        gap = max(0.01, (interval_ms / 1000.0) - tap_hold)

        for idx in range(max(1, int(count))):
            if stop_event and stop_event.is_set():
                return False
            _send_input(down_inp)
            try:
                interruptible_sleep(tap_hold, stop_event)
            finally:
                _send_input(up_inp)
            if idx + 1 < count:
                if not interruptible_sleep(gap, stop_event):
                    return False
        return not (stop_event and stop_event.is_set())

    def execute_sequence(
        self,
        sequence_text: str,
        match_point: tuple[int, int] | None = None,
        stop_event: threading.Event | None = None,
    ) -> list[str]:
        """Run a comma-separated mini-DSL sequence.

        Supported tokens:
          - press:<key>              (e.g. press:e, press:space)
          - hold:<key>:<seconds>     (e.g. hold:e:1.2, hold:s:1.5)
          - wait:<seconds>           (e.g. wait:0.4)
          - click                    (left-clicks the matched point)
          - rclick                   (right-clicks the matched point)
        Returns a list of any skipped/invalid tokens.
        """
        warnings: list[str] = []
        tokens = [tok.strip() for tok in sequence_text.split(",") if tok.strip()]
        for tok in tokens:
            if stop_event and stop_event.is_set():
                break
            parts = [p.strip().lower() for p in tok.split(":")]
            cmd = parts[0]
            try:
                if cmd == "press" and len(parts) >= 2:
                    if not self.press_key(parts[1], stop_event=stop_event):
                        warnings.append(f"Unknown key: {parts[1]}")
                elif cmd == "hold" and len(parts) >= 3:
                    dur = max(0.05, min(30.0, float(parts[2])))
                    if not self.hold_key(parts[1], dur, stop_event=stop_event):
                        warnings.append(f"Unknown key: {parts[1]}")
                elif cmd == "wait" and len(parts) >= 2:
                    dur = max(0.0, min(60.0, float(parts[1])))
                    interruptible_sleep(dur, stop_event)
                elif cmd == "click":
                    if match_point:
                        self.click(match_point[0], match_point[1], button="left", stop_event=stop_event)
                elif cmd == "rclick":
                    if match_point:
                        self.click(match_point[0], match_point[1], button="right", stop_event=stop_event)
                else:
                    warnings.append(f"Invalid step: {tok}")
            except ValueError:
                warnings.append(f"Bad number in step: {tok}")
        return warnings

    def release_all(self, extra_keys: Iterable[str] = ()) -> None:
        """Emergency failsafe: immediately release every currently held key and left mouse button."""
        with self._lock:
            keys_to_release = list(self._held_keys)
            release_mouse = self._left_mouse_held
            self._left_mouse_held = False
        if release_mouse:
            up_inp = INPUT(
                type=INPUT_MOUSE,
                mi=MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=MOUSEEVENTF_LEFTUP, time=0, dwExtraInfo=0),
            )
            _send_input(up_inp)
        for k in extra_keys:
            nk = self.normalize_key(k)
            if nk not in keys_to_release:
                keys_to_release.append(nk)
        for k in keys_to_release:
            self.key_up(k)
