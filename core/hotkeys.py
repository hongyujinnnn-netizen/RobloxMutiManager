"""Global Windows hotkeys (F6 Start/Stop, F7 Snip Rule, F8 Emergency Stop) via pynput."""

from __future__ import annotations

import time
from typing import Callable

from pynput import keyboard


class GlobalHotkeyManager:
    """Listens for function hotkeys even while Roblox Player has foreground focus."""

    def __init__(
        self,
        on_toggle_start: Callable[[], None],
        on_quick_snip: Callable[[], None],
        on_emergency_stop: Callable[[], None],
    ) -> None:
        self._on_toggle_start = on_toggle_start
        self._on_quick_snip = on_quick_snip
        self._on_emergency_stop = on_emergency_stop
        self._listener: keyboard.Listener | None = None
        self._last_fire: dict[str, float] = {}
        self._debounce_sec = 0.35

    def start(self) -> None:
        if self._listener is not None:
            return
        self._listener = keyboard.Listener(on_press=self._handle_press)
        self._listener.daemon = True
        self._listener.start()

    def stop(self) -> None:
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
            self._listener = None

    def _can_fire(self, name: str) -> bool:
        now = time.monotonic()
        if now - self._last_fire.get(name, 0.0) < self._debounce_sec:
            return False
        self._last_fire[name] = now
        return True

    def _handle_press(self, key: keyboard.Key | keyboard.KeyCode | None) -> None:
        try:
            if key == keyboard.Key.f6 and self._can_fire("f6"):
                self._on_toggle_start()
            elif key == keyboard.Key.f7 and self._can_fire("f7"):
                self._on_quick_snip()
            elif key == keyboard.Key.f8 and self._can_fire("f8"):
                self._on_emergency_stop()
        except Exception:
            pass
