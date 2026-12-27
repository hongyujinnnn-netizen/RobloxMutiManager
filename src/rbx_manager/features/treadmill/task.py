"""Background worker task for the Treadmill (TAB-only Anti-AFK) feature."""

from __future__ import annotations

import threading
import time
from typing import Any

from rbx_manager.farm.base import TaskContext
from rbx_manager.platform.input_controller import interruptible_sleep
from rbx_manager.platform.window_manager import is_roblox_focused
from .config import TREADMILL_KEY, TreadmillConfig


def format_countdown(seconds: float) -> str:
    """Format remaining countdown seconds as MM:SS."""
    total = max(0, int(round(seconds)))
    mins, secs = divmod(total, 60)
    return f"{mins:02d}:{secs:02d}"


class TreadmillTask:
    """Sends periodic hardware TAB heartbeats without Space or movement input."""

    TAP_DURATION_SEC: float = 0.06
    DOUBLE_TAP_GAP_SEC: float = 0.18
    LOOP_SLICE_SEC: float = 0.20
    FOCUS_WAIT_SLICE_SEC: float = 0.25
    STATUS_TICK_SEC: float = 1.0

    def __init__(self, ctx: TaskContext) -> None:
        self._ctx = ctx

        raw_cfg = ctx.get_config() if ctx.get_config is not None else None
        if isinstance(raw_cfg, TreadmillConfig):
            self._cfg = TreadmillConfig.from_dict(raw_cfg.to_dict())
        elif isinstance(raw_cfg, dict):
            self._cfg = TreadmillConfig.from_dict(raw_cfg)
        else:
            self._cfg = TreadmillConfig()

        self._pulses: int = 0
        self._last_pulse_at: str = ""
        if isinstance(ctx.stats, dict):
            try:
                self._pulses = max(0, int(ctx.stats.get("pulses", 0) or 0))
            except (TypeError, ValueError):
                self._pulses = 0
            self._last_pulse_at = str(ctx.stats.get("last_pulse_at") or "").strip()

    def on_config_changed(self, cfg: Any) -> None:
        if isinstance(cfg, TreadmillConfig):
            new_cfg = TreadmillConfig.from_dict(cfg.to_dict())
        elif isinstance(cfg, dict):
            new_cfg = TreadmillConfig.from_dict(cfg)
        else:
            return
        with self._ctx.lock:
            self._cfg = new_cfg

    def reset_stats(self) -> None:
        with self._ctx.lock:
            self._pulses = 0
            self._last_pulse_at = ""

    def _stats_dict(self) -> dict[str, Any]:
        with self._ctx.lock:
            return {
                "pulses": self._pulses,
                "last_pulse_at": self._last_pulse_at,
            }

    def _emit_treadmill_status(
        self,
        running: bool,
        label: str,
        *,
        next_in_sec: int | None = None,
        double_tap_tab: bool | None = None,
        milestone: bool | None = None,
    ) -> None:
        live: dict[str, Any] = {}
        if running:
            if next_in_sec is not None:
                live["next_in_sec"] = max(0, int(next_in_sec))
            if double_tap_tab is not None:
                live["double_tap_tab"] = bool(double_tap_tab)
        self._ctx.emit_status(
            running,
            label,
            0.0,
            feature_stats=self._stats_dict(),
            feature_live=live,
            stats_milestone=milestone,
        )

    def _send_tab_pulse(
        self, cfg: TreadmillConfig, stop_event: threading.Event
    ) -> bool:
        """Send one hardware TAB tap (or double-tap to restore player list state)."""
        if stop_event.is_set() or self._ctx.input_paused.is_set():
            return False

        ok = self._ctx.controller.press_key(
            TREADMILL_KEY,
            tap_duration=self.TAP_DURATION_SEC,
            stop_event=stop_event,
        )
        if not ok or stop_event.is_set():
            return False

        if cfg.double_tap_tab:
            if not interruptible_sleep(self.DOUBLE_TAP_GAP_SEC, stop_event):
                return False
            if self._ctx.input_paused.is_set():
                return True
            self._ctx.controller.press_key(
                TREADMILL_KEY,
                tap_duration=self.TAP_DURATION_SEC,
                stop_event=stop_event,
            )

        return not stop_event.is_set()

    def run(self, stop_event: threading.Event) -> None:
        """Run TAB-only Anti-AFK heartbeat loop until stopped."""
        with self._ctx.lock:
            init_cfg = self._cfg

        mode_txt = "TAB x2" if init_cfg.double_tap_tab else "TAB"
        self._ctx.log(
            f"STARTED [TREADMILL]: Anti-AFK [{mode_txt}] every {init_cfg.interval_sec}s "
            f"(Space disabled). Press {self._ctx.estop_key_label} for Emergency Stop."
        )

        now = time.monotonic()
        last_pulse_mono = now - init_cfg.interval_sec if init_cfg.tap_on_start else now
        last_wait_log = 0.0
        last_status_emit = 0.0

        self._emit_treadmill_status(
            True,
            f"Active · Next TAB in {format_countdown(0 if init_cfg.tap_on_start else init_cfg.interval_sec)}",
            next_in_sec=0 if init_cfg.tap_on_start else init_cfg.interval_sec,
            double_tap_tab=init_cfg.double_tap_tab,
        )

        try:
            while not stop_event.is_set():
                with self._ctx.lock:
                    cfg = self._cfg
                settings = self._ctx.get_settings()

                if self._ctx.input_paused.is_set():
                    interruptible_sleep(0.05, stop_event)
                    continue

                if settings.only_when_roblox_focused and not is_roblox_focused():
                    now_m = time.monotonic()
                    if (now_m - last_wait_log) > 6.0:
                        self._ctx.log(
                            "[TREADMILL] Paused: waiting for Roblox Player window to be focused..."
                        )
                        last_wait_log = now_m
                    rem_unfocused = max(0.0, cfg.interval_sec - (now_m - last_pulse_mono))
                    self._emit_treadmill_status(
                        True,
                        "Waiting for Roblox focus",
                        next_in_sec=int(round(rem_unfocused)),
                        double_tap_tab=cfg.double_tap_tab,
                    )
                    interruptible_sleep(self.FOCUS_WAIT_SLICE_SEC, stop_event)
                    continue

                now_m = time.monotonic()
                remaining = cfg.interval_sec - (now_m - last_pulse_mono)

                if remaining <= 0.0:
                    sent = self._send_tab_pulse(cfg, stop_event)
                    if stop_event.is_set():
                        break
                    if sent:
                        last_pulse_mono = time.monotonic()
                        with self._ctx.lock:
                            self._pulses += 1
                            pulse_num = self._pulses
                            self._last_pulse_at = time.strftime("%H:%M:%S")
                        tap_lbl = "TAB x2" if cfg.double_tap_tab else "TAB"
                        self._ctx.log(
                            f"[TREADMILL] Anti-AFK pulse #{pulse_num}: pressed [{tap_lbl}]"
                        )
                        self._emit_treadmill_status(
                            True,
                            f"Active · Next TAB in {format_countdown(cfg.interval_sec)}",
                            next_in_sec=cfg.interval_sec,
                            double_tap_tab=cfg.double_tap_tab,
                            milestone=True,
                        )
                        last_status_emit = last_pulse_mono
                    continue

                if (now_m - last_status_emit) >= self.STATUS_TICK_SEC:
                    rem_sec = max(1, int(round(remaining)))
                    self._emit_treadmill_status(
                        True,
                        f"Active · Next TAB in {format_countdown(rem_sec)}",
                        next_in_sec=rem_sec,
                        double_tap_tab=cfg.double_tap_tab,
                    )
                    last_status_emit = now_m

                sleep_for = min(self.LOOP_SLICE_SEC, max(0.02, remaining))
                if not interruptible_sleep(sleep_for, stop_event):
                    break
        except Exception as exc:
            self._ctx.log(f"[TREADMILL] Error: {exc}")
        finally:
            self._ctx.controller.release_all((TREADMILL_KEY,))
            self._emit_treadmill_status(False, "Stopped")
