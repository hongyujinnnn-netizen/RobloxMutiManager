"""Quick-respawn service: sends Esc -> R -> Enter hardware scan codes to Roblox."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable

from rbx_manager.platform.input_controller import RobloxInputController
from rbx_manager.models import RespawnHotkeyConfig
from rbx_manager.platform.window_manager import is_any_roblox_focused


@dataclass(frozen=True)
class RespawnResult:
    """Outcome of one quick-respawn attempt."""

    triggered: bool
    reason: str
    key: str = ""
    elapsed_ms: float = 0.0


class RespawnService:
    """Executes the fast Esc -> R -> Enter sequence on a worker thread with focus/cooldown guards."""

    def __init__(
        self,
        controller: RobloxInputController | None = None,
        *,
        is_focused_fn: Callable[[], bool] = is_any_roblox_focused,
        pause_farm_fn: Callable[[], bool] | None = None,
        resume_farm_fn: Callable[[], None] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self._controller = controller or RobloxInputController()
        self._is_focused = is_focused_fn
        self._pause_farm = pause_farm_fn
        self._resume_farm = resume_farm_fn
        self._sleep = sleep_fn
        self._monotonic = monotonic_fn

        self._lock = threading.Lock()
        self._in_progress: bool = False
        self._last_trigger_at: float | None = None

    @property
    def is_busy(self) -> bool:
        with self._lock:
            return self._in_progress

    def reset_cooldown(self) -> None:
        with self._lock:
            self._last_trigger_at = None

    def trigger(
        self,
        config: RespawnHotkeyConfig,
        *,
        on_done: Callable[[RespawnResult], None] | None = None,
        blocking: bool = False,
    ) -> RespawnResult | None:
        """Attempt a quick respawn.

        Returns a RespawnResult immediately if rejected by a guard (or when blocking=True).
        When accepted with blocking=False, executes on a daemon worker thread and invokes on_done.
        """
        if not config.enabled:
            res = RespawnResult(triggered=False, reason="disabled", key=config.key)
            if on_done is not None:
                on_done(res)
            return res

        try:
            focused = bool(self._is_focused())
        except Exception:
            focused = False
        if not focused:
            res = RespawnResult(triggered=False, reason="not_focused", key=config.key)
            if on_done is not None:
                on_done(res)
            return res

        cooldown_sec = max(0.3, min(10.0, float(config.cooldown_sec)))
        now = self._monotonic()
        with self._lock:
            if self._in_progress:
                res = RespawnResult(triggered=False, reason="busy", key=config.key)
                if on_done is not None:
                    on_done(res)
                return res
            if self._last_trigger_at is not None and (now - self._last_trigger_at) < cooldown_sec:
                res = RespawnResult(triggered=False, reason="cooldown", key=config.key)
                if on_done is not None:
                    on_done(res)
                return res
            self._in_progress = True
            self._last_trigger_at = now

        menu_delay = max(30, min(1000, int(config.menu_delay_ms))) / 1000.0
        confirm_delay = max(30, min(1000, int(config.confirm_delay_ms))) / 1000.0
        key_label = config.key

        def _worker() -> RespawnResult:
            t0 = self._monotonic()
            paused_farm = False
            try:
                if self._pause_farm is not None:
                    paused_farm = bool(self._pause_farm())
                self._controller.release_all()
                if paused_farm:
                    self._sleep(0.03)

                self._controller.press_key("esc", tap_duration=0.045)
                self._sleep(menu_delay)
                self._controller.press_key("r", tap_duration=0.045)
                self._sleep(confirm_delay)
                self._controller.press_key("enter", tap_duration=0.045)

                elapsed_ms = max(0.0, (self._monotonic() - t0) * 1000.0)
                res = RespawnResult(triggered=True, reason="ok", key=key_label, elapsed_ms=elapsed_ms)
            except Exception as exc:
                res = RespawnResult(triggered=False, reason=f"error: {exc}", key=key_label)
            finally:
                if paused_farm and self._resume_farm is not None:
                    try:
                        self._resume_farm()
                    except Exception:
                        pass
                with self._lock:
                    self._in_progress = False
            if on_done is not None:
                try:
                    on_done(res)
                except Exception:
                    pass
            return res

        if blocking:
            return _worker()

        threading.Thread(target=_worker, name="RespawnWorker", daemon=True).start()
        return None
