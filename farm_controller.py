"""Adapter between the Farm UI and the `./core` automation engine.

Keeps all `core.*` imports lazy and isolated so missing optional dependencies
(mss, numpy, opencv-python, pynput) degrade gracefully without crashing the app.
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from core.engine import EngineStatus, FarmEngine
    from core.hotkeys import GlobalHotkeyManager
    from core.models import AppSettings, FarmRule, FishingConfig, SwitchHitConfig, TaskMode
    from core.window_manager import WindowInfo


class FarmController:
    """Thread-safe controller wrapping `core.engine.FarmEngine` and profile storage."""

    STATUS_THROTTLE_SEC: float = 0.125  # max ~8 status updates/sec

    def __init__(self, post: Callable[..., None], *, enable_hotkeys: bool = True) -> None:
        self._post = post

        self.available: bool = False
        self.import_error: str | None = None
        self.active_task: Any = None
        self.switch_hit: Any = None
        self.fishing: Any = None
        self.settings: Any = None
        self.screen_rule: Any = None
        self.started_at: float | None = None
        self.profile_name: str = "farm_default"

        self._target_pid: int | None = None
        self._engine: FarmEngine | None = None
        self._hotkeys: GlobalHotkeyManager | None = None

        # Core module / class handles populated on successful lazy import
        self._core_capture: Any = None
        self._core_storage: Any = None
        self._core_wm: Any = None
        self._ClickFastDetector: Any = None
        self._GlobalHotkeyManager: Any = None
        self._TaskMode: Any = None

        # Leading + trailing edge throttle state for EngineStatus updates
        self._status_lock = threading.Lock()
        self._last_status_emit: float = 0.0
        self._last_status_running: bool | None = None
        self._pending_status: EngineStatus | None = None
        self._status_timer: threading.Timer | None = None

        try:
            import core.capture as core_capture
            import core.storage as core_storage
            import core.window_manager as core_wm
            from core.engine import FarmEngine
            from core.fishing import ClickFastDetector
            from core.hotkeys import GlobalHotkeyManager
            from core.models import (
                AppSettings,
                FishingConfig,
                SwitchHitConfig,
                TaskMode,
            )
        except Exception as exc:
            self.available = False
            self.import_error = str(exc)
            return

        self._core_capture = core_capture
        self._core_storage = core_storage
        self._core_wm = core_wm
        self._ClickFastDetector = ClickFastDetector
        self._GlobalHotkeyManager = GlobalHotkeyManager
        self._TaskMode = TaskMode

        self.available = True
        self.import_error = None

        # Initialize safe defaults before attempting profile load
        self.active_task = TaskMode.SWITCH_HIT
        self.switch_hit = SwitchHitConfig()
        self.fishing = FishingConfig()
        self.screen_rule = core_storage.create_default_screen_rule()
        self.screen_rule.enabled = False
        self.settings = AppSettings(last_profile_name=self.profile_name)

        self.load(self.profile_name)

        self._engine = FarmEngine(
            on_log=self._on_engine_log,
            on_status=self._on_engine_status,
        )

        if enable_hotkeys:
            self.start_hotkeys()

    # ------------------------------------------------------------------
    # Engine callbacks (invoked from worker threads)
    # ------------------------------------------------------------------

    def _on_engine_log(self, msg: str) -> None:
        self._post("farm_log", msg)

    def _on_engine_status(self, st: EngineStatus) -> None:
        if not st.running:
            self.started_at = None

        to_emit: EngineStatus | None = None
        with self._status_lock:
            now = time.monotonic()
            running_changed = (
                self._last_status_running is None
                or st.running != self._last_status_running
            )
            elapsed = now - self._last_status_emit

            if running_changed or elapsed >= self.STATUS_THROTTLE_SEC:
                if self._status_timer is not None:
                    self._status_timer.cancel()
                    self._status_timer = None
                self._pending_status = None
                self._last_status_emit = now
                self._last_status_running = st.running
                to_emit = st
            else:
                self._pending_status = st
                if self._status_timer is None:
                    delay = max(0.005, self.STATUS_THROTTLE_SEC - elapsed)
                    timer = threading.Timer(delay, self._flush_pending_status)
                    timer.daemon = True
                    self._status_timer = timer
                    timer.start()

        if to_emit is not None:
            self._post("farm_status", to_emit)

    def _flush_pending_status(self) -> None:
        to_emit: EngineStatus | None = None
        with self._status_lock:
            self._status_timer = None
            if self._pending_status is not None:
                to_emit = self._pending_status
                self._pending_status = None
                self._last_status_emit = time.monotonic()
                self._last_status_running = to_emit.running

        if to_emit is not None:
            self._post("farm_status", to_emit)

    def _cancel_status_timer(self) -> None:
        with self._status_lock:
            if self._status_timer is not None:
                self._status_timer.cancel()
                self._status_timer = None
            self._pending_status = None

    # ------------------------------------------------------------------
    # Engine lifecycle & control
    # ------------------------------------------------------------------

    def is_running(self) -> bool:
        return bool(self.available and self._engine is not None and self._engine.is_running)

    def start(self) -> bool:
        if not self.available or self._engine is None:
            return False
        if self.is_running():
            return False

        # Enforce v1 disabled visual screen rule
        if self.screen_rule is not None:
            self.screen_rule.enabled = False

        if self.active_task == self._TaskMode.SWITCH_HIT:
            if not (self.switch_hit.enabled and self.switch_hit.valid_slots()):
                self._post("toast", "Select at least one hotbar slot first.", "warn")
                return False

        win = self.detect_window()
        if win is not None and self.settings.auto_focus_roblox_on_start:
            was_focused = bool(win.is_focused and not win.is_minimized)
            if not was_focused and self._core_wm is not None:
                if self._core_wm.focus_window(win.hwnd):
                    # Brief settle so GetForegroundWindow() reflects Roblox before worker tick 1
                    time.sleep(0.08)
        elif self.settings.only_when_roblox_focused and win is None:
            self._post(
                "toast",
                "No Roblox window detected — waiting for Roblox focus.",
                "warn",
            )

        self.started_at = time.monotonic()
        ok = self._engine.start(
            self.switch_hit,
            self.screen_rule,
            self.settings,
            fishing=self.fishing,
            active_task=self.active_task,
        )
        if not ok:
            self.started_at = None
            self._post("toast", "Could not start farm engine.", "warn")
            return False

        return True

    def stop(self, emergency: bool = False) -> None:
        if not self.available or self._engine is None:
            return
        try:
            self._engine.stop(emergency=emergency)
        finally:
            self.started_at = None
            self.save()

    def toggle(self) -> bool:
        if not self.available:
            return False
        if self.is_running():
            self.stop()
            return False
        return self.start()

    def push_config(self) -> None:
        if not self.available or self._engine is None:
            return
        if self.screen_rule is not None:
            self.screen_rule.enabled = False
        self._engine.update_config(
            self.switch_hit,
            self.screen_rule,
            self.settings,
            fishing=self.fishing,
            active_task=self.active_task,
        )

    def reset_stats(self) -> None:
        if not self.available or self._engine is None:
            return
        self._engine.reset_stats()

    # ------------------------------------------------------------------
    # Target window selection & lookup
    # ------------------------------------------------------------------

    def set_target_pid(self, pid: int | None) -> None:
        self._target_pid = int(pid) if pid is not None else None
        if self.available and self._core_wm is not None:
            self._core_wm.set_target_pid(self._target_pid)

    def get_target_pid(self) -> int | None:
        return self._target_pid

    def detect_window(self) -> WindowInfo | None:
        if not self.available or self._core_wm is None:
            return None
        return self._core_wm.find_roblox_window()

    def list_windows(self) -> list[WindowInfo]:
        if not self.available or self._core_wm is None:
            return []
        return self._core_wm.list_roblox_windows()

    def focus_target_window(self) -> bool:
        if not self.available or self._core_wm is None:
            return False
        win = self.detect_window()
        if win is None:
            return False
        return bool(self._core_wm.focus_window(win.hwnd))

    # ------------------------------------------------------------------
    # Fishing detection test (async)
    # ------------------------------------------------------------------

    def test_click_fast(self) -> None:
        if not self.available:
            self._post("farm_test", False, "Farm engine unavailable.")
            return

        scan_target = self.settings.scan_target

        def _worker() -> None:
            try:
                scan_rect, target_desc = self._core_capture.resolve_scan_rect(scan_target)
                if scan_rect is None:
                    self._post("farm_test", False, str(target_desc))
                    return
                bgr = self._core_capture.capture_region_bgr(scan_rect)
                if bgr is None:
                    self._post("farm_test", False, "Screen capture failed")
                    return
                img = self._core_capture.bgr_to_pil(bgr)
                found, metrics, _ = self._ClickFastDetector.detect(img, annotate=False)
                self._post("farm_test", bool(found), str(metrics))
            except Exception as exc:
                self._post("farm_test", False, f"Detection error: {exc}")

        threading.Thread(target=_worker, name="FarmTestClickFast", daemon=True).start()

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def load(self, profile: str = "farm_default") -> None:
        if not self.available or self._core_storage is None:
            return
        self.profile_name = profile
        try:
            active_task, switch_hit, fishing, screen_rule, settings = (
                self._core_storage.load_profile(profile)
            )
            screen_rule.enabled = False
            self.active_task = active_task
            self.switch_hit = switch_hit
            self.fishing = fishing
            self.screen_rule = screen_rule
            self.settings = settings
        except Exception as exc:
            self._post("log", f"[Farm] Could not load profile: {exc}")

    def save(self) -> None:
        if not self.available or self._core_storage is None:
            return
        try:
            if self.screen_rule is not None:
                self.screen_rule.enabled = False
            self._core_storage.save_profile(
                self.profile_name,
                self.switch_hit,
                self.screen_rule,
                self.settings,
                fishing=self.fishing,
                active_task=self.active_task,
            )
        except Exception as exc:
            self._post("log", f"[Farm] Could not save profile: {exc}")

    # ------------------------------------------------------------------
    # Global hotkeys & app shutdown
    # ------------------------------------------------------------------

    def start_hotkeys(self) -> None:
        if not self.available or self._GlobalHotkeyManager is None:
            return
        if self._hotkeys is not None:
            return
        try:
            mgr = self._GlobalHotkeyManager(
                on_toggle_start=lambda: self._post("farm_hotkey", "toggle"),
                on_quick_snip=lambda: None,
                on_emergency_stop=lambda: self._post("farm_hotkey", "estop"),
            )
            mgr.start()
            self._hotkeys = mgr
        except Exception as exc:
            self._post("log", f"[Farm] Could not start hotkeys: {exc}")

    def stop_hotkeys(self) -> None:
        if self._hotkeys is not None:
            listener = getattr(self._hotkeys, "_listener", None)
            try:
                self._hotkeys.stop()
            except Exception:
                pass
            if listener is not None:
                try:
                    if listener.is_alive() and listener is not threading.current_thread():
                        listener.join(timeout=1.0)
                except Exception:
                    pass
            self._hotkeys = None

    def shutdown(self) -> None:
        self.stop_hotkeys()
        try:
            if self.available:
                if self._engine is not None:
                    self.stop(emergency=False)
                else:
                    self.started_at = None
                    self.save()
        finally:
            self._cancel_status_timer()
