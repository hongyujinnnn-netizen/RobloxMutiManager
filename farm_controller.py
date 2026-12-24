"""Adapter between the Farm UI and the `./core` automation engine.

Keeps all `core.*` imports lazy and isolated so missing optional dependencies
(mss, numpy, opencv-python, pynput) degrade gracefully without crashing the app.
"""

from __future__ import annotations

from pathlib import Path
import threading
import time
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from core.engine import EngineStatus, FarmEngine
    from core.farm_stats import FarmStatsData, FarmStatsStore
    from rbx_manager.platform.hotkey_registry import HotkeyConfig
    from rbx_manager.platform.hotkeys import ArmedBinding, GlobalHotkeyManager
    from rbx_manager.platform.input_controller import RobloxInputController
    from rbx_manager.platform.keybinds import KeyConflict
    from core.models import (
        AppSettings,
        AutoMineConfig,
        FarmRule,
        FishingConfig,
        SwitchHitConfig,
        TaskMode,
    )
    from rbx_manager.platform.window_manager import WindowInfo


class FarmController:
    """Thread-safe controller wrapping `core.engine.FarmEngine` and profile storage."""

    STATUS_THROTTLE_SEC: float = 0.125  # max ~8 status updates/sec
    STATS_FLUSH_INTERVAL_SEC: float = 5.0  # periodic disk flush while running

    def __init__(
        self,
        post: Callable[..., None],
        *,
        enable_hotkeys: bool = True,
        hotkeys_config: HotkeyConfig | None = None,
        stats_path: Path | None = None,
    ) -> None:
        self._post = post

        self.available: bool = False
        self.import_error: str | None = None
        self.active_task: Any = None
        self.switch_hit: Any = None
        self.fishing: Any = None
        self.auto_mine: Any = None
        self.settings: Any = None
        self.screen_rule: Any = None
        self.started_at: float | None = None
        self.profile_name: str = "farm_default"

        self._target_pid: int | None = None
        self._engine: FarmEngine | None = None
        self._stats_store: FarmStatsStore | None = None
        self._hotkeys: GlobalHotkeyManager | None = None
        self._initialized: bool = False

        # Runtime & periodic JSON flush tracking
        self._runtime_last_tick: float | None = None
        self._running_task_mode: Any = None
        self._last_stats_flush: float = 0.0

        # Core module / class handles populated on successful lazy import
        self._core_capture: Any = None
        self._core_storage: Any = None
        self._core_wm: Any = None
        self._ClickFastDetector: Any = None
        self._OreDetector: Any = None
        self._GlobalHotkeyManager: Any = None
        self._ArmedBinding: Any = None
        self._TaskMode: Any = None
        self._find_conflicts: Any = None
        self._find_all_conflicts: Any = None
        self._HotkeyConfig: Any = None
        self._HOTKEY_ACTIONS: tuple[Any, ...] = ()
        self._HOTKEY_ACTION_MAP: dict[str, Any] = {}
        self._fallback_controller: RobloxInputController | None = None

        # Centralized hotkey state
        self._hotkeys_cfg: Any = hotkeys_config
        self._hotkey_conflicts: dict[str, list[KeyConflict]] = {}
        self._disabled_for_conflict: set[str] = set()

        # Leading + trailing edge throttle state for EngineStatus updates
        self._status_lock = threading.Lock()
        self._last_status_emit: float = 0.0
        self._last_status_running: bool | None = None
        self._pending_status: EngineStatus | None = None
        self._status_timer: threading.Timer | None = None

        # Load lightweight hotkey + keybind modules independently so hotkeys
        # keep working even if optional vision dependencies fail to import.
        try:
            from rbx_manager.platform.hotkey_registry import HOTKEY_ACTION_MAP, HOTKEY_ACTIONS, HotkeyConfig
            from rbx_manager.platform.hotkeys import ArmedBinding, GlobalHotkeyManager
            from rbx_manager.platform.keybinds import find_all_conflicts, find_conflicts

            self._GlobalHotkeyManager = GlobalHotkeyManager
            self._ArmedBinding = ArmedBinding
            self._find_conflicts = find_conflicts
            self._find_all_conflicts = find_all_conflicts
            self._HotkeyConfig = HotkeyConfig
            self._HOTKEY_ACTIONS = HOTKEY_ACTIONS
            self._HOTKEY_ACTION_MAP = HOTKEY_ACTION_MAP
            if self._hotkeys_cfg is None:
                self._hotkeys_cfg = HotkeyConfig.defaults()
            else:
                self._hotkeys_cfg = HotkeyConfig.from_dict(self._hotkeys_cfg.to_dict())
        except Exception:
            pass

        try:
            import rbx_manager.platform.capture as core_capture
            import rbx_manager.storage.profiles as core_storage
            import rbx_manager.platform.window_manager as core_wm
            from core.engine import FarmEngine
            from core.farm_stats import FarmStatsStore
            from core.fishing import ClickFastDetector
            from core.mining import OreDetector
            from core.models import (
                AppSettings,
                AutoMineConfig,
                FishingConfig,
                SwitchHitConfig,
                TaskMode,
            )
        except Exception as exc:
            self.available = False
            self.import_error = str(exc)
            self._initialized = True
            if enable_hotkeys:
                self.start_hotkeys()
            return

        self._core_capture = core_capture
        self._core_storage = core_storage
        self._core_wm = core_wm
        self._ClickFastDetector = ClickFastDetector
        self._OreDetector = OreDetector
        self._TaskMode = TaskMode

        self.available = True
        self.import_error = None

        # Initialize safe defaults before attempting profile load
        self.active_task = TaskMode.SWITCH_HIT
        self.switch_hit = SwitchHitConfig()
        self.fishing = FishingConfig()
        self.auto_mine = AutoMineConfig()
        self.screen_rule = core_storage.create_default_screen_rule()
        self.screen_rule.enabled = False
        self.settings = AppSettings(last_profile_name=self.profile_name)

        self.load(self.profile_name)

        self._stats_store = FarmStatsStore(path=stats_path)
        saved_stats = self._stats_store.load()

        self._engine = FarmEngine(
            on_log=self._on_engine_log,
            on_status=self._on_engine_status,
        )
        self._engine.load_stats(saved_stats)
        self._initialized = True

        if enable_hotkeys:
            self.start_hotkeys()

    # ------------------------------------------------------------------
    # Engine callbacks (invoked from worker threads)
    # ------------------------------------------------------------------

    def _on_engine_log(self, msg: str) -> None:
        self._post("farm_log", msg)

    def _on_engine_status(self, st: EngineStatus) -> None:
        to_emit: EngineStatus | None = None
        with self._status_lock:
            now = time.monotonic()

            # Account elapsed runtime and sync stats into JSON store
            runtime_delta = 0.0
            if self._runtime_last_tick is not None:
                runtime_delta = max(0.0, now - self._runtime_last_tick)
                self._runtime_last_tick = now if st.running else None

            if not st.running:
                self.started_at = None
                self._running_task_mode = None

            if self._stats_store is not None:
                due_flush = (
                    (not st.running)
                    or (now - self._last_stats_flush) >= self.STATS_FLUSH_INTERVAL_SEC
                )
                try:
                    milestone = self._stats_store.sync_from_engine_status(
                        st,
                        runtime_delta_sec=runtime_delta,
                        persist=due_flush,
                    )
                    if due_flush or milestone:
                        self._last_stats_flush = now
                except Exception as exc:
                    self._post("log", f"[Farm] Could not save live status: {exc}")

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

        # Pick up any external JSON edits before starting a new run
        if self._stats_store is not None:
            try:
                if self._stats_store.reload_if_changed():
                    self._engine.load_stats(self._stats_store.snapshot())
            except Exception:
                pass

        now = time.monotonic()
        with self._status_lock:
            self.started_at = now
            self._runtime_last_tick = now
            self._running_task_mode = self.active_task
            self._last_stats_flush = now
        ok = self._engine.start(
            self.switch_hit,
            self.screen_rule,
            self.settings,
            fishing=self.fishing,
            active_task=self.active_task,
            auto_mine=self.auto_mine,
            estop_key_label=self.get_hotkey_display("farm_estop"),
        )
        if not ok:
            with self._status_lock:
                self.started_at = None
                self._runtime_last_tick = None
                self._running_task_mode = None
            self._post("toast", "Could not start farm engine.", "warn")
            return False

        return True

    def stop(self, emergency: bool = False) -> None:
        if not self.available or self._engine is None:
            return
        was_running = self.is_running()
        try:
            if was_running or emergency:
                self._engine.stop(emergency=emergency)
        finally:
            with self._status_lock:
                if self._runtime_last_tick is not None and self._stats_store is not None:
                    delta = max(0.0, time.monotonic() - self._runtime_last_tick)
                    task_to_credit = (
                        self._running_task_mode
                        if self._running_task_mode is not None
                        else self.active_task
                    )
                    try:
                        self._stats_store.add_runtime(task_to_credit, delta, persist=True)
                    except Exception:
                        pass
                elif was_running and self._stats_store is not None:
                    try:
                        self._stats_store.save()
                    except Exception:
                        pass
                self.started_at = None
                self._runtime_last_tick = None
                self._running_task_mode = None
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
            auto_mine=self.auto_mine,
        )
        if self._initialized:
            self._revalidate_hotkeys(emit_change=True)

    def pause_farm_input(self) -> bool:
        if not self.available or self._engine is None:
            return False
        return bool(self._engine.pause_input())

    def resume_farm_input(self) -> None:
        if not self.available or self._engine is None:
            return
        self._engine.resume_input()

    def get_input_controller(self) -> RobloxInputController | None:
        if self._engine is not None:
            return self._engine.controller
        if self._fallback_controller is None:
            try:
                from rbx_manager.platform.input_controller import RobloxInputController

                self._fallback_controller = RobloxInputController()
            except Exception:
                return None
        return self._fallback_controller

    def _coerce_task_mode(self, task: Any) -> Any:
        if task is None or self._TaskMode is None:
            return None
        if isinstance(task, self._TaskMode):
            return task
        raw = str(getattr(task, "value", task) or "").strip().lower()
        try:
            return self._TaskMode(raw)
        except ValueError:
            return None

    def get_saved_stats(self, *, reload_from_disk: bool = True) -> FarmStatsData | None:
        """Read current Live Status stats from `data/farm_stats.json`."""
        if not self.available or self._stats_store is None:
            return None
        reloaded = False
        if reload_from_disk and not self.is_running():
            try:
                reloaded = self._stats_store.reload_if_changed()
            except Exception:
                reloaded = False
        snap = self._stats_store.snapshot(reload_from_disk=False)
        if reloaded and self._engine is not None and not self.is_running():
            self._engine.load_stats(snap)
        return snap

    def get_stats_path(self) -> Path | None:
        if self._stats_store is None:
            return None
        return self._stats_store.path

    def get_session_elapsed(self) -> float:
        with self._status_lock:
            if self.started_at is None:
                return 0.0
            return max(0.0, time.monotonic() - self.started_at)

    def get_total_runtime_sec(self, task: Any = None) -> float:
        """Return total saved runtime for `task` plus any uncredited live delta."""
        if not self.available or self._stats_store is None:
            return 0.0
        target = task if task is not None else self.active_task
        target_val = str(getattr(target, "value", target) or "switch_hit").strip().lower()
        with self._status_lock:
            base = self._stats_store.runtime_exact(target_val)
            if self._runtime_last_tick is not None and self._running_task_mode is not None:
                run_val = str(
                    getattr(self._running_task_mode, "value", self._running_task_mode) or ""
                ).strip().lower()
                if run_val == target_val:
                    base += max(0.0, time.monotonic() - self._runtime_last_tick)
            return base

    def reset_stats(self, task: Any = None) -> FarmStatsData | None:
        """Reset stats for one task (e.g. `TaskMode.FISHING`) or all tasks (`task=None`)."""
        if not self.available or self._engine is None:
            return None
        target_mode = self._coerce_task_mode(task)
        self._engine.reset_stats(target_mode)
        with self._status_lock:
            now = time.monotonic()
            if self.is_running():
                if target_mode is None or target_mode == self._running_task_mode:
                    self.started_at = now
                    self._runtime_last_tick = now
                    self._last_stats_flush = now
            if self._stats_store is None:
                return None
            if target_mode is None:
                return self._stats_store.reset_all()
            return self._stats_store.reset_task(target_mode)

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

    def test_ore_detection(self) -> None:
        if not self.available or self._OreDetector is None:
            self._post("farm_mine_test", False, "Farm engine unavailable.")
            return

        scan_target = self.settings.scan_target

        def _worker() -> None:
            try:
                scan_rect, target_desc = self._core_capture.resolve_scan_rect(scan_target)
                if scan_rect is None:
                    self._post("farm_mine_test", False, str(target_desc))
                    return
                bgr = self._core_capture.capture_region_bgr(scan_rect)
                if bgr is None:
                    self._post("farm_mine_test", False, "Screen capture failed")
                    return
                img = self._core_capture.bgr_to_pil(bgr)
                ores = self._OreDetector.detect(img)
                if ores:
                    nearest = ores[0]
                    detail = f"{len(ores)} ore(s) found · nearest dist={nearest.dist_norm:.2f}"
                    self._post("farm_mine_test", True, detail)
                else:
                    self._post("farm_mine_test", False, "0 ores visible in current frame")
            except Exception as exc:
                self._post("farm_mine_test", False, f"Detection error: {exc}")

        threading.Thread(target=_worker, name="FarmTestOreDetect", daemon=True).start()

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def load(self, profile: str = "farm_default") -> None:
        if not self.available or self._core_storage is None:
            return
        self.profile_name = profile
        try:
            active_task, switch_hit, fishing, screen_rule, settings, auto_mine = (
                self._core_storage.load_profile(profile)
            )
            screen_rule.enabled = False
            self.active_task = active_task
            self.switch_hit = switch_hit
            self.fishing = fishing
            self.auto_mine = auto_mine
            self.screen_rule = screen_rule
            self.settings = settings
            if self._initialized:
                self._revalidate_hotkeys(emit_change=True)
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
                auto_mine=self.auto_mine,
            )
        except Exception as exc:
            self._post("log", f"[Farm] Could not save profile: {exc}")

    # ------------------------------------------------------------------
    # Centralized hotkey validation & live re-arming
    # ------------------------------------------------------------------

    def get_hotkey_display(self, action_id: str) -> str:
        if self._hotkeys_cfg is None:
            adef = self._HOTKEY_ACTION_MAP.get(action_id)
            return adef.default_key.upper() if adef and adef.default_key else "—"
        return self._hotkeys_cfg.display(action_id)

    def check_hotkey_conflict(
        self,
        action_id: str,
        candidate_binding: str,
        *,
        all_bindings: dict[str, Any] | None = None,
    ) -> list[KeyConflict]:
        if self._find_conflicts is None:
            return []
        adef = self._HOTKEY_ACTION_MAP.get(action_id)
        allow_chord = adef.allow_chord if adef is not None else True
        can_unbind = adef.can_disable if adef is not None else True
        labels = {aid: a.label for aid, a in self._HOTKEY_ACTION_MAP.items()}
        bmap = (
            all_bindings
            if all_bindings is not None
            else (self._hotkeys_cfg.bindings if self._hotkeys_cfg is not None else {})
        )
        return list(
            self._find_conflicts(
                candidate_binding,
                action_id=action_id,
                all_bindings=bmap,
                action_labels=labels,
                allow_chord=allow_chord,
                can_unbind=can_unbind,
                app_settings=self.settings,
                switch_hit=self.switch_hit,
                screen_rule=self.screen_rule,
            )
        )

    def get_hotkey_conflicts(self) -> dict[str, list[KeyConflict]]:
        return {aid: list(cs) for aid, cs in self._hotkey_conflicts.items()}

    def _build_armed_bindings(self) -> dict[str, ArmedBinding]:
        if self._hotkeys_cfg is None or self._ArmedBinding is None:
            return {}
        armed: dict[str, ArmedBinding] = {}
        for adef in self._HOTKEY_ACTIONS:
            aid = adef.id
            if aid in self._hotkey_conflicts or aid in self._disabled_for_conflict:
                continue
            b = self._hotkeys_cfg.get(aid)
            if adef.can_disable and not b.enabled:
                continue
            if not b.key:
                continue
            ab = self._ArmedBinding.from_binding(
                aid,
                b.key,
                trigger=adef.trigger,
                double_press=bool(b.double_press and adef.supports_double_press),
            )
            if ab is not None:
                armed[aid] = ab
        return armed

    def _sync_listener_bindings(self) -> None:
        if self._hotkeys is not None:
            self._hotkeys.set_bindings(self._build_armed_bindings())

    def _compute_all_conflicts(self) -> dict[str, list[KeyConflict]]:
        if self._find_all_conflicts is None or self._hotkeys_cfg is None:
            return {}
        return self._find_all_conflicts(
            self._hotkeys_cfg,
            app_settings=self.settings,
            switch_hit=self.switch_hit,
            screen_rule=self.screen_rule,
        )

    def _revalidate_hotkeys(self, *, emit_change: bool = True) -> dict[str, list[KeyConflict]]:
        if self._hotkeys_cfg is None:
            return {}
        prev = {aid: list(cs) for aid, cs in self._hotkey_conflicts.items()}
        conflicts = self._compute_all_conflicts()
        self._hotkey_conflicts = conflicts
        self._sync_listener_bindings()
        if emit_change and conflicts != prev:
            self._post("hotkey_conflicts", {aid: list(cs) for aid, cs in conflicts.items()})
        return conflicts

    def update_hotkeys(
        self,
        cfg: HotkeyConfig,
        *,
        emit_conflicts: bool = True,
    ) -> dict[str, list[KeyConflict]]:
        """Update all hotkey bindings, validate conflicts, and re-arm listener live."""
        if self._HotkeyConfig is not None:
            self._hotkeys_cfg = self._HotkeyConfig.from_dict(cfg.to_dict())
        else:
            self._hotkeys_cfg = cfg
        self._disabled_for_conflict.clear()
        conflicts = self._compute_all_conflicts()
        self._hotkey_conflicts = conflicts
        self._sync_listener_bindings()
        if conflicts and emit_conflicts:
            self._post("hotkey_conflicts", {aid: list(cs) for aid, cs in conflicts.items()})
        return conflicts

    def disable_hotkey_for_conflict(self, action_id: str) -> None:
        """Temporarily disarm one action while an invalid candidate binding is displayed."""
        self._disabled_for_conflict.add(action_id)
        self._sync_listener_bindings()

    def clear_hotkey_conflict_override(self, action_id: str | None = None) -> None:
        if action_id is None:
            self._disabled_for_conflict.clear()
        else:
            self._disabled_for_conflict.discard(action_id)
        self._sync_listener_bindings()

    def set_hotkey_capture_suppressed(self, suppressed: bool) -> None:
        """Suppress global hotkeys while Settings captures a new key binding."""
        if self._hotkeys is not None:
            self._hotkeys.set_capture_suppressed(suppressed)

    # ------------------------------------------------------------------
    # Global hotkeys & app shutdown
    # ------------------------------------------------------------------

    def start_hotkeys(self) -> None:
        if self._GlobalHotkeyManager is None:
            return
        if self._hotkeys is not None:
            return
        try:
            self._hotkey_conflicts = self._compute_all_conflicts()
            mgr = self._GlobalHotkeyManager(
                on_action=lambda aid, phase="fire": self._post("hotkey", aid, phase),
                bindings=self._build_armed_bindings(),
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
