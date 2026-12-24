"""Generic background farm engine lifecycle manager.

Dispatches registered FarmFeature plugins via `rbx_manager.features.registry`
without importing any concrete feature implementation.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Callable

import mss
from PIL import Image

from rbx_manager.vision.matcher import VisualMatcher
from rbx_manager.models import HOTBAR_KEYS, AppSettings, FarmRule
from rbx_manager.farm.base import FarmTask, TaskContext
from rbx_manager.features import registry as feature_registry
from rbx_manager.platform.capture import bgr_to_pil, capture_region_bgr, resolve_scan_rect
from rbx_manager.platform.input_controller import RobloxInputController
from rbx_manager.platform.window_manager import find_roblox_window, focus_window


@dataclass
class EngineStatus:
    running: bool
    state_label: str
    task_mode: str = ""
    move_status: str = ""
    feature_stats: dict[str, Any] = field(default_factory=dict)
    feature_live: dict[str, Any] = field(default_factory=dict)
    stats_milestone: bool | None = None


class FarmEngine:
    """Manages lifecycle, threads, input pause, and status dispatch for FarmTask plugins."""

    def __init__(
        self,
        matcher: VisualMatcher | None = None,
        controller: RobloxInputController | None = None,
        on_log: Callable[[str], None] | None = None,
        on_status: Callable[[EngineStatus], None] | None = None,
        ocr_fn: Any = None,
    ) -> None:
        self.matcher = matcher or VisualMatcher()
        self.controller = controller or RobloxInputController()
        self._on_log = on_log
        self._on_status = on_status
        self._ocr_fn_override = ocr_fn

        self._lock = threading.RLock()
        self._active_task: str = feature_registry.DEFAULT_FEATURE_ID
        self._feature_configs: dict[str, Any] = {}
        self._feature_stats: dict[str, dict[str, Any]] = {}
        self._feature_live: dict[str, dict[str, Any]] = {}
        self._screen_rule: FarmRule | None = None
        self._settings = AppSettings()

        self._stop_event = threading.Event()
        self._input_paused = threading.Event()
        self._thread: threading.Thread | None = None
        self._task: FarmTask | None = None
        self._move_status = ""

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop_event.is_set()

    def pause_input(self) -> bool:
        """Temporarily pause all farm keyboard/mouse output (e.g. during quick respawn)."""
        if not self.is_running:
            return False
        self._input_paused.set()
        self.controller.release_all(
            (*HOTBAR_KEYS, "e", "w", "a", "s", "d", "left", "right", "i", "o", "space", "shift")
        )
        return True

    def resume_input(self) -> None:
        """Resume farm input after pause_input()."""
        self._input_paused.clear()

    def _get_settings(self) -> AppSettings:
        with self._lock:
            return self._settings

    def _get_screen_rule(self) -> FarmRule | None:
        with self._lock:
            return self._screen_rule

    def _task_id(self, task: Any = None) -> str:
        t = self._active_task if task is None else task
        return str(getattr(t, "value", t) or feature_registry.DEFAULT_FEATURE_ID).strip().lower()

    def _get_feature_config(self, feature_id: str, config_cls: type | None = None) -> Any:
        with self._lock:
            cfg = self._feature_configs.get(feature_id)
            if cfg is None and config_cls is not None:
                cfg = config_cls()
                self._feature_configs[feature_id] = cfg
            return cfg

    def get_feature_stats(self, feature_id: str) -> dict[str, Any]:
        key = str(getattr(feature_id, "value", feature_id) or "").strip().lower()
        with self._lock:
            return dict(self._feature_stats.get(key, {}))

    def update_config(
        self,
        feature_configs: dict[str, Any] | None,
        screen_rule: FarmRule | None,
        settings: AppSettings,
        active_task: Any | None = None,
    ) -> None:
        task_ref: FarmTask | None = None
        task_cfg = None
        with self._lock:
            if isinstance(feature_configs, dict):
                for fid, cfg in feature_configs.items():
                    key = str(fid).strip().lower()
                    if hasattr(cfg, "to_dict") and hasattr(cfg.__class__, "from_dict"):
                        self._feature_configs[key] = cfg.__class__.from_dict(cfg.to_dict())
                    else:
                        self._feature_configs[key] = cfg
            if active_task is not None:
                self._active_task = self._task_id(active_task)
            self._screen_rule = screen_rule
            self._settings = settings
            task_ref = self._task
            task_cfg = self._feature_configs.get(self._active_task)
        if task_ref is not None:
            task_ref.on_config_changed(task_cfg)

    def load_stats(self, stats: Any) -> None:
        """Hydrate cumulative engine counters from persisted JSON stats."""
        sections = getattr(stats, "feature_sections", None)
        if not isinstance(sections, dict):
            return
        with self._lock:
            self._feature_stats = {
                str(k): dict(v) for k, v in sections.items() if isinstance(v, dict)
            }

    def reset_stats(self, task: Any | None = None) -> None:
        """Reset stats for all tasks (task=None) or a single feature ID."""
        task_key = None if task is None else self._task_id(task)
        task_ref: FarmTask | None = None
        with self._lock:
            if task_key is None:
                self._feature_stats.clear()
                self._feature_live.clear()
                task_ref = self._task
            else:
                self._feature_stats[task_key] = {}
                self._feature_live.pop(task_key, None)
                if self._active_task == task_key:
                    task_ref = self._task
        if task_ref is not None and hasattr(task_ref, "reset_stats"):
            task_ref.reset_stats()

    def _log(self, msg: str) -> None:
        if self._on_log:
            self._on_log(msg)

    def _emit_status(
        self,
        running: bool,
        label: str,
        hps: float = 0.0,
        *,
        move_status: str | None = None,
        feature_stats: dict[str, Any] | None = None,
        feature_live: dict[str, Any] | None = None,
        stats_milestone: bool | None = None,
    ) -> None:
        del hps
        active_id = self._task_id()
        if move_status is not None:
            self._move_status = move_status
        if isinstance(feature_stats, dict):
            sec = self._feature_stats.setdefault(active_id, {})
            sec.update(feature_stats)
        if running and isinstance(feature_live, dict):
            self._feature_live[active_id] = dict(feature_live)
        elif not running:
            self._feature_live.pop(active_id, None)

        if self._on_status:
            self._on_status(
                EngineStatus(
                    running=running,
                    state_label=label,
                    task_mode=active_id,
                    move_status=self._move_status if running else "",
                    feature_stats=dict(self._feature_stats.get(active_id, {})),
                    feature_live=dict(self._feature_live.get(active_id, {})) if running else {},
                    stats_milestone=stats_milestone,
                )
            )

    def _capture_pil_frame(self, sct: mss.mss, settings: AppSettings) -> Image.Image | None:
        img, _ = self._capture_pil_with_rect(sct, settings)
        return img

    def _capture_pil_with_rect(self, sct: mss.mss, settings: AppSettings):
        scan_rect, _ = resolve_scan_rect(settings.scan_target)
        if scan_rect is None:
            return None, None
        bgr = capture_region_bgr(scan_rect, sct=sct)
        if bgr is None:
            return None, scan_rect
        return bgr_to_pil(bgr), scan_rect

    def start(
        self,
        feature_configs: dict[str, Any] | None,
        screen_rule: FarmRule | None,
        settings: AppSettings,
        active_task: Any = None,
        estop_key_label: str = "F8",
    ) -> bool:
        if self.is_running:
            return False

        feature, fell_back = feature_registry.resolve_feature(active_task)
        if fell_back:
            raw_id = getattr(active_task, "value", active_task)
            self._log(f"Unknown or disabled task '{raw_id}'; falling back to {feature.label}.")

        self.update_config(
            feature_configs,
            screen_rule,
            settings,
            active_task=feature.id,
        )

        cfg = self._get_feature_config(feature.id, feature.config_cls)
        can_start_fn = getattr(feature, "can_start", None)
        if callable(can_start_fn):
            ok_ready, reason = can_start_fn(cfg, screen_rule)
            if not ok_ready:
                self._log(reason or f"Cannot start {feature.label}.")
                return False

        if settings.auto_focus_roblox_on_start:
            win = find_roblox_window()
            if win:
                focus_window(win.hwnd)
                self._log("Focused Roblox Player window.")

        self._stop_event.clear()
        self._input_paused.clear()
        self._move_status = ""
        self._feature_live.pop(feature.id, None)

        ctx = TaskContext(
            controller=self.controller,
            stop_event=self._stop_event,
            input_paused=self._input_paused,
            lock=self._lock,
            emit_status=self._emit_status,
            log=self._log,
            stats=self._feature_stats.setdefault(feature.id, {}),
            get_settings=self._get_settings,
            capture=capture_region_bgr,
            get_config=lambda fid=feature.id, cls=feature.config_cls: self._get_feature_config(fid, cls),
            capture_pil_frame=lambda sct, s: self._capture_pil_frame(sct, s),
            capture_pil_with_rect=lambda sct, s: self._capture_pil_with_rect(sct, s),
            matcher=self.matcher,
            estop_key_label=estop_key_label,
            ocr_fn=self._ocr_fn_override,
            get_screen_rule=self._get_screen_rule,
            engine=self,
        )
        self._task = feature.create_task(ctx)
        thread_name = getattr(feature, "thread_name", f"{feature.id}_worker")
        self._thread = threading.Thread(
            target=self._task.run,
            args=(self._stop_event,),
            name=thread_name,
            daemon=True,
        )
        self._thread.start()
        return True

    def stop(self, emergency: bool = False) -> None:
        was_running = self.is_running
        task_ref = self._task
        self._stop_event.set()
        self._input_paused.clear()
        self.controller.release_all(
            (*HOTBAR_KEYS, "e", "w", "a", "s", "d", "left", "right", "i", "o", "space", "shift")
        )
        if task_ref is not None and hasattr(task_ref, "stop"):
            task_ref.stop()
        th = self._thread
        if th and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=1.5)
        self._thread = None
        self._task = None
        self._move_status = ""
        self._feature_live.clear()
        if was_running or emergency:
            prefix = "EMERGENCY STOP" if emergency else "STOPPED"
            self._log(f"{prefix} — all keys released.")
            self._emit_status(False, "Stopped", 0.0)
