"""Background Switch Hit + concurrent Auto Move (Off / Auto Monster / Random) + Visual Screen engine."""

from __future__ import annotations

import os
import random
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import mss
import numpy as np
from PIL import Image

from rbx_manager.farm.base import FarmTask, TaskContext
from rbx_manager.features import registry as feature_registry
from rbx_manager.platform.capture import bgr_to_pil, capture_region_bgr, resolve_scan_rect
from core.farm_stats import FarmStatsData, MAX_FISHING_HISTORY
from core.fishing import (
    CaughtItem,
    ClickFastDetector,
    FishingBannerDetector,
    FishingItemDetector,
    OcrFn,
    WinOcrWorker,
)
from core.hotbar import compute_scaled_hotbar, detect_hotbar_from_frame, get_slot_screen_point
from rbx_manager.platform.input_controller import RobloxInputController, interruptible_sleep
from core.matcher import VisualMatcher
from core.models import (
    HOTBAR_KEYS,
    ActionType,
    AppSettings,
    AutoMineConfig,
    FarmRule,
    FishingConfig,
    HitMode,
    MatchResult,
    MoveMode,
    SwitchHitConfig,
    SwitchMethod,
    TaskMode,
)
from core.hunt import HuntStateMachine, plan_search_miss_actions
from core.mining import MineStateMachine, OreDetector
from core.navigation import (
    LANDMARK_RETREAT_DIST,
    MonsterAppearanceDetector,
    MonsterDetector,
    NoGoMemory,
    ObstacleMap,
    WallStuckHelper,
    choose_safe_direction,
    pick_patrol_step,
    vector_to_wasd,
)
from rbx_manager.platform.window_manager import find_roblox_window, focus_window, is_roblox_focused


@dataclass
class EngineStatus:
    running: bool
    state_label: str
    task_mode: TaskMode = TaskMode.SWITCH_HIT
    active_slot: str = ""
    total_swings: int = 0
    total_loops: int = 0
    hits_per_sec: float = 0.0
    screen_triggers: int = 0
    move_status: str = ""
    fishing_loops: int = 0
    fishing_catches: int = 0
    fishing_items: dict[str, int] = field(default_factory=dict)
    fishing_item_history: list[tuple[str, str, int]] = field(default_factory=list)
    fishing_last_item: str = ""
    fishing_water_misses: int = 0
    fishing_stop_reason: str = ""
    kills: int = 0
    avg_ttk: float = 0.0
    ttk_sum_sec: float = 0.0
    ttk_count: int = 0
    ores_mined: int = 0
    ores_detected: int = 0


class FarmEngine:
    """Runs Switch Hit hotbar cycling concurrently with optional Auto Monster / Random Move."""

    FISHING_MAX_WATER_MISSES: int = 3
    FISHING_POST_REEL_SCAN_SEC: float = 2.2
    FISHING_BANNER_CLEAR_MAX_SEC: float = 1.8

    def __init__(
        self,
        matcher: VisualMatcher | None = None,
        controller: RobloxInputController | None = None,
        on_log: Callable[[str], None] | None = None,
        on_status: Callable[[EngineStatus], None] | None = None,
        ocr_fn: OcrFn | None = None,
    ) -> None:
        self.matcher = matcher or VisualMatcher()
        self.controller = controller or RobloxInputController()
        self._on_log = on_log
        self._on_status = on_status
        self._ocr_fn_override = ocr_fn

        self._lock = threading.Lock()
        self._active_task = TaskMode.SWITCH_HIT
        self._switch_hit = SwitchHitConfig()
        self._fishing = FishingConfig()
        self._auto_mine = AutoMineConfig()
        self._screen_rule: FarmRule | None = None
        self._settings = AppSettings()

        self._stop_event = threading.Event()
        self._input_paused = threading.Event()
        self._thread: threading.Thread | None = None
        self._move_thread: threading.Thread | None = None
        self._task: FarmTask | None = None

        self._active_slot = ""
        self._move_status = ""
        self._total_swings = 0
        self._total_loops = 0
        self._fishing_loops = 0
        self._fishing_catches = 0
        self._fishing_items: dict[str, int] = {}
        self._fishing_item_history: list[tuple[str, str, int]] = []
        self._fishing_last_item = ""
        self._fishing_water_misses = 0
        self._fishing_stop_reason = ""
        self._screen_triggers = 0
        self._last_screen_scan = 0.0
        self._last_screen_trigger = 0.0
        self._last_anti_afk = 0.0
        self._nogo_mem = NoGoMemory()
        self._last_nogo_log = 0.0
        self._last_nogo_debug_save = 0.0
        self._hunt = HuntStateMachine()
        self._mine = MineStateMachine()
        self._ores_detected = 0
        self._last_hunt_debug_save = 0.0
        self._last_mine_debug_save = 0.0
        self._last_approach_log = 0.0
        self._last_mine_approach_log = 0.0

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop_event.is_set()

    def pause_input(self) -> bool:
        """Temporarily pause all farm keyboard/mouse output (e.g. during quick respawn)."""
        if not self.is_running:
            return False
        self._input_paused.set()
        self.controller.release_all((*HOTBAR_KEYS, "e", "w", "a", "s", "d", "left", "right", "i", "o", "space", "shift"))
        return True

    def resume_input(self) -> None:
        """Resume farm input after pause_input()."""
        self._input_paused.clear()

    def _get_settings(self) -> AppSettings:
        with self._lock:
            return self._settings

    def update_config(
        self,
        switch_hit: SwitchHitConfig,
        screen_rule: FarmRule | None,
        settings: AppSettings,
        fishing: FishingConfig | None = None,
        active_task: TaskMode | None = None,
        auto_mine: AutoMineConfig | None = None,
    ) -> None:
        task_ref: FarmTask | None = None
        task_cfg = None
        with self._lock:
            self._switch_hit = SwitchHitConfig.from_dict(switch_hit.to_dict())
            if fishing is not None:
                self._fishing = FishingConfig.from_dict(fishing.to_dict())
            if auto_mine is not None:
                self._auto_mine = AutoMineConfig.from_dict(auto_mine.to_dict())
            if active_task is not None:
                self._active_task = active_task
            self._screen_rule = screen_rule
            self._settings = settings
            task_ref = self._task
            if self._active_task == TaskMode.FISHING:
                task_cfg = self._fishing
            elif self._active_task == TaskMode.AUTO_MINE:
                task_cfg = self._auto_mine
            else:
                task_cfg = self._switch_hit
        if task_ref is not None:
            task_ref.on_config_changed(task_cfg)

    def load_stats(self, stats: FarmStatsData) -> None:
        """Hydrate cumulative engine counters from persisted JSON stats."""
        with self._lock:
            self._total_swings = max(0, int(stats.switch_hit.swings))
            self._total_loops = max(0, int(stats.switch_hit.loops))
            self._hunt.hydrate_stats(
                stats.switch_hit.kills,
                stats.switch_hit.ttk_sum_sec,
                stats.switch_hit.ttk_count,
            )

            self._fishing_loops = max(0, int(stats.fishing.casts))
            self._fishing_catches = max(0, int(stats.fishing.catches))
            self._fishing_items = {
                str(k): max(0, int(v))
                for k, v in stats.fishing.items_total.items()
                if str(k).strip()
            }
            self._fishing_item_history = list(stats.fishing.history_tuples()[-MAX_FISHING_HISTORY:])
            self._fishing_last_item = str(stats.fishing.last_item or "")
            self._fishing_stop_reason = str(stats.fishing.last_stop_reason or "")
            self._fishing_water_misses = 0

            self._mine.ores_mined = max(0, int(stats.auto_mine.ores_mined))

    def reset_stats(self, task: TaskMode | None = None) -> None:
        """Reset stats for all tasks (task=None) or a single TaskMode."""
        with self._lock:
            if task is None or task == TaskMode.SWITCH_HIT:
                self._total_swings = 0
                self._total_loops = 0
                self._screen_triggers = 0
                self._active_slot = ""
                self._hunt.reset_stats()
            if task is None or task == TaskMode.FISHING:
                self._fishing_loops = 0
                self._fishing_catches = 0
                self._fishing_items.clear()
                self._fishing_item_history.clear()
                self._fishing_last_item = ""
                self._fishing_water_misses = 0
                self._fishing_stop_reason = ""
            if task is None or task == TaskMode.AUTO_MINE:
                self._ores_detected = 0
                self._mine.reset_stats()

    def _log(self, msg: str) -> None:
        if self._on_log:
            self._on_log(msg)

    def _emit_status(self, running: bool, label: str, hps: float = 0.0) -> None:
        if self._on_status:
            self._on_status(
                EngineStatus(
                    running=running,
                    state_label=label,
                    task_mode=self._active_task,
                    active_slot=self._active_slot if running else "",
                    total_swings=self._total_swings,
                    total_loops=self._total_loops,
                    hits_per_sec=hps,
                    screen_triggers=self._screen_triggers,
                    move_status=self._move_status if running else "",
                    fishing_loops=self._fishing_loops,
                    fishing_catches=self._fishing_catches,
                    fishing_items=dict(self._fishing_items),
                    fishing_item_history=list(self._fishing_item_history),
                    fishing_last_item=self._fishing_last_item,
                    fishing_water_misses=self._fishing_water_misses,
                    fishing_stop_reason=self._fishing_stop_reason,
                    kills=self._hunt.kills,
                    avg_ttk=self._hunt.avg_ttk,
                    ttk_sum_sec=self._hunt.ttk_sum_sec,
                    ttk_count=self._hunt.ttk_count,
                    ores_mined=self._mine.ores_mined,
                    ores_detected=self._ores_detected if running else 0,
                )
            )

    def start(
        self,
        switch_hit: SwitchHitConfig,
        screen_rule: FarmRule | None,
        settings: AppSettings,
        fishing: FishingConfig | None = None,
        active_task: TaskMode = TaskMode.SWITCH_HIT,
        auto_mine: AutoMineConfig | None = None,
        estop_key_label: str = "F8",
    ) -> bool:
        if self.is_running:
            return False

        feature, fell_back = feature_registry.resolve_feature(active_task)
        if fell_back:
            raw_id = getattr(active_task, "value", active_task)
            self._log(f"Unknown or disabled task '{raw_id}'; falling back to {feature.label}.")
        resolved_task = TaskMode(feature.id)

        fish_cfg = fishing if fishing is not None else FishingConfig()
        mine_cfg = auto_mine if auto_mine is not None else AutoMineConfig()
        self.update_config(
            switch_hit,
            screen_rule,
            settings,
            fishing=fish_cfg,
            active_task=resolved_task,
            auto_mine=mine_cfg,
        )

        if feature.id == "switch_hit":
            switch_ready = switch_hit.enabled and len(switch_hit.valid_slots()) > 0
            screen_ready = bool(screen_rule and screen_rule.enabled and screen_rule.is_configured())
            if not switch_ready and not screen_ready:
                self._log(
                    "Cannot start: select at least one Switch Hit slot (1–0) or enable a configured Auto Screen Trigger."
                )
                return False

        if settings.auto_focus_roblox_on_start:
            win = find_roblox_window()
            if win:
                focus_window(win.hwnd)
                self._log("Focused Roblox Player window.")

        self._stop_event.clear()
        self._input_paused.clear()
        self._active_slot = ""
        self._move_status = ""
        self._last_screen_scan = 0.0
        self._last_screen_trigger = 0.0
        self._last_anti_afk = time.monotonic()
        self._nogo_mem.clear()
        self._last_nogo_log = 0.0
        self._last_nogo_debug_save = 0.0
        self._last_hunt_debug_save = 0.0
        self._last_mine_debug_save = 0.0
        self._last_approach_log = 0.0
        self._last_mine_approach_log = 0.0
        self._ores_detected = 0
        # Reset transient hunt & mine tracker state while preserving cumulative session stats
        self._hunt.tracker.reset()
        self._hunt.confirmer.reset_target()
        self._hunt.state = "SEARCH"
        self._hunt.state_entered_t = time.monotonic()
        self._hunt.miss_scans = 0
        self._hunt.last_status_text = "Searching"
        self._mine.reset_session(now=time.monotonic())

        if feature.id == "fishing":
            self._fishing_water_misses = 0
            self._fishing_stop_reason = ""

        ctx = TaskContext(
            controller=self.controller,
            stop_event=self._stop_event,
            input_paused=self._input_paused,
            lock=self._lock,
            emit_status=self._emit_status,
            log=self._log,
            stats=None,
            get_settings=self._get_settings,
            capture=capture_region_bgr,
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

        if feature.id == "fishing":
            mb_txt = "Multi-Burst ON" if fish_cfg.keep_clicking_while_visible else "Single Burst"
            self._log(
                f"STARTED [FISHING]: Hold {fish_cfg.hold_seconds:.1f}s | Wait {fish_cfg.wait_timeout_seconds:.1f}s | "
                f"{fish_cfg.click_count}x @ {fish_cfg.click_interval_ms}ms | Pos ({fish_cfg.cast_x}, {fish_cfg.cast_y}) | "
                f"{mb_txt}. Press {estop_key_label} for Emergency Stop."
            )
            self._emit_status(True, "Starting Fishing...", 0.0)
            return True

        if feature.id == "auto_mine":
            cam_txt = "Smart Cam ON" if mine_cfg.smart_camera else "Smart Cam OFF"
            early_txt = ", early-leave ON" if mine_cfg.early_leave_on_break else ""
            self._log(
                f"STARTED [AUTO MINE]: Wait {mine_cfg.mine_wait_sec:.1f}s{early_txt} | "
                f"Step {mine_cfg.move_step_ms}ms | Near {mine_cfg.mine_radius:.2f} | {cam_txt}. "
                f"Press {estop_key_label} for Emergency Stop."
            )
            self._emit_status(True, "Starting Auto Mine...", 0.0)
            return True

        wait_s = max(0.0, min(60.0, switch_hit.move_pause_ms / 1000.0))
        cam_tag = ", Smart Cam" if switch_hit.smart_camera else ""
        nogo_tag = ", no-go on" if switch_hit.avoid_landmarks else ""
        hunt_tag = f", {switch_hit.hunt_mode}" if switch_hit.move_mode == MoveMode.AUTO_MONSTER else ""
        move_desc = {
            MoveMode.OFF: "Off",
            MoveMode.AUTO_MONSTER: (
                f"Auto Monster ({switch_hit.move_step_ms}ms, wait {wait_s:.1f}s{cam_tag}, "
                f"wall-back {switch_hit.wall_stuck_timeout_sec:.0f}s{nogo_tag}{hunt_tag})"
            ),
            MoveMode.RANDOM: f"Random Move ({switch_hit.move_step_ms}ms, wait {wait_s:.1f}s{nogo_tag})",
        }.get(switch_hit.move_mode, "Off")

        parts: list[str] = []
        if switch_hit.enabled and switch_hit.valid_slots():
            parts.append(f"Switch Hit [{switch_hit.loop_preview()}] | Move: {move_desc}")
        if screen_rule and screen_rule.enabled and screen_rule.is_configured():
            parts.append(f"Auto Screen [{screen_rule.name}]")
        self._log(f"STARTED: {' + '.join(parts)}. Press {estop_key_label} for Emergency Stop.")
        self._emit_status(True, "Starting...", 0.0)
        return True

    def stop(self, emergency: bool = False) -> None:
        was_running = self.is_running
        self._stop_event.set()
        self._input_paused.clear()
        self.controller.release_all((*HOTBAR_KEYS, "e", "w", "a", "s", "d", "left", "right", "i", "o", "space", "shift"))
        for th in (self._move_thread, self._thread):
            if th and th.is_alive() and th is not threading.current_thread():
                th.join(timeout=1.5)
        self._move_thread = None
        self._thread = None
        self._task = None
        self._active_slot = ""
        self._move_status = ""
        self._ores_detected = 0
        if was_running or emergency:
            prefix = "EMERGENCY STOP" if emergency else "STOPPED"
            self._log(f"{prefix} — all keys released.")
            self._emit_status(False, "Stopped", 0.0)

    def test_single_rule(
        self,
        rule: FarmRule,
        settings: AppSettings,
    ) -> tuple[np.ndarray | None, MatchResult, str]:
        """Take a one-shot screenshot and evaluate the visual trigger without sending inputs."""
        scan_rect, target_desc = resolve_scan_rect(settings.scan_target)
        if scan_rect is None:
            return None, MatchResult(found=False, confidence=0.0, message=target_desc), target_desc

        frame = capture_region_bgr(scan_rect)
        if frame is None:
            return None, MatchResult(found=False, confidence=0.0, message="Screen capture failed"), target_desc

        result = self.matcher.match_rule(frame, (scan_rect.x, scan_rect.y), rule)
        return frame, result, target_desc

    def execute_switch_step(
        self,
        slot: str,
        switch_hit: SwitchHitConfig,
        center_point: tuple[int, int] | None = None,
        hotbar_coords: tuple[int, int, int] | None = None,
        detected_centers: list[tuple[int, int]] | None = None,
    ) -> None:
        """Equip one hotbar slot (keyboard scan code or hotbar click) and perform its hit action."""
        if self._input_paused.is_set() or self._stop_event.is_set():
            return
        if switch_hit.switch_method == SwitchMethod.CLICK_HOTBAR:
            s1x, s0x, hby = hotbar_coords or (switch_hit.slot1_x, switch_hit.slot0_x, switch_hit.hotbar_y)
            pt = get_slot_screen_point(slot, s1x, s0x, hby, detected_centers=detected_centers)
            if pt is not None:
                self.controller.click(pt[0], pt[1], button="left", clicks=1, stop_event=self._stop_event)
            else:
                self.controller.press_key(slot, tap_duration=0.035, stop_event=self._stop_event)
        else:
            self.controller.press_key(slot, tap_duration=0.035, stop_event=self._stop_event)

        if self._stop_event.is_set() or self._input_paused.is_set():
            return

        if not interruptible_sleep(switch_hit.equip_delay_ms / 1000.0, self._stop_event):
            return
        if self._input_paused.is_set():
            return

        hold_sec = switch_hit.click_hold_ms / 1000.0
        if switch_hit.hit_mode == HitMode.CLICK_AT_CURSOR:
            self.controller.click_in_place(
                button="left",
                clicks=switch_hit.clicks_per_slot,
                hold_sec=hold_sec,
                stop_event=self._stop_event,
            )
        elif switch_hit.hit_mode == HitMode.CLICK_WINDOW_CENTER:
            if center_point is not None:
                self.controller.click(
                    center_point[0],
                    center_point[1],
                    button="left",
                    clicks=switch_hit.clicks_per_slot,
                    stop_event=self._stop_event,
                )
            else:
                self.controller.click_in_place(
                    button="left",
                    clicks=switch_hit.clicks_per_slot,
                    hold_sec=hold_sec,
                    stop_event=self._stop_event,
                )

    def execute_rule_action(self, rule: FarmRule, result: MatchResult) -> None:
        """Perform the configured keyboard/mouse action for a matched visual rule."""
        target_pt: tuple[int, int] | None = None
        if result.center:
            target_pt = (
                result.center[0] + int(rule.click_offset_x),
                result.center[1] + int(rule.click_offset_y),
            )

        action = rule.action_type
        if action == ActionType.LEFT_CLICK and target_pt:
            self.controller.click(target_pt[0], target_pt[1], button="left", clicks=1, stop_event=self._stop_event)
        elif action == ActionType.DOUBLE_CLICK and target_pt:
            self.controller.click(target_pt[0], target_pt[1], button="left", clicks=2, stop_event=self._stop_event)
        elif action == ActionType.RIGHT_CLICK and target_pt:
            self.controller.click(target_pt[0], target_pt[1], button="right", clicks=1, stop_event=self._stop_event)
        elif action == ActionType.PRESS_KEY:
            self.controller.press_key(rule.action_key, stop_event=self._stop_event)
        elif action == ActionType.HOLD_KEY:
            self.controller.hold_key(rule.action_key, rule.hold_duration, stop_event=self._stop_event)
        elif action == ActionType.CLICK_AND_KEY:
            if target_pt:
                self.controller.click(target_pt[0], target_pt[1], button="left", clicks=1, stop_event=self._stop_event)
            if not self._stop_event.is_set():
                interruptible_sleep(0.08, self._stop_event)
                self.controller.press_key(rule.action_key, stop_event=self._stop_event)
        elif action == ActionType.KEY_SEQUENCE:
            warnings = self.controller.execute_sequence(
                rule.key_sequence,
                match_point=target_pt,
                stop_event=self._stop_event,
            )
            for warn in warnings:
                self._log(f"[{rule.name}] Sequence warning: {warn}")

    # ------------------------------------------------------------------
    # Auto Move Companion Loop (Auto Monster + Random Patrol)
    # ------------------------------------------------------------------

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

    def _rotate_cam(self, direction: str, duration_ms: int) -> bool:
        ok = self.controller.rotate_camera(direction, duration_ms=duration_ms, stop_event=self._stop_event)
        if ok:
            self._nogo_mem.on_camera_rotate(direction, duration_ms)
            self._hunt.notify_camera_rotate(direction, duration_ms)
        return ok

    def _maybe_save_hunt_debug(self, frame: Image.Image | None) -> None:
        if os.environ.get("RMM_HUNT_DEBUG") != "1" or frame is None:
            return
        now = time.monotonic()
        if (now - self._last_hunt_debug_save) < 0.5:
            return
        self._last_hunt_debug_save = now
        try:
            debug_dir = Path("data") / "debug"
            debug_dir.mkdir(parents=True, exist_ok=True)
            safe_state = re.sub(r"[^a-zA-Z0-9_-]+", "_", self._hunt.state.strip().lower()) or "state"
            ts = f"{time.time():.2f}".replace(".", "_")
            out_path = debug_dir / f"hunt_{ts}_{safe_state}.png"
            overlay = self._hunt.render_debug(frame)
            overlay.save(out_path)
            existing = sorted(debug_dir.glob("hunt_*.png"), key=lambda p: p.stat().st_mtime)
            for old in existing[:-100]:
                try:
                    old.unlink()
                except OSError:
                    pass
        except Exception:
            pass

    def _maybe_save_nogo_debug(
        self,
        frame: Image.Image | None,
        omap: ObstacleMap | None,
        chosen_dir: tuple[float, float],
        kind: str,
    ) -> None:
        if os.environ.get("RMM_NOGO_DEBUG") != "1" or frame is None or omap is None:
            return
        now = time.monotonic()
        if (now - self._last_nogo_debug_save) < 3.0:
            return
        self._last_nogo_debug_save = now
        try:
            debug_dir = Path("data") / "debug"
            debug_dir.mkdir(parents=True, exist_ok=True)
            safe_kind = re.sub(r"[^a-zA-Z0-9_-]+", "_", kind.strip().lower()) or "landmark"
            ts = time.strftime("%Y%m%d_%H%M%S")
            out_path = debug_dir / f"nogo_{ts}_{safe_kind}.png"
            overlay = omap.render_debug(frame, chosen_dir=chosen_dir)
            overlay.save(out_path)
            # Keep only the latest 50 debug dumps
            existing = sorted(debug_dir.glob("nogo_*.png"), key=lambda p: p.stat().st_mtime)
            for old in existing[:-50]:
                try:
                    old.unlink()
                except OSError:
                    pass
        except Exception:
            pass

    def _safe_move(
        self,
        keys: tuple[str, ...],
        ux: float,
        uy: float,
        dur_ms: int,
        omap: ObstacleMap | None,
        tag: str = "AUTO MONSTER",
        *,
        avoid_landmarks: bool = True,
        safe_distance: float = 40.0,
        frame: Image.Image | None = None,
    ) -> tuple[bool, tuple[str, ...], float, float, int]:
        """Central movement approach guard for Auto Monster & Random Move."""
        extra_blocked = (
            self._nogo_mem.blocked_dirs(safe_distance=safe_distance)
            if avoid_landmarks
            else frozenset()
        )
        safe_keys, sux, suy, reason = choose_safe_direction(omap, ux, uy, extra_blocked=extra_blocked)
        if reason is not None:
            now = time.monotonic()
            if (now - self._last_nogo_log) >= 2.0:
                self._last_nogo_log = now
                self._log(f"[{tag}] No-go {reason}: {'+'.join(keys)} → {'+'.join(safe_keys)}")
            self._maybe_save_nogo_debug(frame, omap, (sux, suy), reason)

        # Shorten duration when sliding tangentially close to an active landmark
        eff_dur = dur_ms
        if avoid_landmarks and omap is not None and omap.landmarks:
            for lm in omap.landmarks:
                if lm.dist_edge < LANDMARK_RETREAT_DIST and abs(sux * lm.ux + suy * lm.uy) < 0.30:
                    eff_dur = max(120, int(round(dur_ms * 0.60)))
                    break

        ok = self.controller.hold_movement_keys(safe_keys, eff_dur, stop_event=self._stop_event)
        if ok and avoid_landmarks:
            self._nogo_mem.on_move(sux, suy, eff_dur)
        return ok, safe_keys, sux, suy, eff_dur

    def _execute_wall_escape(
        self,
        sct: mss.mss,
        settings: AppSettings,
        wall_helper: WallStuckHelper,
        reason: str,
        pre_img: Image.Image,
        omap: ObstacleMap | None,
        use_smart_cam: bool,
        scan_y_min: float | None,
        avoid_landmarks: bool = True,
        landmark_safe_distance: float = 40.0,
    ) -> tuple[bool, bool, float, float, tuple[float, float]]:
        """Test camera movement first; if truly stuck execute S -> S+A -> S+D -> W avoiding portals/landmarks."""
        _, occ_open_dir = MonsterDetector.analyze_view_occlusion(pre_img)
        check_dir = wall_helper.next_camera_check_direction(occ_open_dir)
        self._move_status = f"Wall-check ({check_dir})"
        self._log(f"[AUTO MOVE] Wall-stuck check ({reason}) — testing camera ({check_dir}) first...")

        pre_cam_bytes = MonsterDetector._downsample_bytes(pre_img)
        ok_rot = self._rotate_cam(check_dir, duration_ms=420)
        if self._stop_event.is_set():
            return False, False, 0.0, 0.0, (0.0, 1.0)
        if not interruptible_sleep(0.18, self._stop_event):
            return False, False, 0.0, 0.0, (0.0, 1.0)

        after_cam_img = self._capture_pil_frame(sct, settings)
        if self._stop_event.is_set():
            return False, False, 0.0, 0.0, (0.0, 1.0)

        cam_delta = 0.0
        still_occluded = False
        if after_cam_img is not None:
            after_cam_bytes = MonsterDetector._downsample_bytes(after_cam_img)
            cam_delta = MonsterDetector.view_change_ratio_bytes(
                pre_cam_bytes, after_cam_bytes, y_min_ratio=scan_y_min
            )
            still_occluded, _ = MonsterDetector.analyze_view_occlusion(after_cam_img)

            if (
                ok_rot
                and cam_delta >= WallStuckHelper.CAMERA_CHECK_MOVED_THRESHOLD
                and not still_occluded
                and wall_helper.failed_walk_streak < 2
            ):
                self._log(
                    f"[AUTO MOVE] Camera moved ({cam_delta * 100:.0f}%) — not stuck, scanning new view."
                )
                wall_helper.mark_camera_free(post_img=after_cam_img)
                if not interruptible_sleep(0.18, self._stop_event):
                    return False, False, 0.0, 0.0, (0.0, 1.0)
                return True, False, 0.0, 0.0, (0.0, 1.0)

            pre_img = after_cam_img
            omap = ObstacleMap.build(
                after_cam_img,
                avoid_landmarks=avoid_landmarks,
                landmark_safe_distance=landmark_safe_distance,
            )
            if avoid_landmarks:
                self._nogo_mem.update(omap.landmarks)

        if not ok_rot or cam_delta < WallStuckHelper.CAMERA_CHECK_MOVED_THRESHOLD:
            confirm_detail = f"camera unchanged ({cam_delta * 100:.0f}%)"
        elif still_occluded:
            confirm_detail = "view still occluded after camera move"
        else:
            confirm_detail = f"movement blocked {wall_helper.failed_walk_streak}x"

        plan = wall_helper.build_escape_plan()
        cur_omap: ObstacleMap | None = omap
        dx_total = 0.0
        dy_total = 0.0
        last_unit = (0.0, 1.0)
        ref_bytes = MonsterDetector._downsample_bytes(pre_img)
        post_img: Image.Image | None = None
        any_moved = False
        monster_spotted = False
        logged_clear = False
        tried_labels: list[str] = []

        for keys, ux, uy, dur_ms in plan:
            step_label = "+".join(keys)
            extra_blk = (
                self._nogo_mem.blocked_dirs(safe_distance=landmark_safe_distance)
                if avoid_landmarks
                else frozenset()
            )
            _, _, _, guard_reason = choose_safe_direction(cur_omap, ux, uy, extra_blocked=extra_blk)
            if guard_reason is not None:
                self._log(
                    f"[AUTO MOVE] Wall recovery: skipping {step_label} ({guard_reason} in that direction)."
                )
                continue

            self._move_status = f"Wall escape {step_label}"
            if not tried_labels:
                self._log(f"[AUTO MOVE] Wall-stuck confirmed ({confirm_detail}) — holding {step_label} ({dur_ms}ms).")
            else:
                self._log(f"[AUTO MOVE] Still stuck after {tried_labels[-1]} — trying {step_label} ({dur_ms}ms).")
            tried_labels.append(step_label)

            ok_m, _, m_ux, m_uy, m_dur = self._safe_move(
                keys,
                ux,
                uy,
                dur_ms,
                cur_omap,
                tag="AUTO MOVE",
                avoid_landmarks=avoid_landmarks,
                safe_distance=landmark_safe_distance,
                frame=post_img or pre_img,
            )
            if self._stop_event.is_set():
                return False, True, dx_total, dy_total, last_unit
            if ok_m:
                dx_total += m_ux * m_dur
                dy_total += m_uy * m_dur
                last_unit = (m_ux, m_uy)
            else:
                break

            if not interruptible_sleep(0.20, self._stop_event):
                return False, True, dx_total, dy_total, last_unit

            img_p1 = self._capture_pil_frame(sct, settings)
            if self._stop_event.is_set():
                return False, True, dx_total, dy_total, last_unit
            if img_p1 is None:
                any_moved = True
                break

            post_img = img_p1
            cur_bytes = MonsterDetector._downsample_bytes(img_p1)
            moved_r = MonsterDetector.view_change_ratio_bytes(ref_bytes, cur_bytes, y_min_ratio=scan_y_min)
            if moved_r >= WallStuckHelper.ESCAPE_MOVED_THRESHOLD:
                any_moved = True
            ref_bytes = cur_bytes

            if not interruptible_sleep(0.25, self._stop_event):
                return False, True, dx_total, dy_total, last_unit

            img_p2 = self._capture_pil_frame(sct, settings)
            if self._stop_event.is_set():
                return False, True, dx_total, dy_total, last_unit
            if img_p2 is not None:
                post_img = img_p2
                cur_bytes2 = MonsterDetector._downsample_bytes(img_p2)
                moved_r = max(
                    moved_r,
                    MonsterDetector.view_change_ratio_bytes(ref_bytes, cur_bytes2, y_min_ratio=scan_y_min),
                )
                ref_bytes = cur_bytes2
                tgt_chk, cam_m_chk, _, _, omap_chk = MonsterDetector.scan_frame(
                    img_p1,
                    img_p2,
                    y_min_ratio=scan_y_min,
                    avoid_landmarks=avoid_landmarks,
                    landmark_safe_distance=landmark_safe_distance,
                )
                if cam_m_chk:
                    if not interruptible_sleep(0.18, self._stop_event):
                        return False, True, dx_total, dy_total, last_unit
                    img_p3 = self._capture_pil_frame(sct, settings)
                    if self._stop_event.is_set():
                        return False, True, dx_total, dy_total, last_unit
                    if img_p3 is not None:
                        post_img = img_p3
                        tgt_chk, _, _, _, omap_chk = MonsterDetector.scan_frame(
                            img_p2,
                            img_p3,
                            y_min_ratio=scan_y_min,
                            avoid_landmarks=avoid_landmarks,
                            landmark_safe_distance=landmark_safe_distance,
                        )
                cur_omap = (
                    omap_chk
                    if omap_chk is not None
                    else ObstacleMap.build(
                        post_img,
                        avoid_landmarks=avoid_landmarks,
                        landmark_safe_distance=landmark_safe_distance,
                    )
                )
                if avoid_landmarks:
                    self._nogo_mem.update(cur_omap.landmarks)
                occ_post, _ = MonsterDetector.analyze_view_occlusion(post_img)
                if tgt_chk is not None and not occ_post:
                    monster_spotted = True
                    any_moved = True
                    logged_clear = True
                    self._log(
                        f"[AUTO MOVE] Cleared wall via {step_label} ({moved_r * 100:.0f}% change, monster spotted)."
                    )
                    break
            else:
                cur_omap = ObstacleMap.build(
                    post_img,
                    avoid_landmarks=avoid_landmarks,
                    landmark_safe_distance=landmark_safe_distance,
                )
                if avoid_landmarks:
                    self._nogo_mem.update(cur_omap.landmarks)

        broke_free = monster_spotted or any_moved
        if use_smart_cam and not self._stop_event.is_set():
            self.controller.zoom_camera("out", duration_ms=260, stop_event=self._stop_event)
            if self._stop_event.is_set():
                return False, True, dx_total, dy_total, last_unit
            need_rot = not broke_free
            open_dir = "right"
            if post_img is not None:
                occ, open_dir = MonsterDetector.analyze_view_occlusion(post_img)
                need_rot = need_rot or occ
            if need_rot:
                self._rotate_cam(open_dir, duration_ms=440)
                if self._stop_event.is_set():
                    return False, True, dx_total, dy_total, last_unit
                img_after = self._capture_pil_frame(sct, settings)
                if img_after is not None:
                    post_img = img_after

        wall_helper.finish_escape(post_img=post_img)
        if not logged_clear:
            seq_label = " → ".join(tried_labels) if tried_labels else "S → S+A → S+D → W"
            self._log(
                f"[AUTO MOVE] Finished {seq_label} recovery ({'moved' if any_moved else 'resuming scan'})."
            )
        interruptible_sleep(0.22, self._stop_event)
        return True, True, dx_total, dy_total, last_unit

    def _run_movement_loop(self) -> None:
        """Concurrent Auto Monster / Random Move worker using hardware WASD + PC Smart Camera."""
        est_x = 0.0
        est_y = 0.0
        last_dir_idx: int | None = None
        last_unit = (0.0, -1.0)
        miss_scans = 0
        stuck_count = 0
        pre_move_frame: Image.Image | None = None
        pre_walk_frame: Image.Image | None = None
        prev_hunt_frame: Image.Image | None = None
        last_hunt_moved_or_rot = False
        last_move_was_chase = False
        move_count = 0
        sweep_dir = "right"

        with self._lock:
            init_sh = self._switch_hit
        wall_helper = WallStuckHelper(
            timeout_sec=init_sh.wall_stuck_timeout_sec,
            hold_ms=init_sh.wall_escape_hold_ms,
        )

        try:
            with mss.mss() as sct:
                while not self._stop_event.is_set():
                    with self._lock:
                        cfg = self._switch_hit
                        settings = self._settings

                    mode = cfg.move_mode
                    if mode == MoveMode.OFF:
                        self._move_status = ""
                        interruptible_sleep(0.25, self._stop_event)
                        continue

                    if self._input_paused.is_set():
                        self.controller.release_movement_keys()
                        interruptible_sleep(0.05, self._stop_event)
                        continue

                    if settings.only_when_roblox_focused and not is_roblox_focused():
                        self.controller.release_movement_keys()
                        self._move_status = "Paused (unfocused)"
                        interruptible_sleep(0.2, self._stop_event)
                        continue

                    base_step = max(120, min(2000, int(cfg.move_step_ms)))
                    pause_sec = max(0.0, min(60.0, cfg.move_pause_ms / 1000.0))
                    use_smart_cam = (mode == MoveMode.AUTO_MONSTER) and bool(cfg.smart_camera)
                    avoid_lm = bool(cfg.avoid_landmarks)
                    lm_dist = float(max(15, min(70, int(cfg.landmark_safe_distance))))
                    if not avoid_lm:
                        self._nogo_mem.clear()
                    scan_y_min = MonsterDetector.Y_MIN_BIRDSEYE if use_smart_cam else None
                    wall_helper.timeout_sec = max(1.0, float(cfg.wall_stuck_timeout_sec))
                    wall_helper.hold_ms = max(600, min(5000, int(cfg.wall_escape_hold_ms)))

                    # ==================== RANDOM MOVE MODE ====================
                    if mode == MoveMode.RANDOM:
                        blocked_dirs: set[int] = set()
                        escape_step = None
                        omap_r: ObstacleMap | None = None
                        img_r = self._capture_pil_frame(sct, settings)
                        if self._stop_event.is_set():
                            break
                        if img_r is not None:
                            omap_r = ObstacleMap.build(
                                img_r,
                                avoid_landmarks=avoid_lm,
                                landmark_safe_distance=lm_dist,
                            )
                            if avoid_lm:
                                self._nogo_mem.update(omap_r.landmarks)
                            blocked_dirs = omap_r.blocked_indices(0.30)
                            if avoid_lm:
                                blocked_dirs |= self._nogo_mem.blocked_dirs(safe_distance=lm_dist)
                            if omap_r.too_close:
                                e_idx, e_keys, eux, euy = omap_r.best_safe_direction()
                                e_dur = (
                                    max(550, int(base_step * 1.5))
                                    if (omap_r.portal_too_close or omap_r.landmark_too_close)
                                    else max(400, int(base_step * 1.2))
                                )
                                escape_step = (e_idx, e_keys, eux, euy, e_dur, omap_r.danger_labels())

                        if escape_step is not None:
                            dir_idx, keys, ux, uy, dur_ms, d_lbl = escape_step
                            self._move_status = f"Avoiding {d_lbl} ({'+'.join(keys)})"
                            self._log(f"[RANDOM] Near {d_lbl} — steering clear {'+'.join(keys)} ({dur_ms}ms).")
                        else:
                            dir_idx, keys, ux, uy, dur_ms = pick_patrol_step(
                                est_x, est_y, base_step, last_dir_idx, blocked_dirs=blocked_dirs
                            )
                            if omap_r is not None and omap_r.moves_toward_portal(ux, uy):
                                dir_idx, keys, ux, uy = omap_r.best_safe_direction()
                            self._move_status = f"Patrol {'+'.join(keys)}"

                        ok_m, keys, ux, uy, dur_ms = self._safe_move(
                            keys,
                            ux,
                            uy,
                            dur_ms,
                            omap_r,
                            tag="RANDOM",
                            avoid_landmarks=avoid_lm,
                            safe_distance=lm_dist,
                            frame=img_r,
                        )
                        last_dir_idx = ObstacleMap.direction_index(ux, uy)
                        if self._stop_event.is_set():
                            break
                        if ok_m:
                            est_x += ux * dur_ms
                            est_y += uy * dur_ms
                            move_count += 1
                            if escape_step is None and (move_count == 1 or move_count % 20 == 0):
                                self._log(f"[RANDOM] Patrol step #{move_count}: {'+'.join(keys)} ({dur_ms}ms)")

                        wait_s = pause_sec if pause_sec > 0 else 0.05
                        if not interruptible_sleep(wait_s, self._stop_event):
                            break
                        continue

                    # ==================== AUTO MONSTER MODE ====================
                    if cfg.hunt_mode != "legacy":
                        # Smart Hunt ("Approach -> Engage -> Kill -> Next") state machine
                        self._hunt.update_params(
                            engage_radius=cfg.engage_radius,
                            engage_max_sec=cfg.engage_max_sec,
                            loot_pause_ms=cfg.loot_pause_ms,
                            base_step_ms=base_step,
                            smart_camera=use_smart_cam,
                            aim_cursor_at_target=cfg.aim_cursor_at_target,
                            click_at_cursor=(cfg.hit_mode == HitMode.CLICK_AT_CURSOR),
                        )

                        t0 = time.monotonic()
                        img, scan_rect = self._capture_pil_with_rect(sct, settings)
                        if self._stop_event.is_set():
                            break
                        if img is None:
                            interruptible_sleep(0.4, self._stop_event)
                            continue

                        in_combat_hold = self._hunt.state in ("ENGAGE", "CONFIRM_KILL", "LOOT_PAUSE")

                        # 1. Wall-stuck safety (only active outside stationary ENGAGE/CONFIRM/LOOT)
                        if in_combat_hold:
                            wall_helper.mark_camera_free(post_img=img, now=t0)
                            pre_walk_frame = None
                        else:
                            if pre_walk_frame is not None:
                                walk_ratio = MonsterDetector.view_change_ratio(
                                    pre_walk_frame, img, y_min_ratio=scan_y_min
                                )
                                wall_helper.record_walk_result(moved=(walk_ratio >= 0.045), now=t0)
                                pre_walk_frame = None
                            c1 = wall_helper.observe_frame(img, now=t0, y_min_ratio=scan_y_min)
                            occ_now, _ = MonsterDetector.analyze_view_occlusion(img)
                            wall_helper.observe_occlusion(occ_now, now=t0)
                            wall_reason = wall_helper.check_trigger(now=t0, current_view_change=c1)
                            if wall_reason is None and self._hunt.need_wall_stuck_check:
                                wall_reason = "approach stalled 4 pulses"
                                self._hunt.need_wall_stuck_check = False
                            if wall_reason is not None:
                                esc_omap = ObstacleMap.build(
                                    img,
                                    avoid_landmarks=avoid_lm,
                                    landmark_safe_distance=lm_dist,
                                )
                                if avoid_lm:
                                    self._nogo_mem.update(esc_omap.landmarks)
                                ok_esc, did_escape, edx, edy, e_unit = self._execute_wall_escape(
                                    sct=sct,
                                    settings=settings,
                                    wall_helper=wall_helper,
                                    reason=wall_reason,
                                    pre_img=img,
                                    omap=esc_omap,
                                    use_smart_cam=use_smart_cam,
                                    scan_y_min=scan_y_min,
                                    avoid_landmarks=avoid_lm,
                                    landmark_safe_distance=lm_dist,
                                )
                                if not ok_esc or self._stop_event.is_set():
                                    break
                                if did_escape:
                                    est_x += edx
                                    est_y += edy
                                    last_unit = e_unit
                                self._hunt.tracker.unlock()
                                self._hunt.state = "SEARCH"
                                self._hunt.miss_scans = 0
                                prev_hunt_frame = None
                                pre_walk_frame = None
                                last_hunt_moved_or_rot = True
                                continue

                        # 2. Build obstacle map + proactive no-go retreat
                        omap = ObstacleMap.build(
                            img,
                            avoid_landmarks=avoid_lm,
                            landmark_safe_distance=lm_dist,
                        )
                        if avoid_lm:
                            self._nogo_mem.update(omap.landmarks)

                        # While ENGAGE/CONFIRM_KILL, only retreat for real no-go (portal/landmark),
                        # never generic obstacle scores (monster pixels can raise sector scores).
                        real_nogo_close = omap.portal_too_close or omap.landmark_too_close
                        need_retreat = real_nogo_close if in_combat_hold else omap.too_close
                        if need_retreat:
                            locked_clear = False
                            if (
                                not real_nogo_close
                                and self._hunt.tracker.locked is not None
                            ):
                                lt = self._hunt.tracker.locked
                                t_sec = ObstacleMap.direction_index(lt.dx_norm, lt.dy_norm)
                                locked_clear = (
                                    omap.scores[t_sec] < ObstacleMap.BLOCK_THRESHOLD
                                    and not omap.moves_toward_nogo(lt.dx_norm, lt.dy_norm)
                                )
                            if not locked_clear:
                                _, s_keys, sux, suy = omap.best_safe_direction()
                                s_dur = (
                                    max(550, int(base_step * 1.5))
                                    if real_nogo_close
                                    else max(420, int(base_step * 1.25))
                                )
                                lbl = omap.danger_labels()
                                self._move_status = f"Avoiding {lbl}"
                                self._log(f"[AUTO MONSTER] Avoiding {lbl} — moving {'+'.join(s_keys)} ({s_dur}ms).")
                                ok_s, s_keys, sux, suy, s_dur = self._safe_move(
                                    s_keys,
                                    sux,
                                    suy,
                                    s_dur,
                                    omap,
                                    tag="hunt",
                                    avoid_landmarks=avoid_lm,
                                    safe_distance=lm_dist,
                                    frame=img,
                                )
                                if self._stop_event.is_set():
                                    break
                                if ok_s:
                                    est_x += sux * s_dur
                                    est_y += suy * s_dur
                                    self._hunt.notify_move(sux, suy, s_dur, redirected=False)
                                did_rot = False
                                if use_smart_cam and omap.landmark_too_close and omap.landmark is not None:
                                    rot_dir = "left" if omap.landmark.ux >= 0 else "right"
                                    self._rotate_cam(rot_dir, duration_ms=460)
                                    did_rot = True
                                elif use_smart_cam and omap.portal_too_close and omap.portal is not None:
                                    rot_dir = "left" if omap.portal.ux >= 0 else "right"
                                    self._rotate_cam(rot_dir, duration_ms=460)
                                    did_rot = True
                                elif use_smart_cam and omap.scores[0] >= ObstacleMap.TOO_CLOSE_THRESHOLD:
                                    rot_dir = (
                                        "left"
                                        if omap.scores[1] + omap.scores[2] >= omap.scores[6] + omap.scores[7]
                                        else "right"
                                    )
                                    self._rotate_cam(rot_dir, duration_ms=400)
                                    did_rot = True
                                if real_nogo_close:
                                    self._hunt.tracker.unlock()
                                    self._hunt.state = "SEARCH"
                                prev_hunt_frame = img
                                pre_walk_frame = img if (ok_s and not did_rot) else None
                                last_hunt_moved_or_rot = True
                                if not interruptible_sleep(0.18, self._stop_event):
                                    break
                                continue

                        # 3. Perception + HuntStateMachine step
                        cam_moved = False
                        if prev_hunt_frame is not None:
                            cam_moved = (
                                MonsterDetector.view_change_ratio(
                                    prev_hunt_frame, img, y_min_ratio=scan_y_min
                                )
                                > MonsterDetector.MAX_GLOBAL_CHANGE
                            )

                        use_motion = (not in_combat_hold) and (prev_hunt_frame is not None) and (not last_hunt_moved_or_rot)
                        cands = MonsterAppearanceDetector.detect(
                            img,
                            prev_img=prev_hunt_frame if use_motion else None,
                            omap=omap,
                            y_min_ratio=scan_y_min,
                            include_motion=use_motion,
                        )

                        prev_state = self._hunt.state
                        now_step = time.monotonic()
                        extra_blk = (
                            self._nogo_mem.blocked_dirs(safe_distance=lm_dist)
                            if avoid_lm
                            else frozenset()
                        )
                        actions = self._hunt.step(
                            img,
                            prev_hunt_frame,
                            cands,
                            omap,
                            cam_moved,
                            now_step,
                            extra_blocked=extra_blk,
                        )
                        self._move_status = self._hunt.last_status_text

                        if self._hunt.state != prev_state:
                            self._maybe_save_hunt_debug(img)

                        if self._hunt.last_kill_event is not None:
                            kev = self._hunt.last_kill_event
                            cues_txt = "+".join(kev.cues) if kev.cues else "confirmed"
                            self._log(
                                f"[AUTO MONSTER] Kill #{self._hunt.kills} in {kev.ttk:.1f}s ({cues_txt})"
                            )
                        if self._hunt.last_blacklist_reason:
                            self._log(
                                f"[AUTO MONSTER] Blacklisted target ({self._hunt.last_blacklist_reason})"
                            )

                        # 4. Execute emitted actions
                        did_move_or_rot = False
                        for act in actions:
                            if self._stop_event.is_set():
                                break
                            if act.kind == "move" and act.keys and act.ms > 0:
                                ok_m, skeys, sux, suy, sdur = self._safe_move(
                                    act.keys,
                                    act.ux,
                                    act.uy,
                                    act.ms,
                                    omap,
                                    tag="hunt",
                                    avoid_landmarks=avoid_lm,
                                    safe_distance=lm_dist,
                                    frame=img,
                                )
                                if self._stop_event.is_set():
                                    break
                                if ok_m:
                                    redirected = skeys != act.keys
                                    self._hunt.notify_move(sux, suy, sdur, redirected=redirected)
                                    est_x += sux * sdur
                                    est_y += suy * sdur
                                    last_unit = (sux, suy)
                                    move_count += 1
                                    pre_walk_frame = img
                                    did_move_or_rot = True
                                    if act.reason in ("approach", "detour") and (now_step - self._last_approach_log) >= 2.0:
                                        self._last_approach_log = now_step
                                        self._log(
                                            f"[AUTO MONSTER] {self._hunt.last_status_text} -> {'+'.join(skeys)} ({sdur}ms)"
                                        )
                            elif act.kind == "hold":
                                self.controller.release_movement_keys()
                            elif act.kind == "rotate" and act.dir:
                                if self._rotate_cam(act.dir, duration_ms=max(120, act.ms)):
                                    did_move_or_rot = True
                                    pre_walk_frame = None
                            elif act.kind == "zoom":
                                self.controller.zoom_camera(
                                    act.dir or "out",
                                    duration_ms=max(120, act.ms),
                                    stop_event=self._stop_event,
                                )
                                did_move_or_rot = True
                                pre_walk_frame = None
                            elif act.kind == "aim":
                                if (not settings.only_when_roblox_focused or is_roblox_focused()) and scan_rect is not None:
                                    self.controller.move_cursor(scan_rect.x + act.x, scan_rect.y + act.y)

                        prev_hunt_frame = img
                        last_hunt_moved_or_rot = did_move_or_rot

                        # Cadence: ~150ms fast polling during ENGAGE/CONFIRM/LOOT; snappy closed-loop during APPROACH
                        elapsed_tick = time.monotonic() - t0
                        if self._hunt.state in ("ENGAGE", "CONFIRM_KILL", "LOOT_PAUSE"):
                            sleep_s = max(0.03, 0.15 - elapsed_tick)
                        elif self._hunt.state == "APPROACH":
                            sleep_s = 0.06 if did_move_or_rot else max(0.05, 0.14 - elapsed_tick)
                        else:
                            sleep_s = max(0.12, min(0.35, pause_sec * 0.5)) if did_move_or_rot else max(0.10, 0.18 - elapsed_tick)
                        if not interruptible_sleep(sleep_s, self._stop_event):
                            break
                        continue

                    # ==================== LEGACY AUTO MONSTER MODE ====================
                    t0 = time.monotonic()
                    img1 = self._capture_pil_frame(sct, settings)
                    if self._stop_event.is_set():
                        break
                    if img1 is None:
                        interruptible_sleep(0.5, self._stop_event)
                        continue

                    if pre_walk_frame is not None:
                        walk_ratio = MonsterDetector.view_change_ratio(
                            pre_walk_frame, img1, y_min_ratio=scan_y_min
                        )
                        wall_helper.record_walk_result(moved=(walk_ratio >= 0.045), now=t0)
                        pre_walk_frame = None

                    if pre_move_frame is not None and last_move_was_chase:
                        moved_ratio = MonsterDetector.frame_change_ratio(pre_move_frame, img1)
                        if moved_ratio < 0.045:
                            stuck_count += 1
                        else:
                            stuck_count = 0
                            wall_helper.mark_chase_succeeded(now=t0)
                        pre_move_frame = None

                    c1 = wall_helper.observe_frame(img1, now=t0, y_min_ratio=scan_y_min)

                    if stuck_count >= 1:
                        stuck_count = 0
                        omap_s = ObstacleMap.build(
                            img1,
                            avoid_landmarks=avoid_lm,
                            landmark_safe_distance=lm_dist,
                        )
                        if avoid_lm:
                            self._nogo_mem.update(omap_s.landmarks)
                        wall_reason = wall_helper.check_trigger(now=t0, current_view_change=c1)
                        if wall_reason is not None:
                            ok_esc, did_escape, edx, edy, e_unit = self._execute_wall_escape(
                                sct=sct,
                                settings=settings,
                                wall_helper=wall_helper,
                                reason=wall_reason,
                                pre_img=img1,
                                omap=omap_s,
                                use_smart_cam=use_smart_cam,
                                scan_y_min=scan_y_min,
                                avoid_landmarks=avoid_lm,
                                landmark_safe_distance=lm_dist,
                            )
                            if not ok_esc or self._stop_event.is_set():
                                break
                            if did_escape:
                                est_x += edx
                                est_y += edy
                                last_unit = e_unit
                            miss_scans = 0
                            pre_move_frame = None
                            pre_walk_frame = None
                            last_move_was_chase = False
                            continue

                        if omap_s.max_score >= 0.20 or omap_s.portals or omap_s.landmarks:
                            _, e_keys, eux, euy = omap_s.best_safe_direction()
                        else:
                            px, py = last_unit
                            side = random.choice((-1.0, 1.0))
                            e_keys, eux, euy = vector_to_wasd((-py * side) - 0.5 * px, (px * side) - 0.5 * py)
                        if omap_s.moves_toward_portal(eux, euy):
                            _, e_keys, eux, euy = omap_s.best_safe_direction()
                        e_dur = max(350, min(700, int(base_step * 1.25)))
                        self._move_status = f"Dodge {'+'.join(e_keys)}"
                        self._log(
                            f"[AUTO MONSTER] Blocked ({omap_s.danger_labels()}) — steering {'+'.join(e_keys)} ({e_dur}ms)."
                        )
                        ok_e, e_keys, eux, euy, e_dur = self._safe_move(
                            e_keys,
                            eux,
                            euy,
                            e_dur,
                            omap_s,
                            tag="AUTO MONSTER",
                            avoid_landmarks=avoid_lm,
                            safe_distance=lm_dist,
                            frame=img1,
                        )
                        if self._stop_event.is_set():
                            break
                        if ok_e:
                            est_x += eux * e_dur
                            est_y += euy * e_dur
                        if use_smart_cam:
                            _, open_dir = MonsterDetector.analyze_view_occlusion(img1)
                            self._rotate_cam(open_dir, duration_ms=360)
                            if self._stop_event.is_set():
                                break
                        elif ok_e:
                            pre_walk_frame = img1
                        if not interruptible_sleep(0.2, self._stop_event):
                            break
                        continue

                    cap1_elapsed = time.monotonic() - t0
                    if cap1_elapsed < 0.25:
                        if not interruptible_sleep(0.25 - cap1_elapsed, self._stop_event):
                            break

                    img2 = self._capture_pil_frame(sct, settings)
                    if self._stop_event.is_set():
                        break
                    if img2 is None:
                        interruptible_sleep(0.4, self._stop_event)
                        continue

                    target, cam_moved, _, close_hazard, omap = MonsterDetector.scan_frame(
                        img1,
                        img2,
                        y_min_ratio=scan_y_min,
                        avoid_landmarks=avoid_lm,
                        landmark_safe_distance=lm_dist,
                    )
                    if avoid_lm and omap is not None:
                        self._nogo_mem.update(omap.landmarks)

                    now_scan = time.monotonic()
                    wall_helper.observe_camera_settled(not cam_moved, now=now_scan)
                    if not cam_moved:
                        wall_helper.observe_pair(img1, img2, now=now_scan, y_min_ratio=scan_y_min)
                        occ_now, _ = MonsterDetector.analyze_view_occlusion(img2)
                        wall_helper.observe_occlusion(occ_now, now=now_scan)

                    wall_reason = wall_helper.check_trigger(
                        now=now_scan,
                        current_view_change=c1 if cam_moved else None,
                    )
                    if wall_reason is not None:
                        esc_omap = (
                            omap
                            if omap is not None
                            else ObstacleMap.build(
                                img2,
                                avoid_landmarks=avoid_lm,
                                landmark_safe_distance=lm_dist,
                            )
                        )
                        if avoid_lm and omap is None:
                            self._nogo_mem.update(esc_omap.landmarks)
                        ok_esc, did_escape, edx, edy, e_unit = self._execute_wall_escape(
                            sct=sct,
                            settings=settings,
                            wall_helper=wall_helper,
                            reason=wall_reason,
                            pre_img=img2,
                            omap=esc_omap,
                            use_smart_cam=use_smart_cam,
                            scan_y_min=scan_y_min,
                            avoid_landmarks=avoid_lm,
                            landmark_safe_distance=lm_dist,
                        )
                        if not ok_esc or self._stop_event.is_set():
                            break
                        if did_escape:
                            est_x += edx
                            est_y += edy
                            last_unit = e_unit
                        miss_scans = 0
                        stuck_count = 0
                        pre_move_frame = None
                        pre_walk_frame = None
                        last_move_was_chase = False
                        continue

                    if cam_moved:
                        if not interruptible_sleep(0.2, self._stop_event):
                            break
                        continue

                    # Proactive boundary / portal / no-go landmark retreat
                    if omap is not None and omap.too_close:
                        target_is_clear = False
                        if target is not None:
                            t_sec = ObstacleMap.direction_index(target[0], target[1])
                            target_is_clear = (
                                omap.scores[t_sec] < ObstacleMap.BLOCK_THRESHOLD
                                and not omap.moves_toward_portal(target[0], target[1])
                            )
                        if not target_is_clear:
                            _, s_keys, sux, suy = omap.best_safe_direction()
                            s_dur = (
                                max(550, int(base_step * 1.5))
                                if (omap.portal_too_close or omap.landmark_too_close)
                                else max(420, int(base_step * 1.25))
                            )
                            lbl = omap.danger_labels()
                            self._move_status = f"Avoiding {lbl}"
                            self._log(f"[AUTO MONSTER] Avoiding {lbl} — moving {'+'.join(s_keys)} ({s_dur}ms).")
                            ok_s, s_keys, sux, suy, s_dur = self._safe_move(
                                s_keys,
                                sux,
                                suy,
                                s_dur,
                                omap,
                                tag="AUTO MONSTER",
                                avoid_landmarks=avoid_lm,
                                safe_distance=lm_dist,
                                frame=img2,
                            )
                            if self._stop_event.is_set():
                                break
                            if ok_s:
                                est_x += sux * s_dur
                                est_y += suy * s_dur
                            did_rot = False
                            if use_smart_cam and omap.landmark_too_close and omap.landmark is not None:
                                rot_dir = "left" if omap.landmark.ux >= 0 else "right"
                                self._rotate_cam(rot_dir, duration_ms=460)
                                did_rot = True
                            elif use_smart_cam and omap.portal_too_close and omap.portal is not None:
                                rot_dir = "left" if omap.portal.ux >= 0 else "right"
                                self._rotate_cam(rot_dir, duration_ms=460)
                                did_rot = True
                            elif use_smart_cam and omap.scores[0] >= ObstacleMap.TOO_CLOSE_THRESHOLD:
                                rot_dir = (
                                    "left"
                                    if omap.scores[1] + omap.scores[2] >= omap.scores[6] + omap.scores[7]
                                    else "right"
                                )
                                self._rotate_cam(rot_dir, duration_ms=400)
                                did_rot = True
                            last_move_was_chase = False
                            pre_move_frame = None
                            pre_walk_frame = img2 if (ok_s and not did_rot) else None
                            miss_scans = 0
                            if not interruptible_sleep(0.22, self._stop_event):
                                break
                            continue

                    if target is not None:
                        dx_n, dy_n, dist_n, _cnt, (tx, ty) = target
                        keys, ux, uy = vector_to_wasd(dx_n, dy_n)
                        if omap is not None and omap.moves_toward_portal(ux, uy):
                            target = None

                    if target is not None:
                        miss_scans = 0
                        dx_n, dy_n, dist_n, _cnt, (tx, ty) = target
                        keys, ux, uy = vector_to_wasd(dx_n, dy_n)

                        dur_ms = int(round(dist_n * base_step * 2.6))
                        dur_ms = max(140, min(int(base_step * 1.45), dur_ms))
                        pre_move_frame = img2
                        last_move_was_chase = True
                        self._move_status = f"Chasing ({'+'.join(keys)})"
                        ok_m, keys, ux, uy, dur_ms = self._safe_move(
                            keys,
                            ux,
                            uy,
                            dur_ms,
                            omap,
                            tag="AUTO MONSTER",
                            avoid_landmarks=avoid_lm,
                            safe_distance=lm_dist,
                            frame=img2,
                        )
                        last_unit = (ux, uy)
                        if self._stop_event.is_set():
                            break
                        if ok_m:
                            est_x += ux * dur_ms
                            est_y += uy * dur_ms
                            move_count += 1
                            pre_walk_frame = img2
                            if move_count == 1 or move_count % 10 == 0:
                                self._log(
                                    f"[AUTO MONSTER] Chasing monster at ({tx},{ty}) -> {'+'.join(keys)} ({dur_ms}ms)"
                                )
                            if use_smart_cam and move_count % 12 == 0:
                                self.controller.zoom_camera("out", duration_ms=220, stop_event=self._stop_event)
                                pre_walk_frame = None
                        if not interruptible_sleep(max(0.18, pause_sec * 0.5), self._stop_event):
                            break
                    else:
                        miss_scans += 1
                        last_move_was_chase = False
                        pre_move_frame = None

                        if close_hazard is not None:
                            hx, hy, h_reason = close_hazard
                            away_keys, aux, auy = vector_to_wasd(-hx, -hy if (hx or hy) else 1.0)
                            if omap is not None and omap.moves_toward_portal(aux, auy):
                                _, away_keys, aux, auy = omap.best_safe_direction()
                            a_dur = max(420, int(base_step * 1.25))
                            self._move_status = f"Avoiding {h_reason}"
                            self._log(
                                f"[AUTO MONSTER] Avoiding {h_reason} — moving {'+'.join(away_keys)} ({a_dur}ms)."
                            )
                            ok_a, away_keys, aux, auy, a_dur = self._safe_move(
                                away_keys,
                                aux,
                                auy,
                                a_dur,
                                omap,
                                tag="AUTO MONSTER",
                                avoid_landmarks=avoid_lm,
                                safe_distance=lm_dist,
                                frame=img2,
                            )
                            if self._stop_event.is_set():
                                break
                            if ok_a:
                                est_x += aux * a_dur
                                est_y += auy * a_dur
                            if use_smart_cam:
                                rot_dir = "left" if hx >= 0 else "right"
                                self._rotate_cam(rot_dir, duration_ms=380)
                            miss_scans = 0
                            if not interruptible_sleep(0.25, self._stop_event):
                                break
                            continue

                        if use_smart_cam:
                            blocked, open_dir = MonsterDetector.analyze_view_occlusion(img2)
                            if blocked:
                                sweep_dir = open_dir
                                self._move_status = f"Smart Cam ({open_dir})"
                                self._log(f"[AUTO MONSTER] View blocked — rotating {open_dir} + zoom out.")
                                self._rotate_cam(open_dir, duration_ms=400)
                                if self._stop_event.is_set():
                                    break
                                self.controller.zoom_camera("out", duration_ms=220, stop_event=self._stop_event)
                                if not interruptible_sleep(0.25, self._stop_event):
                                    break
                                continue
                            if miss_scans == 1:
                                sweep_dir = open_dir
                                self._move_status = f"Scanning ({sweep_dir})"
                                self._rotate_cam(sweep_dir, duration_ms=360)
                                if not interruptible_sleep(0.22, self._stop_event):
                                    break
                                continue
                            if miss_scans == 2:
                                self._move_status = f"Scanning ({sweep_dir})"
                                self._rotate_cam(sweep_dir, duration_ms=360)
                                if self._stop_event.is_set():
                                    break
                                self.controller.zoom_camera("out", duration_ms=180, stop_event=self._stop_event)
                                if not interruptible_sleep(0.22, self._stop_event):
                                    break
                                continue

                        if miss_scans >= (3 if use_smart_cam else 2):
                            miss_scans = 0
                            roam_blocked = omap.blocked_indices(0.30) if omap is not None else set()
                            if avoid_lm:
                                roam_blocked |= self._nogo_mem.blocked_dirs(safe_distance=lm_dist)
                            dir_idx, keys, ux, uy, dur_ms = pick_patrol_step(
                                est_x, est_y, base_step, last_dir_idx, blocked_dirs=roam_blocked
                            )
                            if omap is not None and omap.moves_toward_portal(ux, uy):
                                dir_idx, keys, ux, uy = omap.best_safe_direction()
                            self._move_status = f"Roam {'+'.join(keys)}"
                            ok_m, keys, ux, uy, dur_ms = self._safe_move(
                                keys,
                                ux,
                                uy,
                                dur_ms,
                                omap,
                                tag="AUTO MONSTER",
                                avoid_landmarks=avoid_lm,
                                safe_distance=lm_dist,
                                frame=img2,
                            )
                            last_dir_idx = ObstacleMap.direction_index(ux, uy)
                            last_unit = (ux, uy)
                            if self._stop_event.is_set():
                                break
                            if ok_m:
                                est_x += ux * dur_ms
                                est_y += uy * dur_ms
                                pre_walk_frame = img2

                        if not interruptible_sleep(pause_sec, self._stop_event):
                            break
        except Exception as exc:
            if not self._stop_event.is_set():
                self._log(f"[AUTO MOVE] Error: {exc}")
        finally:
            self.controller.release_movement_keys()
            self._move_status = ""

    # ------------------------------------------------------------------
    # Optional Auto Screen Match Trigger
    # ------------------------------------------------------------------

    def _maybe_run_screen_match(
        self,
        sct: mss.mss,
        rule: FarmRule | None,
        settings: AppSettings,
    ) -> bool:
        if not rule or not rule.enabled or not rule.is_configured():
            return False

        now = time.monotonic()
        if now - self._last_screen_scan < max(0.04, settings.scan_interval_ms / 1000.0):
            return False
        self._last_screen_scan = now

        if now - self._last_screen_trigger < max(0.05, rule.cooldown_sec):
            return False

        scan_rect, _ = resolve_scan_rect(settings.scan_target)
        if scan_rect is None:
            return False

        frame = capture_region_bgr(scan_rect, sct=sct)
        if frame is None:
            return False

        res = self.matcher.match_rule(frame, (scan_rect.x, scan_rect.y), rule)
        rule.last_confidence = res.confidence
        if not res.found:
            return False

        self._last_screen_trigger = time.monotonic()
        rule.trigger_count += 1
        self._screen_triggers += 1
        pt_txt = f" at {res.center}" if res.center else ""
        self._log(f"SCREEN MATCH [{rule.name}] ({res.confidence * 100:.1f}%){pt_txt} -> {rule.action_summary()}")
        self.execute_rule_action(rule, res)
        return True

    # ------------------------------------------------------------------
    # Fishing Worker Loop (Hold Cast -> Detect 'Click Fast!' -> Burst -> Cooldown)
    # ------------------------------------------------------------------

    @staticmethod
    def resolve_fishing_point(
        cfg: FishingConfig,
        settings: AppSettings,
    ) -> tuple[int, int]:
        """Map Fishing tap coordinates onto the active Roblox window or screen."""
        scan_rect, _ = resolve_scan_rect(settings.scan_target)
        if scan_rect is None:
            return int(cfg.cast_x), int(cfg.cast_y)
        px = scan_rect.x + min(max(0, int(cfg.cast_x)), max(0, scan_rect.width - 1))
        py = scan_rect.y + min(max(0, int(cfg.cast_y)), max(0, scan_rect.height - 1))
        return px, py

    def _wait_for_error_banner_clear(
        self,
        sct: mss.mss,
        settings: AppSettings,
        max_wait: float | None = None,
    ) -> None:
        """Wait briefly for a bottom coral failure banner to fade so the next loop won't double-count it."""
        limit = self.FISHING_BANNER_CLEAR_MAX_SEC if max_wait is None else float(max_wait)
        if limit <= 0:
            return
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline and not self._stop_event.is_set():
            img = self._capture_pil_frame(sct, settings)
            if img is not None:
                still_vis, _ = FishingBannerDetector.has_error_banner(img)
                if not still_vis:
                    return
            if not interruptible_sleep(0.08, self._stop_event):
                return

    def _run_fishing_loop(self) -> None:
        """Runs the Hold Cast -> Wait for 'Click Fast!' / Failure Banner -> Rapid Burst -> Detect Item loop."""
        last_wait_log = 0.0
        ocr_worker: WinOcrWorker | None = None
        if self._ocr_fn_override is not None:
            ocr_fn: OcrFn = self._ocr_fn_override
        else:
            ocr_worker = WinOcrWorker()
            threading.Thread(
                target=ocr_worker.warmup, name="FishingOcrWarmup", daemon=True
            ).start()
            ocr_fn = ocr_worker.recognize

        try:
            with mss.mss() as sct:
                while not self._stop_event.is_set():
                    with self._lock:
                        cfg = self._fishing
                        screen_rule = self._screen_rule
                        settings = self._settings

                    if self._input_paused.is_set():
                        interruptible_sleep(0.05, self._stop_event)
                        continue

                    if settings.only_when_roblox_focused and not is_roblox_focused():
                        now_m = time.monotonic()
                        if now_m - last_wait_log > 6.0:
                            self._log("[FISHING] Paused: waiting for Roblox Player window to be focused...")
                            last_wait_log = now_m
                        self._emit_status(True, "Waiting for Roblox focus", 0.0)
                        interruptible_sleep(0.25, self._stop_event)
                        continue

                    self._maybe_run_screen_match(sct, screen_rule, settings)
                    if self._stop_event.is_set():
                        break

                    self._fishing_loops += 1
                    loop_num = self._fishing_loops
                    tx, ty = self.resolve_fishing_point(cfg, settings)
                    hold_ms = int(round(cfg.hold_seconds * 1000))

                    # ==================== STEP 1: HOLD TO CAST ====================
                    self._emit_status(True, f"HOLDING CAST ({cfg.hold_seconds:.1f}s)", 0.0)
                    self._log(
                        f"[FISHING][Loop #{loop_num}] Step 1: Holding cast at ({tx}, {ty}) for {cfg.hold_seconds:.1f}s..."
                    )

                    hold_done = threading.Event()
                    hold_ok = [False]

                    def _do_hold(px: int = tx, py: int = ty, dms: int = hold_ms) -> None:
                        try:
                            hold_ok[0] = self.controller.hold_mouse(
                                px, py, dms, button="left", stop_event=self._stop_event
                            )
                        finally:
                            hold_done.set()

                    hold_th = threading.Thread(target=_do_hold, name="FishingHold", daemon=True)
                    hold_th.start()
                    hold_t0 = time.monotonic()
                    while not hold_done.is_set():
                        if self._stop_event.is_set():
                            break
                        rem = max(0.0, cfg.hold_seconds - (time.monotonic() - hold_t0))
                        self._emit_status(True, f"HOLDING CAST ({rem:.1f}s left)", 0.0)
                        interruptible_sleep(0.18, self._stop_event)

                    hold_th.join(timeout=1.0)
                    if self._stop_event.is_set() or not hold_ok[0]:
                        break

                    # ==================== STEP 2: DETECT 'CLICK FAST!' OR FAILURE BANNER ====================
                    self._emit_status(True, "WAITING FOR 'CLICK FAST!'", 0.0)
                    self._log(
                        f"[FISHING][Loop #{loop_num}] Step 2: Scanning for 'Click Fast!' bar (max {cfg.wait_timeout_seconds:.1f}s)..."
                    )

                    wait_start = time.monotonic()
                    last_emit = wait_start - 1.0
                    last_err_ocr = 0.0
                    detected_click_fast = False
                    early_banner_kind: str | None = None
                    early_banner_text = ""

                    while (time.monotonic() - wait_start) < cfg.wait_timeout_seconds:
                        if self._stop_event.is_set():
                            break
                        if settings.only_when_roblox_focused and not is_roblox_focused():
                            self._emit_status(True, "Waiting for Roblox focus", 0.0)
                            interruptible_sleep(0.2, self._stop_event)
                            continue

                        now = time.monotonic()
                        if (now - last_emit) >= 0.25:
                            el = now - wait_start
                            self._emit_status(
                                True,
                                f"WAITING FOR 'CLICK FAST!' ({el:.1f}s / {cfg.wait_timeout_seconds:.0f}s)",
                                0.0,
                            )
                            last_emit = now

                        img = self._capture_pil_frame(sct, settings)
                        if img is not None:
                            is_cf, metrics, _ = ClickFastDetector.detect(img, annotate=False)
                            if is_cf:
                                detected_click_fast = True
                                self._fishing_water_misses = 0
                                self._log(f"[FISHING][Loop #{loop_num}] 'Click Fast!' DETECTED! {metrics}")
                                break

                            has_err, _ = FishingBannerDetector.has_error_banner(img)
                            if has_err and (now - last_err_ocr) >= 0.20:
                                last_err_ocr = now
                                kind, raw_txt = FishingBannerDetector.detect_error_banner(
                                    img, ocr_fn=ocr_fn
                                )
                                if kind is not None:
                                    early_banner_kind = kind
                                    early_banner_text = raw_txt
                                    break
                        else:
                            if not interruptible_sleep(0.15, self._stop_event):
                                break
                            continue

                        if not interruptible_sleep(0.025, self._stop_event):
                            break

                    if self._stop_event.is_set():
                        break

                    # Handle early 'Cast into the water!' / 'It got away...' (restart loop, NOT a catch)
                    if not detected_click_fast and early_banner_kind is not None:
                        if early_banner_kind == FishingBannerDetector.KIND_CAST_WATER:
                            self._fishing_water_misses += 1
                            label_txt = early_banner_text or "Cast into the water!"
                            self._log(
                                f"[FISHING][Loop #{loop_num}] '{label_txt}' "
                                f"({self._fishing_water_misses}/{self.FISHING_MAX_WATER_MISSES}) — not a catch."
                            )
                            if self._fishing_water_misses >= self.FISHING_MAX_WATER_MISSES:
                                self._fishing_stop_reason = (
                                    f"Cast into the water! ({self.FISHING_MAX_WATER_MISSES}x in a row)"
                                )
                                self._log(
                                    f"[FISHING] Auto-stopped: 'Cast into the water!' detected "
                                    f"{self.FISHING_MAX_WATER_MISSES} times in a row. Face the water and restart."
                                )
                                self._stop_event.set()
                                break
                            self._emit_status(
                                True,
                                f"CAST INTO WATER ({self._fishing_water_misses}/{self.FISHING_MAX_WATER_MISSES}) — Recasting",
                                0.0,
                            )
                            self._wait_for_error_banner_clear(sct, settings)
                            continue

                        # 'It got away...' — cast landed in water, so reset water-miss streak & restart
                        self._fishing_water_misses = 0
                        label_txt = early_banner_text or "It got away..."
                        self._log(
                            f"[FISHING][Loop #{loop_num}] '{label_txt}' — not a catch. Restarting loop..."
                        )
                        self._emit_status(True, "IT GOT AWAY — Recasting", 0.0)
                        self._wait_for_error_banner_clear(sct, settings)
                        continue

                    # ==================== STEP 3: RAPID CLICK BURST ====================
                    if detected_click_fast:
                        self._fishing_water_misses = 0
                        burst_num = 0
                        click_succeeded = False
                        while not self._stop_event.is_set():
                            burst_num += 1
                            self._emit_status(
                                True,
                                f"CLICKING FAST! ({cfg.click_count}x Burst #{burst_num})",
                                0.0,
                            )
                            self._log(
                                f"[FISHING][Loop #{loop_num}] Step 3: Sending {cfg.click_count}x burst #{burst_num} @ {cfg.click_interval_ms}ms..."
                            )
                            tx, ty = self.resolve_fishing_point(cfg, settings)
                            ok_click = self.controller.fast_click(
                                tx,
                                ty,
                                count=cfg.click_count,
                                interval_ms=cfg.click_interval_ms,
                                stop_event=self._stop_event,
                            )
                            if not ok_click:
                                break
                            click_succeeded = True

                            if not cfg.keep_clicking_while_visible or burst_num >= 4:
                                break

                            img_chk = self._capture_pil_frame(sct, settings)
                            if img_chk is not None:
                                still_cf, _, _ = ClickFastDetector.detect(img_chk, annotate=False)
                                if not still_cf:
                                    break
                            else:
                                break

                        # ==================== STEP 3B: DETECT CATCH RESULT & ITEM ====================
                        if click_succeeded and not self._stop_event.is_set():
                            self._emit_status(True, "DETECTING CATCH...", 0.0)
                            post_start = time.monotonic()
                            last_post_ocr = 0.0
                            caught_item: CaughtItem | None = None
                            reel_failed_kind: str | None = None
                            reel_failed_text = ""

                            while (time.monotonic() - post_start) < self.FISHING_POST_REEL_SCAN_SEC:
                                if self._stop_event.is_set():
                                    break
                                img_post = self._capture_pil_frame(sct, settings)
                                if img_post is not None:
                                    now_p = time.monotonic()
                                    if (now_p - last_post_ocr) >= 0.12:
                                        has_err, _ = FishingBannerDetector.has_error_banner(img_post)
                                        if has_err:
                                            last_post_ocr = now_p
                                            kind, raw_txt = FishingBannerDetector.detect_error_banner(
                                                img_post, ocr_fn=ocr_fn
                                            )
                                            if kind is not None:
                                                reel_failed_kind = kind
                                                reel_failed_text = raw_txt
                                                break

                                        has_rew, _ = FishingItemDetector.has_reward_banner(img_post)
                                        if has_rew:
                                            last_post_ocr = now_p
                                            item = FishingItemDetector.detect_caught_item(
                                                img_post, ocr_fn=ocr_fn
                                            )
                                            if item is not None:
                                                caught_item = item
                                                break

                                if not interruptible_sleep(0.06, self._stop_event):
                                    break

                            if self._stop_event.is_set():
                                break

                            if reel_failed_kind is not None:
                                if reel_failed_kind == FishingBannerDetector.KIND_CAST_WATER:
                                    self._fishing_water_misses += 1
                                    self._log(
                                        f"[FISHING][Loop #{loop_num}] '{reel_failed_text or 'Cast into the water!'}' "
                                        f"({self._fishing_water_misses}/{self.FISHING_MAX_WATER_MISSES}) — not a catch."
                                    )
                                    if self._fishing_water_misses >= self.FISHING_MAX_WATER_MISSES:
                                        self._fishing_stop_reason = (
                                            f"Cast into the water! ({self.FISHING_MAX_WATER_MISSES}x in a row)"
                                        )
                                        self._stop_event.set()
                                        break
                                else:
                                    self._fishing_water_misses = 0
                                    self._log(
                                        f"[FISHING][Loop #{loop_num}] '{reel_failed_text or 'It got away...'}' "
                                        "after reel — not counted as a catch. Restarting..."
                                    )
                                self._emit_status(True, "IT GOT AWAY — Recasting", 0.0)
                                self._wait_for_error_banner_clear(sct, settings)
                                continue

                            self._fishing_catches += 1
                            ts_str = time.strftime("%H:%M:%S")
                            if caught_item is not None:
                                prev_qty = self._fishing_items.get(caught_item.item_name, 0)
                                self._fishing_items[caught_item.item_name] = prev_qty + caught_item.quantity
                                self._fishing_item_history.append(
                                    (ts_str, caught_item.item_name, caught_item.quantity)
                                )
                                if len(self._fishing_item_history) > MAX_FISHING_HISTORY:
                                    del self._fishing_item_history[:-MAX_FISHING_HISTORY]
                                self._fishing_last_item = caught_item.display_text
                                self._emit_status(True, f"CAUGHT {caught_item.display_text}", 0.0)
                                self._log(
                                    f"[FISHING][Loop #{loop_num}] Caught {caught_item.display_text}! "
                                    f"(Total {caught_item.item_name}: {self._fishing_items[caught_item.item_name]}, "
                                    f"Catches: {self._fishing_catches})"
                                )
                            else:
                                self._fishing_item_history.append((ts_str, "Unknown catch", 0))
                                if len(self._fishing_item_history) > MAX_FISHING_HISTORY:
                                    del self._fishing_item_history[:-MAX_FISHING_HISTORY]
                                self._emit_status(True, "CAUGHT ITEM", 0.0)
                                self._log(
                                    f"[FISHING][Loop #{loop_num}] Completed reel burst! Catches: {self._fishing_catches}"
                                )
                    else:
                        self._log(
                            f"[FISHING][Loop #{loop_num}] No 'Click Fast!' within {cfg.wait_timeout_seconds:.1f}s. Recasting..."
                        )

                    if self._stop_event.is_set():
                        break

                    # ==================== STEP 4: LOOP COOLDOWN ====================
                    if cfg.cooldown_seconds > 0:
                        self._emit_status(True, f"COOLDOWN ({cfg.cooldown_seconds:.1f}s)", 0.0)
                        if not interruptible_sleep(cfg.cooldown_seconds, self._stop_event):
                            break

                    if (
                        not self._stop_event.is_set()
                        and settings.anti_afk_enabled
                        and (time.monotonic() - self._last_anti_afk) >= settings.anti_afk_interval_sec
                    ):
                        self._last_anti_afk = time.monotonic()
                        if not settings.only_when_roblox_focused or is_roblox_focused():
                            self.controller.press_key(settings.anti_afk_key, stop_event=self._stop_event)
                            self._log(f"[FISHING] Anti-AFK heartbeat: pressed [{settings.anti_afk_key.upper()}]")
        except Exception as exc:
            self._log(f"[FISHING] Error: {exc}")
        finally:
            if ocr_worker is not None:
                ocr_worker.close()
            self.controller.release_all()
            stop_label = (
                f"Stopped: {self._fishing_stop_reason}"
                if self._fishing_stop_reason
                else "Stopped"
            )
            self._emit_status(False, stop_label, 0.0)

    # ------------------------------------------------------------------
    # Auto Mine Worker Loop (Move Closer to Ore + Smart Camera + Wait)
    # ------------------------------------------------------------------

    def _maybe_save_mine_debug(self, frame: Image.Image | None) -> None:
        if os.environ.get("RMM_MINE_DEBUG") != "1" or frame is None:
            return
        now = time.monotonic()
        if (now - self._last_mine_debug_save) < 0.5:
            return
        self._last_mine_debug_save = now
        try:
            debug_dir = Path("data") / "debug"
            debug_dir.mkdir(parents=True, exist_ok=True)
            safe_state = re.sub(r"[^a-zA-Z0-9_-]+", "_", self._mine.state.strip().lower()) or "state"
            ts = f"{time.time():.2f}".replace(".", "_")
            out_path = debug_dir / f"mine_{ts}_{safe_state}.png"
            overlay = self._mine.render_debug(frame)
            overlay.save(out_path)
            existing = sorted(debug_dir.glob("mine_*.png"), key=lambda p: p.stat().st_mtime)
            for old in existing[:-100]:
                try:
                    old.unlink()
                except OSError:
                    pass
        except Exception:
            pass

    def _execute_mine_wall_escape(
        self,
        sct: mss.mss,
        settings: AppSettings,
        wall_helper: WallStuckHelper,
        reason: str,
        pre_img: Image.Image,
        use_smart_cam: bool,
    ) -> tuple[bool, bool]:
        """Cave-safe wall recovery for Auto Mine: test camera first, then S -> S+A -> S+D -> W."""
        _, occ_open_dir = MonsterDetector.analyze_view_occlusion(pre_img)
        check_dir = wall_helper.next_camera_check_direction(occ_open_dir)
        self._move_status = f"Wall-check ({check_dir})"
        self._emit_status(True, self._move_status, 0.0)
        self._log(f"[AUTO MINE] Wall-stuck check ({reason}) — testing camera ({check_dir}) first...")

        pre_cam_bytes = MonsterDetector._downsample_bytes(pre_img)
        ok_rot = self.controller.rotate_camera(check_dir, duration_ms=420, stop_event=self._stop_event)
        if ok_rot:
            self._mine.notify_camera_rotate(check_dir, 420)
        if self._stop_event.is_set():
            return False, False
        if not interruptible_sleep(0.18, self._stop_event):
            return False, False

        after_cam_img = self._capture_pil_frame(sct, settings)
        if self._stop_event.is_set():
            return False, False

        cam_delta = 0.0
        still_occluded = False
        if after_cam_img is not None:
            after_cam_bytes = MonsterDetector._downsample_bytes(after_cam_img)
            cam_delta = MonsterDetector.view_change_ratio_bytes(pre_cam_bytes, after_cam_bytes)
            still_occluded, _ = MonsterDetector.analyze_view_occlusion(after_cam_img)
            if (
                ok_rot
                and cam_delta >= WallStuckHelper.CAMERA_CHECK_MOVED_THRESHOLD
                and not still_occluded
                and wall_helper.failed_walk_streak < 2
            ):
                self._log(
                    f"[AUTO MINE] Camera moved ({cam_delta * 100:.0f}%) — not stuck, scanning new view."
                )
                wall_helper.mark_camera_free(post_img=after_cam_img)
                if not interruptible_sleep(0.15, self._stop_event):
                    return False, False
                return True, False
            pre_img = after_cam_img

        plan = wall_helper.build_escape_plan()
        ref_bytes = MonsterDetector._downsample_bytes(pre_img)
        post_img: Image.Image | None = None
        any_moved = False
        ore_spotted = False
        tried_labels: list[str] = []

        for keys, ux, uy, dur_ms in plan:
            step_label = "+".join(keys)
            self._move_status = f"Wall escape {step_label}"
            self._emit_status(True, self._move_status, 0.0)
            if not tried_labels:
                self._log(f"[AUTO MINE] Wall-stuck confirmed — holding {step_label} ({dur_ms}ms).")
            else:
                self._log(f"[AUTO MINE] Still stuck after {tried_labels[-1]} — trying {step_label} ({dur_ms}ms).")
            tried_labels.append(step_label)

            ok_m, _skeys, m_ux, m_uy, m_dur = self._safe_move(
                keys,
                ux,
                uy,
                dur_ms,
                None,
                tag="AUTO MINE",
                avoid_landmarks=False,
                frame=post_img or pre_img,
            )
            if self._stop_event.is_set():
                return False, True
            if ok_m:
                self._mine.notify_move(m_ux, m_uy, m_dur)
            else:
                break

            if not interruptible_sleep(0.20, self._stop_event):
                return False, True

            img_p = self._capture_pil_frame(sct, settings)
            if self._stop_event.is_set():
                return False, True
            if img_p is None:
                any_moved = True
                break

            post_img = img_p
            cur_bytes = MonsterDetector._downsample_bytes(img_p)
            moved_r = MonsterDetector.view_change_ratio_bytes(ref_bytes, cur_bytes)
            if moved_r >= WallStuckHelper.ESCAPE_MOVED_THRESHOLD:
                any_moved = True
            ref_bytes = cur_bytes

            occ_post, _ = MonsterDetector.analyze_view_occlusion(img_p)
            ores_post = OreDetector.detect(img_p)
            if ores_post and not occ_post:
                ore_spotted = True
                any_moved = True
                self._log(
                    f"[AUTO MINE] Cleared wall via {step_label} ({moved_r * 100:.0f}% change, {len(ores_post)} ore spotted)."
                )
                break

        broke_free = ore_spotted or any_moved
        if use_smart_cam and not self._stop_event.is_set():
            self.controller.zoom_camera("out", duration_ms=240, stop_event=self._stop_event)
            if self._stop_event.is_set():
                return False, True
            need_rot = not broke_free
            open_dir = "right"
            if post_img is not None:
                occ, open_dir = MonsterDetector.analyze_view_occlusion(post_img)
                need_rot = need_rot or occ
            if need_rot:
                if self.controller.rotate_camera(open_dir, duration_ms=420, stop_event=self._stop_event):
                    self._mine.notify_camera_rotate(open_dir, 420)
                if self._stop_event.is_set():
                    return False, True
                img_after = self._capture_pil_frame(sct, settings)
                if img_after is not None:
                    post_img = img_after

        wall_helper.finish_escape(post_img=post_img)
        if not ore_spotted:
            seq_label = " → ".join(tried_labels) if tried_labels else "S → S+A → S+D → W"
            self._log(
                f"[AUTO MINE] Finished {seq_label} recovery ({'moved' if any_moved else 'resuming scan'})."
            )
        interruptible_sleep(0.20, self._stop_event)
        return True, True

    def _run_mine_loop(self) -> None:
        """Runs Auto Mine: Smart Camera -> Move closer to nearest ore -> Wait to mine -> Next."""
        last_wait_log = 0.0
        last_status_emit = 0.0
        camera_setup_done = False
        prev_frame: Image.Image | None = None
        pre_walk_frame: Image.Image | None = None

        with self._lock:
            init_mine = self._auto_mine
        wall_helper = WallStuckHelper(
            timeout_sec=init_mine.wall_stuck_timeout_sec,
            hold_ms=init_mine.wall_escape_hold_ms,
        )

        try:
            with mss.mss() as sct:
                while not self._stop_event.is_set():
                    with self._lock:
                        cfg = self._auto_mine
                        settings = self._settings

                    if self._input_paused.is_set():
                        self.controller.release_movement_keys()
                        interruptible_sleep(0.05, self._stop_event)
                        continue

                    if settings.only_when_roblox_focused and not is_roblox_focused():
                        self.controller.release_movement_keys()
                        now_m = time.monotonic()
                        if now_m - last_wait_log > 6.0:
                            self._log("[AUTO MINE] Paused: waiting for Roblox Player window to be focused...")
                            last_wait_log = now_m
                        self._move_status = "Paused (unfocused)"
                        if now_m - last_status_emit >= 0.30:
                            self._emit_status(True, "Waiting for Roblox focus", 0.0)
                            last_status_emit = now_m
                        interruptible_sleep(0.20, self._stop_event)
                        continue

                    use_smart_cam = bool(cfg.smart_camera)

                    # One-time Smart Camera bird's-eye overview once Roblox is focused
                    if not camera_setup_done and use_smart_cam:
                        scan_rect, _ = resolve_scan_rect(settings.scan_target)
                        self._move_status = "Setting Smart Camera..."
                        self._emit_status(True, "Setting Smart Camera...", 0.0)
                        self.controller.set_camera_overview(
                            center_xy=scan_rect.center if scan_rect else None,
                            stop_event=self._stop_event,
                        )
                        camera_setup_done = True
                        self._log("[AUTO MINE] Smart Camera bird's-eye overview set.")
                        if self._stop_event.is_set():
                            break
                        if not interruptible_sleep(0.20, self._stop_event):
                            break

                    self._mine.update_params(
                        mine_wait_sec=cfg.mine_wait_sec,
                        early_leave_on_break=cfg.early_leave_on_break,
                        mine_radius=cfg.mine_radius,
                        base_step_ms=cfg.move_step_ms,
                        smart_camera=use_smart_cam,
                    )
                    wall_helper.timeout_sec = max(1.0, float(cfg.wall_stuck_timeout_sec))
                    wall_helper.hold_ms = max(500, min(5000, int(cfg.wall_escape_hold_ms)))

                    t0 = time.monotonic()
                    img = self._capture_pil_frame(sct, settings)
                    if self._stop_event.is_set():
                        break
                    if img is None:
                        interruptible_sleep(0.35, self._stop_event)
                        continue

                    # 1. Wall-stuck safety (paused during intentional stationary MINE_WAIT)
                    if self._mine.state == "MINE_WAIT":
                        wall_helper.mark_camera_free(post_img=img, now=t0)
                        pre_walk_frame = None
                    else:
                        if pre_walk_frame is not None:
                            walk_ratio = MonsterDetector.view_change_ratio(pre_walk_frame, img)
                            wall_helper.record_walk_result(moved=(walk_ratio >= 0.040), now=t0)
                            pre_walk_frame = None
                        c1 = wall_helper.observe_frame(img, now=t0)
                        occ_now, _ = MonsterDetector.analyze_view_occlusion(img)
                        wall_helper.observe_occlusion(occ_now, now=t0)
                        wall_reason = wall_helper.check_trigger(now=t0, current_view_change=c1)
                        if wall_reason is None and self._mine.need_wall_stuck_check:
                            wall_reason = "ore approach stalled"
                            self._mine.need_wall_stuck_check = False
                        if wall_reason is not None:
                            ok_esc, _did_escape = self._execute_mine_wall_escape(
                                sct=sct,
                                settings=settings,
                                wall_helper=wall_helper,
                                reason=wall_reason,
                                pre_img=img,
                                use_smart_cam=use_smart_cam,
                            )
                            if not ok_esc or self._stop_event.is_set():
                                break
                            self._mine.tracker.blacklist_locked(time.monotonic())
                            self._mine.state = "SEARCH"
                            self._mine.miss_scans = 0
                            prev_frame = None
                            pre_walk_frame = None
                            continue

                    # 2. Ore detection + state machine step
                    cam_moved = False
                    if prev_frame is not None:
                        cam_moved = (
                            MonsterDetector.view_change_ratio(prev_frame, img)
                            > MonsterDetector.MAX_GLOBAL_CHANGE
                        )

                    cands = OreDetector.detect(img)
                    self._ores_detected = len(cands)

                    prev_state = self._mine.state
                    now_step = time.monotonic()
                    actions = self._mine.step(img, cands, cam_moved, now_step)
                    self._move_status = self._mine.last_status_text

                    if self._mine.state != prev_state:
                        self._maybe_save_mine_debug(img)
                        if self._mine.state == "MINE_WAIT":
                            self._log(
                                f"[AUTO MINE] Near ore — waiting {cfg.mine_wait_sec:.1f}s to mine..."
                            )

                    if self._mine.last_mined_event:
                        self._log(
                            f"[AUTO MINE] Finished ore #{self._mine.ores_mined} (visible ores: {len(cands)})."
                        )
                    if self._mine.last_blacklist_reason:
                        self._log(
                            f"[AUTO MINE] Skipped ore ({self._mine.last_blacklist_reason})."
                        )

                    # 3. Execute emitted movement / camera actions (no clicking / no hotbar switching)
                    did_move_or_rot = False
                    for act in actions:
                        if self._stop_event.is_set():
                            break
                        if act.kind == "move" and act.keys and act.ms > 0:
                            ok_m, skeys, sux, suy, sdur = self._safe_move(
                                act.keys,
                                act.ux,
                                act.uy,
                                act.ms,
                                None,
                                tag="AUTO MINE",
                                avoid_landmarks=False,
                                frame=img,
                            )
                            if self._stop_event.is_set():
                                break
                            if ok_m:
                                self._mine.notify_move(sux, suy, sdur)
                                pre_walk_frame = img
                                did_move_or_rot = True
                                if act.reason in ("approach", "detour") and (
                                    now_step - self._last_mine_approach_log
                                ) >= 2.5:
                                    self._last_mine_approach_log = now_step
                                    self._log(
                                        f"[AUTO MINE] {self._mine.last_status_text} -> {'+'.join(skeys)} ({sdur}ms)"
                                    )
                        elif act.kind == "hold":
                            self.controller.release_movement_keys()
                        elif act.kind == "rotate" and act.dir:
                            rot_ms = max(120, act.ms)
                            if self.controller.rotate_camera(
                                act.dir, duration_ms=rot_ms, stop_event=self._stop_event
                            ):
                                self._mine.notify_camera_rotate(act.dir, rot_ms)
                                did_move_or_rot = True
                                pre_walk_frame = None
                        elif act.kind == "zoom":
                            self.controller.zoom_camera(
                                act.dir or "out",
                                duration_ms=max(120, act.ms),
                                stop_event=self._stop_event,
                            )
                            did_move_or_rot = True
                            pre_walk_frame = None

                    prev_frame = img

                    now_emit = time.monotonic()
                    if (now_emit - last_status_emit) >= 0.15 or self._mine.state != prev_state or self._mine.last_mined_event:
                        self._emit_status(True, self._mine.last_status_text, 0.0)
                        last_status_emit = now_emit

                    # Anti-AFK heartbeat
                    if (
                        not self._stop_event.is_set()
                        and settings.anti_afk_enabled
                        and (time.monotonic() - self._last_anti_afk) >= settings.anti_afk_interval_sec
                    ):
                        self._last_anti_afk = time.monotonic()
                        if not settings.only_when_roblox_focused or is_roblox_focused():
                            self.controller.press_key(settings.anti_afk_key, stop_event=self._stop_event)
                            self._log(f"[AUTO MINE] Anti-AFK heartbeat: pressed [{settings.anti_afk_key.upper()}]")

                    # Responsive cadence per state
                    elapsed_tick = time.monotonic() - t0
                    pause_sec = max(0.0, min(5.0, cfg.move_pause_ms / 1000.0))
                    if self._mine.state == "MINE_WAIT":
                        sleep_s = max(0.04, 0.15 - elapsed_tick)
                    elif self._mine.state == "APPROACH":
                        sleep_s = 0.06 if did_move_or_rot else max(0.05, 0.12 - elapsed_tick)
                    else:
                        sleep_s = (
                            max(0.12, min(0.45, pause_sec))
                            if did_move_or_rot
                            else max(0.10, 0.18 - elapsed_tick)
                        )
                    if not interruptible_sleep(sleep_s, self._stop_event):
                        break
        except Exception as exc:
            if not self._stop_event.is_set():
                self._log(f"[AUTO MINE] Error: {exc}")
        finally:
            self.controller.release_movement_keys()
            self._move_status = ""
            self._ores_detected = 0
            self._emit_status(False, "Stopped", 0.0)

    # ------------------------------------------------------------------
    # Primary Switch Hit Worker Loop
    # ------------------------------------------------------------------

    def _run_loop(self) -> None:
        slot_index = 0
        swings_in_window = 0
        hps_timer = time.perf_counter()
        current_hps = 0.0
        last_status_emit = 0.0
        last_wait_log = 0.0
        camera_setup_done = False

        try:
            with mss.mss() as sct:
                # Start companion movement thread if Auto Monster or Random is selected
                with self._lock:
                    init_sh = self._switch_hit
                    init_settings = self._settings

                # One-time Smart Camera overview setup (wait until Roblox focused if focus-guard is ON)
                if (
                    init_sh.move_mode == MoveMode.AUTO_MONSTER
                    and init_sh.smart_camera
                    and not self._stop_event.is_set()
                ):
                    if not init_settings.only_when_roblox_focused or is_roblox_focused():
                        scan_rect, _ = resolve_scan_rect(init_settings.scan_target)
                        self._emit_status(True, "Setting Smart Camera...", 0.0)
                        self.controller.set_camera_overview(
                            center_xy=scan_rect.center if scan_rect else None,
                            stop_event=self._stop_event,
                        )
                        camera_setup_done = True
                        self._log("[SMART CAM] Set bird's-eye overview camera.")

                if init_sh.move_mode in (MoveMode.AUTO_MONSTER, MoveMode.RANDOM) and not self._stop_event.is_set():
                    self._move_thread = threading.Thread(
                        target=self._run_movement_loop, name="AutoMoveWorker", daemon=True
                    )
                    self._move_thread.start()

                while not self._stop_event.is_set():
                    with self._lock:
                        switch_hit = self._switch_hit
                        screen_rule = self._screen_rule
                        settings = self._settings

                    # Dynamically spawn movement thread if user switches mode from Off -> Auto Monster/Random live
                    if (
                        switch_hit.move_mode in (MoveMode.AUTO_MONSTER, MoveMode.RANDOM)
                        and (self._move_thread is None or not self._move_thread.is_alive())
                    ):
                        self._move_thread = threading.Thread(
                            target=self._run_movement_loop, name="AutoMoveWorker", daemon=True
                        )
                        self._move_thread.start()

                    if self._input_paused.is_set():
                        interruptible_sleep(0.05, self._stop_event)
                        continue

                    if settings.only_when_roblox_focused and not is_roblox_focused():
                        now_m = time.monotonic()
                        if now_m - last_wait_log > 6.0:
                            self._log("Paused: waiting for Roblox Player window to be focused...")
                            last_wait_log = now_m
                        if now_m - last_status_emit > 0.35:
                            self._active_slot = ""
                            self._emit_status(True, "Waiting for Roblox focus", 0.0)
                            last_status_emit = now_m
                        interruptible_sleep(0.2, self._stop_event)
                        continue

                    # Complete deferred Smart Camera setup once Roblox gets focused
                    if (
                        not camera_setup_done
                        and switch_hit.move_mode == MoveMode.AUTO_MONSTER
                        and switch_hit.smart_camera
                    ):
                        scan_rect, _ = resolve_scan_rect(settings.scan_target)
                        self.controller.set_camera_overview(
                            center_xy=scan_rect.center if scan_rect else None,
                            stop_event=self._stop_event,
                        )
                        camera_setup_done = True
                        self._log("[SMART CAM] Set bird's-eye overview camera.")

                    # Optional visual Auto Screen trigger check
                    self._maybe_run_screen_match(sct, screen_rule, settings)
                    if self._stop_event.is_set():
                        break

                    active_slots = switch_hit.valid_slots() if switch_hit.enabled else []
                    mode_suffix = (
                        " · HUNT"
                        if switch_hit.move_mode == MoveMode.AUTO_MONSTER
                        else (" · ROAM" if switch_hit.move_mode == MoveMode.RANDOM else "")
                    )

                    if active_slots:
                        if slot_index >= len(active_slots):
                            slot_index = 0

                        slot = active_slots[slot_index]
                        self._active_slot = slot
                        self._emit_status(True, f"Slot {slot}{mode_suffix}", current_hps)

                        center_pt = None
                        hotbar_coords: tuple[int, int, int] | None = None
                        detected_centers: list[tuple[int, int]] | None = None
                        need_rect = (
                            switch_hit.hit_mode == HitMode.CLICK_WINDOW_CENTER
                            or (
                                switch_hit.switch_method == SwitchMethod.CLICK_HOTBAR
                                and switch_hit.auto_detect_hotbar
                            )
                        )
                        if need_rect:
                            scan_rect, _ = resolve_scan_rect(settings.scan_target)
                            if scan_rect is not None:
                                center_pt = scan_rect.center
                                if (
                                    switch_hit.switch_method == SwitchMethod.CLICK_HOTBAR
                                    and switch_hit.auto_detect_hotbar
                                ):
                                    frame = capture_region_bgr(scan_rect, sct=sct)
                                    geom = detect_hotbar_from_frame(frame, (scan_rect.x, scan_rect.y))
                                    if geom is None:
                                        geom = compute_scaled_hotbar(scan_rect)
                                    hotbar_coords = (geom.slot1_x, geom.slot0_x, geom.hotbar_y)
                                    detected_centers = geom.centers

                        self.execute_switch_step(
                            slot,
                            switch_hit,
                            center_point=center_pt,
                            hotbar_coords=hotbar_coords,
                            detected_centers=detected_centers,
                        )
                        if self._stop_event.is_set():
                            break

                        self._total_swings += 1
                        swings_in_window += 1
                        slot_index += 1
                        completed_loop = False
                        if slot_index >= len(active_slots):
                            slot_index = 0
                            self._total_loops += 1
                            completed_loop = True

                        elapsed_hps = time.perf_counter() - hps_timer
                        if elapsed_hps >= 1.0:
                            current_hps = swings_in_window / elapsed_hps
                            swings_in_window = 0
                            hps_timer = time.perf_counter()

                        if time.monotonic() - last_status_emit >= 0.15 or completed_loop:
                            self._emit_status(True, f"Slot {slot}{mode_suffix}", current_hps)
                            last_status_emit = time.monotonic()

                        if not interruptible_sleep(switch_hit.switch_delay_ms / 1000.0, self._stop_event):
                            break

                        if completed_loop and switch_hit.loop_pause_ms > 0:
                            if not interruptible_sleep(switch_hit.loop_pause_ms / 1000.0, self._stop_event):
                                break
                    else:
                        self._active_slot = ""
                        if time.monotonic() - last_status_emit >= 0.35:
                            self._emit_status(True, f"Scanning Screen{mode_suffix}", 0.0)
                            last_status_emit = time.monotonic()
                        interruptible_sleep(max(0.03, settings.scan_interval_ms / 1000.0), self._stop_event)

                    if (
                        not self._stop_event.is_set()
                        and settings.anti_afk_enabled
                        and (time.monotonic() - self._last_anti_afk) >= settings.anti_afk_interval_sec
                    ):
                        self._last_anti_afk = time.monotonic()
                        if not settings.only_when_roblox_focused or is_roblox_focused():
                            self.controller.press_key(settings.anti_afk_key, stop_event=self._stop_event)
                            self._log(f"Anti-AFK heartbeat: pressed [{settings.anti_afk_key.upper()}]")
        except Exception as exc:
            self._log(f"Engine error: {exc}")
        finally:
            self._stop_event.set()
            if self._move_thread and self._move_thread.is_alive():
                self._move_thread.join(timeout=1.5)
            self._move_thread = None
            self.controller.release_all((*HOTBAR_KEYS, "w", "a", "s", "d", "left", "right", "i", "o"))
            self._active_slot = ""
            self._move_status = ""
            self._emit_status(False, "Stopped", 0.0)
