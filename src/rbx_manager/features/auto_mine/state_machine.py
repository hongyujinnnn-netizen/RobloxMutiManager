"""Pure offline-testable Auto Mine tracker and state machine.

No window, screen capture, or input controller calls belong in this module;
given captured PIL frames, detected ores, optional elevator/ladder/prompt
detections, and timestamps, `MineStateMachine` returns declarative `MineAction`
commands executed by `AutoMineTask`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from PIL import Image, ImageDraw

from rbx_manager.vision._common import (
    CELLS_PER_MS,
    DIRECTIONS_8,
    YAW_DEG_PER_MS,
)
from rbx_manager.vision.monsters import MonsterDetector
from rbx_manager.vision.movement import pick_patrol_step, vector_to_wasd
from rbx_manager.vision.obstacles import ObstacleMap
from .detector import OreCandidate, OreDetector
from .elevator_detector import (
    ElevatorHudState,
    ElevatorTarget,
    LadderCandidate,
    PromptDetection,
)

# Tunable mining constants (overridable from AutoMineConfig)
MINE_RADIUS: float = 0.09
MINE_WAIT_SEC: float = 2.5
APPROACH_MS_PER_UNIT: float = 1800.0
MIN_APPROACH_PULSE_MS: int = 100
LOST_GRACE: int = 3
BLACKLIST_SEC: float = 20.0
MINED_SUPPRESS_SEC: float = 4.0
EARLY_BREAK_MIN_WAIT_SEC: float = 1.0
EARLY_BREAK_ABSENT_FRAMES: int = 3

# Auto Elevator & Depths Ladder constants
ELEVATOR_WAIT_RADIUS: float = 0.26
ELEVATOR_BOARD_RADIUS: float = 0.14
ELEVATOR_BOARD_TIMEOUT_SEC: float = 25.0
ELEVATOR_RIDE_TIMEOUT_SEC: float = 12.0
ELEVATOR_EXIT_DELAY_SEC: float = 2.8
LADDER_APPROACH_TIMEOUT_SEC: float = 10.0
LADDER_LOST_GRACE: int = 4
LADDER_CLIMB_TIMEOUT_SEC: float = 2.2
STATIONARY_STATES: frozenset[str] = frozenset(
    {"MINE_WAIT", "ELEVATOR_WAIT", "ELEVATOR_RIDING", "LADDER_CLIMB"}
)


@dataclass(frozen=True)
class MineAction:
    """Declarative motor/camera/key command emitted by MineStateMachine."""

    kind: Literal["move", "hold", "rotate", "zoom", "press_key", "camera_overview", "none"]
    keys: tuple[str, ...] = ()
    ux: float = 0.0
    uy: float = 0.0
    ms: int = 0
    dir: str = ""
    key: str = ""
    reason: str = ""


class OreTracker:
    """Sticky nearest-ore lock with move/camera dead-reckoning and suppression."""

    ASSOC_RADIUS: float = 0.14

    def __init__(
        self,
        *,
        lost_grace: int = LOST_GRACE,
        blacklist_sec: float = BLACKLIST_SEC,
    ) -> None:
        self.lost_grace: int = max(1, int(lost_grace))
        self.blacklist_sec: float = max(1.0, float(blacklist_sec))
        self.locked: OreCandidate | None = None
        self.track_id: int = 0
        self.first_seen: float = 0.0
        self.last_seen: float = 0.0
        self.lost_frames: int = 0
        self.blacklist: list[tuple[float, float, float]] = []  # (bearing_rad, dist_norm, until_t)
        self._pred_dx: float = 0.0
        self._pred_dy: float = 0.0

    @staticmethod
    def _wrap_angle(rad: float) -> float:
        return math.atan2(math.sin(rad), math.cos(rad))

    @staticmethod
    def _angle_diff(a: float, b: float) -> float:
        return abs(math.atan2(math.sin(a - b), math.cos(a - b)))

    def reset(self) -> None:
        self.locked = None
        self.lost_frames = 0
        self.blacklist.clear()
        self._pred_dx = 0.0
        self._pred_dy = 0.0

    def unlock(self) -> None:
        self.locked = None
        self.lost_frames = 0
        self._pred_dx = 0.0
        self._pred_dy = 0.0

    def _purge_blacklist(self, now: float) -> None:
        self.blacklist = [item for item in self.blacklist if item[2] > now]

    def _is_blacklisted(self, cand: OreCandidate) -> bool:
        if not self.blacklist:
            return False
        bearing = math.atan2(cand.dy_norm, cand.dx_norm)
        for b_rad, b_dist, _until in self.blacklist:
            bx = math.cos(b_rad) * b_dist
            by = math.sin(b_rad) * b_dist
            if math.hypot(cand.dx_norm - bx, cand.dy_norm - by) <= 0.085:
                return True
            if self._angle_diff(bearing, b_rad) <= 0.40 and abs(cand.dist_norm - b_dist) <= max(0.09, 0.40 * b_dist):
                return True
        return False

    def blacklist_locked(self, now: float) -> None:
        if self.locked is not None:
            bearing = math.atan2(self.locked.dy_norm, self.locked.dx_norm)
            self.blacklist.append((bearing, self.locked.dist_norm, now + self.blacklist_sec))
        self.unlock()

    def suppress_spot(self, dx_norm: float, dy_norm: float, now: float, duration_sec: float = MINED_SUPPRESS_SEC) -> None:
        bearing = math.atan2(dy_norm, dx_norm)
        dist = math.hypot(dx_norm, dy_norm)
        self.blacklist.append((bearing, dist, now + max(0.3, float(duration_sec))))

    def on_camera_rotate(self, direction: str, duration_ms: int) -> None:
        if duration_ms <= 0:
            return
        yaw_rad = math.radians(YAW_DEG_PER_MS * float(duration_ms))
        delta = -yaw_rad if str(direction).strip().lower() == "right" else yaw_rad
        if self.locked is not None:
            cos_d, sin_d = math.cos(delta), math.sin(delta)
            self._pred_dx, self._pred_dy = (
                self._pred_dx * cos_d - self._pred_dy * sin_d,
                self._pred_dx * sin_d + self._pred_dy * cos_d,
            )
        if self.blacklist:
            self.blacklist = [
                (self._wrap_angle(b_rad + delta), b_dist, until_t)
                for b_rad, b_dist, until_t in self.blacklist
            ]

    def on_move(self, ux: float, uy: float, duration_ms: int) -> None:
        if duration_ms <= 0:
            return
        step_norm = (float(duration_ms) * CELLS_PER_MS) / float(ObstacleMap.GRID_H)
        if self.locked is not None:
            self._pred_dx -= ux * step_norm
            self._pred_dy -= uy * step_norm
        if self.blacklist:
            updated: list[tuple[float, float, float]] = []
            for b_rad, b_dist, until_t in self.blacklist:
                bx = math.cos(b_rad) * b_dist - ux * step_norm
                by = math.sin(b_rad) * b_dist - uy * step_norm
                updated.append((math.atan2(by, bx), math.hypot(bx, by), until_t))
            self.blacklist = updated

    def _acquire(self, cand: OreCandidate, now: float) -> OreCandidate:
        self.track_id += 1
        self.locked = cand
        self.first_seen = now
        self.last_seen = now
        self.lost_frames = 0
        self._pred_dx = cand.dx_norm
        self._pred_dy = cand.dy_norm
        return cand

    def select(self, candidates: list[OreCandidate], now: float) -> OreCandidate | None:
        """Maintain lock on current ore or acquire the nearest valid ore."""
        self._purge_blacklist(now)
        valid = [c for c in candidates if not self._is_blacklisted(c)]

        if self.locked is not None:
            best_match: OreCandidate | None = None
            best_d = self.ASSOC_RADIUS
            for c in valid:
                d = math.hypot(c.dx_norm - self._pred_dx, c.dy_norm - self._pred_dy)
                if d <= best_d:
                    best_d = d
                    best_match = c

            if best_match is not None:
                nearest = min(valid, key=lambda c: c.dist_norm)
                if nearest is not best_match and nearest.dist_norm < best_match.dist_norm * 0.65:
                    return self._acquire(nearest, now)
                self.locked = best_match
                self.last_seen = now
                self.lost_frames = 0
                self._pred_dx = best_match.dx_norm
                self._pred_dy = best_match.dy_norm
                return best_match

            self.lost_frames += 1
            if self.lost_frames < self.lost_grace:
                return self.locked
            self.unlock()

        if not valid:
            return None
        return self._acquire(min(valid, key=lambda c: c.dist_norm), now)


class MineStateMachine:
    """Decision state machine for Auto Mine, Auto Elevator, and Depths Ladders."""

    def __init__(
        self,
        *,
        mine_wait_sec: float = MINE_WAIT_SEC,
        early_leave_on_break: bool = False,
        mine_radius: float = MINE_RADIUS,
        approach_ms_per_unit: float = APPROACH_MS_PER_UNIT,
        base_step_ms: int = 320,
        smart_camera: bool = True,
        lost_grace: int = LOST_GRACE,
        blacklist_sec: float = BLACKLIST_SEC,
        auto_elevator: bool = True,
        elevator_lead_min: float = 5.0,
        elevator_skip_surface_mining: bool = False,
        auto_ladder: bool = True,
    ) -> None:
        self.mine_wait_sec: float = max(0.0, float(mine_wait_sec))
        self.early_leave_on_break: bool = bool(early_leave_on_break)
        self.mine_radius: float = max(0.05, min(0.25, float(mine_radius)))
        self.approach_ms_per_unit: float = float(approach_ms_per_unit)
        self.base_step_ms: int = max(120, min(2000, int(base_step_ms)))
        self.smart_camera: bool = bool(smart_camera)
        self.auto_elevator: bool = bool(auto_elevator)
        self.elevator_lead_sec: float = max(30.0, min(900.0, float(elevator_lead_min) * 60.0))
        self.elevator_skip_surface_mining: bool = bool(elevator_skip_surface_mining)
        self.auto_ladder: bool = bool(auto_ladder)

        self.tracker = OreTracker(lost_grace=lost_grace, blacklist_sec=blacklist_sec)
        self.state: str = "SEARCH"
        self.state_entered_t: float = 0.0
        self.miss_scans: int = 0
        self.sweep_dir: str = "right"
        self.est_x: float = 0.0
        self.est_y: float = 0.0
        self.last_dir_idx: int | None = None

        # Ore approach & mining wait state
        self._approach_pulses: int = 0
        self._approach_anchor_dist: float | None = None
        self._approach_stalled_once: bool = False
        self._detour_count: int = 0
        self._detour_sign: float = 1.0
        self._last_approach_rot_t: float = -1e9
        self._last_approach_target: OreCandidate | None = None
        self.need_wall_stuck_check: bool = False
        self._mine_start_t: float = 0.0
        self._mine_target: OreCandidate | None = None
        self._mine_absent_frames: int = 0

        # Auto Elevator & Ladder state
        self.current_depth: int = 0
        self._hud_in_streak: int = 0
        self._hud_lead_streak: int = 0
        self._hud_open_streak: int = 0
        self._hud_depth_streak: int = 0
        self._hud_surface_streak: int = 0
        self._last_elevator: ElevatorTarget | None = None
        self._last_elevator_seen_t: float = -1e9
        self._elevator_miss_scans: int = 0
        self._elevator_skip_until: float = -1e9
        self._board_started_t: float = 0.0
        self._board_press_attempts: int = 0
        self._ride_saw_dark: bool = False
        self._ride_depth_seen_t: float | None = None

        self._ladder_confirm_hits: int = 0
        self._ladder_confirm_pos: tuple[float, float] | None = None
        self._ladder_target: LadderCandidate | None = None
        self._ladder_pred_dx: float = 0.0
        self._ladder_pred_dy: float = 0.0
        self._ladder_lost_frames: int = 0
        self._ladder_cooldown_until: float = -1e9
        self._ladder_blacklist: list[tuple[float, float, float]] = []
        self._climb_saw_dark: bool = False
        self._climb_start_depth: int = 0
        self._climb_press_attempts: int = 0

        # Session stats & diagnostics
        self.ores_mined: int = 0
        self.elevators_ridden: int = 0
        self.ladders_climbed: int = 0
        self.last_candidates: list[OreCandidate] = []
        self.last_hud: ElevatorHudState = ElevatorHudState()
        self.last_elevator_det: ElevatorTarget | None = None
        self.last_ladders: list[LadderCandidate] = []
        self.last_prompt: PromptDetection | None = None
        self.last_actions: list[MineAction] = []
        self.last_status_text: str = "Searching"
        self.last_mined_event: bool = False
        self.last_elevator_ride_event: bool = False
        self.last_ladder_event: bool = False
        self.last_surface_return_event: bool = False
        self.last_blacklist_reason: str | None = None
        self._last_step_moved: bool = False

    @property
    def is_stationary_state(self) -> bool:
        return self.state in STATIONARY_STATES

    def update_params(
        self,
        *,
        mine_wait_sec: float | None = None,
        early_leave_on_break: bool | None = None,
        mine_radius: float | None = None,
        base_step_ms: int | None = None,
        smart_camera: bool | None = None,
        auto_elevator: bool | None = None,
        elevator_lead_min: float | None = None,
        elevator_skip_surface_mining: bool | None = None,
        auto_ladder: bool | None = None,
    ) -> None:
        if mine_wait_sec is not None:
            self.mine_wait_sec = max(0.0, min(15.0, float(mine_wait_sec)))
        if early_leave_on_break is not None:
            self.early_leave_on_break = bool(early_leave_on_break)
        if mine_radius is not None:
            self.mine_radius = max(0.05, min(0.25, float(mine_radius)))
        if base_step_ms is not None:
            self.base_step_ms = max(120, min(2000, int(base_step_ms)))
        if smart_camera is not None:
            self.smart_camera = bool(smart_camera)
        if auto_elevator is not None:
            self.auto_elevator = bool(auto_elevator)
        if elevator_lead_min is not None:
            self.elevator_lead_sec = max(30.0, min(900.0, float(elevator_lead_min) * 60.0))
        if elevator_skip_surface_mining is not None:
            self.elevator_skip_surface_mining = bool(elevator_skip_surface_mining)
        if auto_ladder is not None:
            self.auto_ladder = bool(auto_ladder)

    def reset_session(self, now: float = 0.0) -> None:
        """Reset transient tracking state for a new run (keeps cumulative stats)."""
        self.tracker.reset()
        self.state = "SEARCH"
        self.state_entered_t = now
        self.miss_scans = 0
        self.est_x = 0.0
        self.est_y = 0.0
        self.last_dir_idx = None
        self._approach_pulses = 0
        self._approach_anchor_dist = None
        self._approach_stalled_once = False
        self._detour_count = 0
        self._last_approach_rot_t = -1e9
        self._last_approach_target = None
        self._mine_target = None
        self._mine_absent_frames = 0
        self.need_wall_stuck_check = False
        self.current_depth = 0
        self._hud_in_streak = 0
        self._hud_lead_streak = 0
        self._hud_open_streak = 0
        self._hud_depth_streak = 0
        self._hud_surface_streak = 0
        self._last_elevator = None
        self._last_elevator_seen_t = -1e9
        self._elevator_miss_scans = 0
        self._elevator_skip_until = -1e9
        self._board_started_t = 0.0
        self._board_press_attempts = 0
        self._ride_saw_dark = False
        self._ride_depth_seen_t = None
        self._ladder_confirm_hits = 0
        self._ladder_confirm_pos = None
        self._ladder_target = None
        self._ladder_lost_frames = 0
        self._ladder_cooldown_until = -1e9
        self._ladder_blacklist.clear()
        self._climb_saw_dark = False
        self._climb_start_depth = 0
        self._climb_press_attempts = 0
        self.last_hud = ElevatorHudState()
        self.last_elevator_det = None
        self.last_ladders = []
        self.last_prompt = None
        self.last_status_text = "Searching"

    def reset_stats(self) -> None:
        self.ores_mined = 0
        self.elevators_ridden = 0
        self.ladders_climbed = 0

    def notify_camera_rotate(self, direction: str, duration_ms: int) -> None:
        self.tracker.on_camera_rotate(direction, duration_ms)
        if self._ladder_target is not None and duration_ms > 0:
            yaw_rad = math.radians(YAW_DEG_PER_MS * float(duration_ms))
            delta = -yaw_rad if str(direction).strip().lower() == "right" else yaw_rad
            cos_d, sin_d = math.cos(delta), math.sin(delta)
            self._ladder_pred_dx, self._ladder_pred_dy = (
                self._ladder_pred_dx * cos_d - self._ladder_pred_dy * sin_d,
                self._ladder_pred_dx * sin_d + self._ladder_pred_dy * cos_d,
            )

    def notify_move(self, ux: float, uy: float, duration_ms: int) -> None:
        self.tracker.on_move(ux, uy, duration_ms)
        self.est_x += ux * duration_ms
        self.est_y += uy * duration_ms
        self._last_step_moved = duration_ms > 0
        if self._ladder_target is not None and duration_ms > 0:
            step_norm = (float(duration_ms) * CELLS_PER_MS) / float(ObstacleMap.GRID_H)
            self._ladder_pred_dx -= ux * step_norm
            self._ladder_pred_dy -= uy * step_norm

    def _set_state(self, new_state: str, now: float) -> None:
        if self.state != new_state:
            self.state = new_state
            self.state_entered_t = now

    # ------------------------------------------------------------------
    # HUD Debouncing & Mode Tracking
    # ------------------------------------------------------------------

    def _observe_hud(self, hud: ElevatorHudState, now: float) -> None:
        self.last_hud = hud
        if hud.mode == "elevator_in":
            self._hud_in_streak += 1
        elif hud.mode != "unknown":
            self._hud_in_streak = 0

        if hud.mode == "elevator_in" and hud.remaining_sec is not None and hud.remaining_sec <= self.elevator_lead_sec:
            self._hud_lead_streak += 1
        elif hud.mode != "unknown":
            self._hud_lead_streak = 0

        if hud.mode == "elevator_open":
            self._hud_open_streak += 1
        elif hud.mode != "unknown":
            self._hud_open_streak = 0

        if hud.mode == "depth":
            self._hud_depth_streak += 1
            if self._hud_depth_streak >= 2:
                self.current_depth = max(1, hud.depth or self.current_depth or 1)
            self._hud_surface_streak = 0
        elif hud.mode == "elevator_in" and (
            hud.remaining_sec is None or hud.remaining_sec > self.elevator_lead_sec
        ):
            self._hud_depth_streak = 0
            self._hud_surface_streak += 1
            if self.current_depth > 0 and self._hud_surface_streak >= 2:
                self.current_depth = 0
                self.tracker.reset()
                self._ladder_blacklist.clear()
                self._ladder_target = None
                self.last_surface_return_event = True
        elif hud.mode == "elevator_open":
            self._hud_depth_streak = 0
            self._hud_surface_streak = 0

    def _should_seek_elevator(self, hud: ElevatorHudState, now: float) -> bool:
        if not self.auto_elevator or self.current_depth > 0 or now < self._elevator_skip_until:
            return False
        if self._hud_open_streak >= 2:
            return True
        if self.elevator_skip_surface_mining and self._hud_in_streak >= 2:
            return True
        if self._hud_lead_streak >= 2:
            return True
        return False

    def _is_elevator_open_confirmed(self, hud: ElevatorHudState) -> bool:
        if hud.mode != "elevator_open":
            return False
        if self._hud_open_streak >= 2:
            return True
        return self.state == "ELEVATOR_WAIT"

    # ------------------------------------------------------------------
    # Auto Elevator State Handlers
    # ------------------------------------------------------------------

    def _enter_elevator_find(self, now: float) -> None:
        self.tracker.unlock()
        self._mine_target = None
        self._elevator_miss_scans = 0
        self._board_press_attempts = 0
        self._set_state("ELEVATOR_FIND", now)

    def _enter_elevator_board(self, now: float) -> None:
        if self.state != "ELEVATOR_BOARD":
            self._board_started_t = now
            self._board_press_attempts = 0
        self._set_state("ELEVATOR_BOARD", now)

    def _step_elevator_find(
        self,
        frame: Image.Image,
        hud: ElevatorHudState,
        elevator: ElevatorTarget | None,
        now: float,
    ) -> list[MineAction]:
        if not self.auto_elevator:
            self._set_state("SEARCH", now)
            self.last_status_text = "Searching"
            return [MineAction("hold", reason="auto_elevator_disabled")]
        if self._hud_depth_streak >= 2:
            self._set_state("SEARCH", now)
            self.last_status_text = f"Depth {self.current_depth} mining"
            return [MineAction("hold", reason="already_in_depth")]
        if (
            not self.elevator_skip_surface_mining
            and hud.mode == "elevator_in"
            and hud.remaining_sec is not None
            and hud.remaining_sec > self.elevator_lead_sec + 45.0
        ):
            self._set_state("SEARCH", now)
            self.last_status_text = "Searching"
            return [MineAction("hold", reason="elevator_cycle_reset")]

        if elevator is not None:
            self._last_elevator = elevator
            self._last_elevator_seen_t = now
            self._elevator_miss_scans = 0
            if elevator.dist_norm <= ELEVATOR_WAIT_RADIUS:
                if self._is_elevator_open_confirmed(hud):
                    self._enter_elevator_board(now)
                    return self._step_elevator_board(hud, elevator, self.last_prompt, False, now)
                self._set_state("ELEVATOR_WAIT", now)
                t_txt = f" ({hud.raw_timer})" if hud.raw_timer else ""
                loc_txt = "FLINT/Elevator" if elevator.source == "flint_landmark" else "Elevator"
                self.last_status_text = f"Wait at {loc_txt}{t_txt}"
                return [MineAction("hold", reason="arrived_at_elevator")]

            if (
                self.smart_camera
                and (elevator.entry_cx < 0.25 or elevator.entry_cx > 0.75)
                and (now - self._last_approach_rot_t) >= 0.75
            ):
                self._last_approach_rot_t = now
                rot_dir = "left" if elevator.entry_cx < 0.50 else "right"
                self.last_status_text = f"Centering Elevator ({rot_dir})"
                return [MineAction("rotate", dir=rot_dir, ms=240, reason="center_elevator")]

            keys, ux, uy = vector_to_wasd(elevator.dx_norm, elevator.dy_norm)
            dur = int(round(max(120.0, min(float(self.base_step_ms), elevator.dist_norm * 1400.0))))
            t_txt = f" ({hud.raw_timer})" if hud.raw_timer else ""
            loc_txt = "near FLINT" if elevator.source == "flint_landmark" else "Elevator"
            self.last_status_text = f"Go to {loc_txt}{t_txt}"
            return [MineAction("move", keys=keys, ux=ux, uy=uy, ms=dur, reason="approach_elevator")]

        # Not visible yet: sweep camera 360°, then roam Old Cave to locate Elevator
        self._elevator_miss_scans += 1
        t_txt = f" ({hud.raw_timer})" if hud.raw_timer else ""
        if self.smart_camera and self._elevator_miss_scans <= 5:
            _, open_dir = MonsterDetector.analyze_view_occlusion(frame)
            if self._elevator_miss_scans == 1:
                self.sweep_dir = open_dir
            self.last_status_text = f"Finding Elevator{t_txt}"
            acts = [MineAction("rotate", dir=self.sweep_dir, ms=420, reason="find_elevator_sweep")]
            if self._elevator_miss_scans in (2, 4):
                acts.append(MineAction("zoom", dir="out", ms=200, reason="find_elevator_zoom"))
            return acts

        self._elevator_miss_scans = 0
        roam_ms = min(2000, int(round(self.base_step_ms * 1.25)))
        dir_idx, keys, ux, uy, dur_ms = pick_patrol_step(self.est_x, self.est_y, roam_ms, self.last_dir_idx)
        self.last_dir_idx = dir_idx
        self.last_status_text = f"Finding Elevator{t_txt}"
        return [MineAction("move", keys=keys, ux=ux, uy=uy, ms=dur_ms, reason="find_elevator_roam")]

    def _step_elevator_wait(
        self,
        hud: ElevatorHudState,
        elevator: ElevatorTarget | None,
        prompt: PromptDetection | None,
        screen_dark: bool,
        now: float,
    ) -> list[MineAction]:
        if not self.auto_elevator:
            self._set_state("SEARCH", now)
            self.last_status_text = "Searching"
            return [MineAction("hold", reason="auto_elevator_disabled")]
        if elevator is not None:
            self._last_elevator = elevator
            self._last_elevator_seen_t = now
        if self._hud_depth_streak >= 2:
            self._set_state("SEARCH", now)
            self.last_status_text = f"Depth {self.current_depth} mining"
            return [MineAction("hold", reason="entered_depth")]
        if self._is_elevator_open_confirmed(hud):
            self._enter_elevator_board(now)
            return self._step_elevator_board(hud, elevator, prompt, screen_dark, now)
        if (
            not self.elevator_skip_surface_mining
            and hud.mode == "elevator_in"
            and hud.remaining_sec is not None
            and hud.remaining_sec > self.elevator_lead_sec + 45.0
        ):
            self._set_state("SEARCH", now)
            self.last_status_text = "Searching"
            return [MineAction("hold", reason="elevator_cycle_reset")]

        t_txt = f" ({hud.raw_timer})" if hud.raw_timer else ""
        self.last_status_text = f"Wait at Elevator{t_txt}"
        return [MineAction("hold", reason="wait_elevator")]

    def _step_elevator_board(
        self,
        hud: ElevatorHudState,
        elevator: ElevatorTarget | None,
        prompt: PromptDetection | None,
        screen_dark: bool,
        now: float,
    ) -> list[MineAction]:
        if not self.auto_elevator:
            self._set_state("SEARCH", now)
            return [MineAction("hold", reason="auto_elevator_disabled")]
        if screen_dark or self._hud_depth_streak >= 2:
            self._ride_saw_dark = screen_dark
            self._ride_depth_seen_t = now if self._hud_depth_streak >= 2 else None
            self._set_state("ELEVATOR_RIDING", now)
            self.last_status_text = "Riding Elevator..."
            return [MineAction("hold", reason="elevator_descending")]
        if hud.mode == "elevator_in" and hud.remaining_sec is not None and hud.remaining_sec > 30:
            if self.elevator_skip_surface_mining:
                if (now - self._last_elevator_seen_t) <= 6.0:
                    self._set_state("ELEVATOR_WAIT", now)
                    t_txt = f" ({hud.raw_timer})" if hud.raw_timer else ""
                    self.last_status_text = f"Wait at Elevator{t_txt}"
                    return [MineAction("hold", reason="elevator_closed_wait")]
                self._enter_elevator_find(now)
                return [MineAction("hold", reason="elevator_closed_find")]
            self._set_state("SEARCH", now)
            self.last_status_text = "Searching"
            return [MineAction("hold", reason="elevator_closed")]
        if (now - self._board_started_t) >= ELEVATOR_BOARD_TIMEOUT_SEC:
            # Elevator likely still locked (needs 750 Candy Canes) or unreachable
            self._elevator_skip_until = now + 360.0
            self._set_state("SEARCH", now)
            self.last_status_text = "Elevator skipped"
            return [MineAction("hold", reason="elevator_board_timeout")]

        # If [E] Elevator / Ride Down prompt is visible -> press E!
        if prompt is not None and prompt.kind == "interact_down":
            self._board_press_attempts += 1
            self._ride_saw_dark = False
            self._ride_depth_seen_t = None
            self._set_state("ELEVATOR_RIDING", now)
            self.last_status_text = "Boarding Elevator [E]"
            return [
                MineAction("hold", reason="board_prompt"),
                MineAction("press_key", key="e", ms=100, reason="board_elevator"),
            ]

        if elevator is not None:
            self._last_elevator = elevator
            self._last_elevator_seen_t = now
            if elevator.source == "flint_landmark":
                # Standing near FLINT while ELEVATOR sign is clipped off-screen:
                # move closer if still far, else step slightly left-forward / rotate to face Elevator gate
                if elevator.dist_norm > 0.22:
                    keys, ux, uy = vector_to_wasd(elevator.dx_norm, elevator.dy_norm)
                    dur = int(round(max(120.0, min(float(self.base_step_ms), elevator.dist_norm * 1300.0))))
                    self.last_status_text = "Approaching Elevator (via FLINT)"
                    return [MineAction("move", keys=keys, ux=ux, uy=uy, ms=dur, reason="enter_elevator_via_flint")]
                self.last_status_text = "Locating Elevator gate"
                if self.smart_camera and (now - self._last_approach_rot_t) >= 1.2:
                    self._last_approach_rot_t = now
                    return [MineAction("rotate", dir="right", ms=320, reason="find_gate_from_flint")]
                return [MineAction("move", keys=("W", "A"), ux=-0.707, uy=-0.707, ms=220, reason="step_to_gate")]

            if elevator.dist_norm <= ELEVATOR_BOARD_RADIUS and prompt is not None and prompt.kind != "talk":
                self._board_press_attempts += 1
                self._ride_saw_dark = False
                self._ride_depth_seen_t = None
                self._set_state("ELEVATOR_RIDING", now)
                self.last_status_text = "Boarding Elevator [E]"
                return [
                    MineAction("hold", reason="board_near"),
                    MineAction("press_key", key="e", ms=100, reason="board_elevator"),
                ]
            keys, ux, uy = vector_to_wasd(elevator.dx_norm, elevator.dy_norm)
            dur = int(round(max(110.0, min(float(self.base_step_ms), elevator.dist_norm * 1300.0))))
            self.last_status_text = "Entering Elevator"
            return [MineAction("move", keys=keys, ux=ux, uy=uy, ms=dur, reason="enter_elevator")]

        if (now - self._last_elevator_seen_t) <= 2.5:
            self.last_status_text = "Entering Elevator"
            return [MineAction("move", keys=("W",), ux=0.0, uy=-1.0, ms=200, reason="nudge_elevator")]

        self._enter_elevator_find(now)
        self.last_status_text = "Finding Elevator (OPEN)"
        return [MineAction("hold", reason="relocate_elevator")]

    def _step_elevator_riding(
        self,
        hud: ElevatorHudState,
        screen_dark: bool,
        now: float,
    ) -> list[MineAction]:
        if screen_dark:
            self._ride_saw_dark = True
        if hud.mode == "depth":
            if self._ride_depth_seen_t is None:
                self._ride_depth_seen_t = now
            self.current_depth = max(1, hud.depth or self.current_depth or 1)
            if (now - self._ride_depth_seen_t) >= ELEVATOR_EXIT_DELAY_SEC:
                self.elevators_ridden += 1
                self.last_elevator_ride_event = True
                self.tracker.reset()
                self._ladder_blacklist.clear()
                self._ladder_cooldown_until = now + 4.0
                self._set_state("SEARCH", now)
                self.miss_scans = 0
                self.last_status_text = f"Depth {self.current_depth} mining"
                acts: list[MineAction] = [
                    MineAction("move", keys=("S",), ux=0.0, uy=1.0, ms=480, reason="exit_elevator")
                ]
                if self.smart_camera:
                    acts.append(MineAction("camera_overview", reason="depth_camera_reset"))
                return acts
            self.last_status_text = f"Arriving Depth {self.current_depth}..."
            return [MineAction("hold", reason="wait_gates_open")]

        elapsed = now - self.state_entered_t
        if not self._ride_saw_dark and self._ride_depth_seen_t is None and elapsed >= 2.2:
            if hud.mode == "elevator_open" and self._board_press_attempts < 4:
                self._set_state("ELEVATOR_BOARD", now)
                self.last_status_text = "Retrying Elevator"
                return [MineAction("hold", reason="retry_board")]
            if elapsed >= ELEVATOR_RIDE_TIMEOUT_SEC:
                self._set_state("SEARCH", now)
                self.last_status_text = "Searching"
                return [MineAction("hold", reason="ride_timeout")]

        if elapsed >= ELEVATOR_RIDE_TIMEOUT_SEC + 4.0:
            self._set_state("SEARCH", now)
            self.last_status_text = "Searching"
            return [MineAction("hold", reason="ride_hard_timeout")]

        self.last_status_text = "Riding Elevator..."
        return [MineAction("hold", reason="elevator_riding")]

    # ------------------------------------------------------------------
    # Depths Hidden Ladder Handlers
    # ------------------------------------------------------------------

    def _is_ladder_blacklisted(self, cand: LadderCandidate, now: float) -> bool:
        self._ladder_blacklist = [b for b in self._ladder_blacklist if b[2] > now]
        for bx, by, _ in self._ladder_blacklist:
            if math.hypot(cand.dx_norm - bx, cand.dy_norm - by) <= 0.12:
                return True
        return False

    def _maybe_trigger_ladder(
        self,
        hud: ElevatorHudState,
        elevator: ElevatorTarget | None,
        ladders: list[LadderCandidate],
        prompt: PromptDetection | None,
        now: float,
    ) -> list[MineAction] | None:
        if not self.auto_ladder or now < self._ladder_cooldown_until:
            return None
        in_depths = self.current_depth > 0 or hud.mode == "depth"
        if not in_depths:
            self._ladder_confirm_hits = 0
            return None

        # 1. Immediate [E] Ladder / Climb Down prompt right under/beside the player
        if prompt is not None and prompt.kind == "interact_down" and elevator is None:
            self._climb_saw_dark = False
            self._climb_start_depth = self.current_depth
            self._climb_press_attempts = 1
            self.tracker.unlock()
            self._mine_target = None
            self._set_state("LADDER_CLIMB", now)
            self.last_status_text = "Climbing Ladder [E]"
            return [
                MineAction("hold", reason="ladder_prompt_here"),
                MineAction("press_key", key="e", ms=100, reason="climb_ladder"),
            ]

        # 2. Visible Ladder well + vertical light beam (confirmed over 2 frames)
        valid = [c for c in ladders if not self._is_ladder_blacklisted(c, now)]
        if not valid:
            self._ladder_confirm_hits = 0
            self._ladder_confirm_pos = None
            return None

        best = valid[0]
        if (
            self._ladder_confirm_pos is not None
            and math.hypot(best.cx - self._ladder_confirm_pos[0], best.cy - self._ladder_confirm_pos[1]) <= 0.08
        ):
            self._ladder_confirm_hits += 1
        else:
            self._ladder_confirm_hits = 1
        self._ladder_confirm_pos = (best.cx, best.cy)

        if self._ladder_confirm_hits >= 2:
            self._ladder_confirm_hits = 0
            self._ladder_target = best
            self._ladder_pred_dx = best.dx_norm
            self._ladder_pred_dy = best.dy_norm
            self._ladder_lost_frames = 0
            self.tracker.unlock()
            self._mine_target = None
            self._set_state("LADDER_APPROACH", now)
            return self._step_ladder_approach(hud, elevator, valid, prompt, False, now)
        return None

    def _step_ladder_approach(
        self,
        hud: ElevatorHudState,
        elevator: ElevatorTarget | None,
        ladders: list[LadderCandidate],
        prompt: PromptDetection | None,
        screen_dark: bool,
        now: float,
    ) -> list[MineAction]:
        if screen_dark:
            self._climb_saw_dark = True
            self._climb_start_depth = self.current_depth
            self._set_state("LADDER_CLIMB", now)
            self.last_status_text = "Climbing Ladder..."
            return [MineAction("hold", reason="ladder_fade")]
        if self.current_depth == 0 and hud.mode == "elevator_in":
            self._ladder_target = None
            self._set_state("SEARCH", now)
            return [MineAction("hold", reason="returned_surface")]
        if (now - self.state_entered_t) >= LADDER_APPROACH_TIMEOUT_SEC:
            if self._ladder_target is not None:
                self._ladder_blacklist.append((self._ladder_pred_dx, self._ladder_pred_dy, now + 25.0))
            self._ladder_target = None
            self._set_state("SEARCH", now)
            self.last_status_text = "Searching"
            return [MineAction("hold", reason="ladder_timeout")]

        # Never press E on Flint (talk) or Elevator (return_surface)
        if prompt is not None and prompt.kind == "interact_down" and elevator is None:
            self._climb_saw_dark = False
            self._climb_start_depth = self.current_depth
            self._climb_press_attempts = 1
            self._ladder_target = None
            self._set_state("LADDER_CLIMB", now)
            self.last_status_text = "Climbing Ladder [E]"
            return [
                MineAction("hold", reason="ladder_prompt"),
                MineAction("press_key", key="e", ms=100, reason="climb_ladder"),
            ]

        # Match visible ladder to locked prediction
        matched: LadderCandidate | None = None
        if ladders:
            matched = min(
                ladders,
                key=lambda c: math.hypot(c.dx_norm - self._ladder_pred_dx, c.dy_norm - self._ladder_pred_dy),
            )
            if math.hypot(matched.dx_norm - self._ladder_pred_dx, matched.dy_norm - self._ladder_pred_dy) <= 0.24:
                self._ladder_target = matched
                self._ladder_pred_dx = matched.dx_norm
                self._ladder_pred_dy = matched.dy_norm
                self._ladder_lost_frames = 0
            else:
                matched = None

        if matched is None:
            self._ladder_lost_frames += 1
            if self._ladder_lost_frames > LADDER_LOST_GRACE:
                self._ladder_target = None
                self._set_state("SEARCH", now)
                self.last_status_text = "Searching"
                return [MineAction("hold", reason="ladder_lost")]

        dist = math.hypot(self._ladder_pred_dx, self._ladder_pred_dy)
        if dist <= 0.08:
            # Right on top of ladder hole: pause briefly to let [E] Climb Down prompt register
            self.last_status_text = "At Ladder..."
            return [MineAction("hold", reason="wait_ladder_prompt")]

        keys, ux, uy = vector_to_wasd(self._ladder_pred_dx, self._ladder_pred_dy)
        dur = int(round(max(100.0, min(float(self.base_step_ms), dist * 1650.0))))
        self.last_status_text = f"Ladder ({dist:.2f})"
        return [MineAction("move", keys=keys, ux=ux, uy=uy, ms=dur, reason="approach_ladder")]

    def _step_ladder_climb(
        self,
        hud: ElevatorHudState,
        prompt: PromptDetection | None,
        screen_dark: bool,
        now: float,
    ) -> list[MineAction]:
        if screen_dark:
            self._climb_saw_dark = True
        elapsed = now - self.state_entered_t
        depth_increased = hud.mode == "depth" and hud.depth is not None and hud.depth > self._climb_start_depth

        if depth_increased or (self._climb_saw_dark and not screen_dark) or elapsed >= LADDER_CLIMB_TIMEOUT_SEC:
            if depth_increased or self._climb_saw_dark or (prompt is None or prompt.kind != "interact_down"):
                self.ladders_climbed += 1
                self.last_ladder_event = True
                if hud.depth is not None:
                    self.current_depth = max(self.current_depth, hud.depth)
                else:
                    self.current_depth = max(2, self._climb_start_depth + 1)
            self.tracker.reset()
            self._ladder_blacklist.clear()
            self._ladder_cooldown_until = now + 2.5
            self._set_state("SEARCH", now)
            self.miss_scans = 0
            self.last_status_text = f"Depth {self.current_depth} mining"
            return [MineAction("hold", reason="ladder_done")]

        # Single retry if [E] Climb Down prompt is still on screen after 0.9s without fading
        if not self._climb_saw_dark and elapsed >= 0.9 and self._climb_press_attempts < 2:
            if prompt is not None and prompt.kind == "interact_down":
                self._climb_press_attempts += 1
                self.last_status_text = "Climbing Ladder [E]"
                return [MineAction("press_key", key="e", ms=100, reason="climb_ladder_retry")]

        self.last_status_text = "Climbing Ladder..."
        return [MineAction("hold", reason="ladder_climb")]

    # ------------------------------------------------------------------
    # Standard Ore Mining Handlers
    # ------------------------------------------------------------------

    def _enter_approach(self, tgt: OreCandidate, now: float) -> None:
        self._set_state("APPROACH", now)
        self._approach_pulses = 0
        self._approach_anchor_dist = tgt.dist_norm
        self._approach_stalled_once = False
        self._detour_count = 0
        self._last_approach_target = tgt
        self.need_wall_stuck_check = False

    def _enter_mine_wait(self, tgt: OreCandidate | None, now: float) -> list[MineAction]:
        self._set_state("MINE_WAIT", now)
        self._mine_start_t = now
        self._mine_target = tgt
        self._mine_absent_frames = 0
        if self.mine_wait_sec <= 0.0:
            return self._finish_mine_wait(now, self.last_candidates)
        self.last_status_text = f"Mining (0.0s / {self.mine_wait_sec:.1f}s)"
        return [MineAction("hold", reason="enter_mine_wait")]

    def _finish_mine_wait(self, now: float, candidates: list[OreCandidate]) -> list[MineAction]:
        self.ores_mined += 1
        self.last_mined_event = True
        spot = self._mine_target or self.tracker.locked
        self.tracker.unlock()
        if spot is not None:
            self.tracker.suppress_spot(spot.dx_norm, spot.dy_norm, now, duration_sec=MINED_SUPPRESS_SEC)
        self._mine_target = None
        self._mine_absent_frames = 0

        nxt = self.tracker.select(candidates, now)
        if nxt is not None:
            self.miss_scans = 0
            if nxt.dist_norm <= self.mine_radius:
                return self._enter_mine_wait(nxt, now)
            self._enter_approach(nxt, now)
            return self._emit_approach_step(nxt, cam_moved=False, now=now)

        self._set_state("SEARCH", now)
        self.miss_scans = 0
        self.last_status_text = "Searching"
        return [MineAction("hold", reason="mine_done_search")]

    def _blacklist_and_search(self, reason: str, now: float) -> list[MineAction]:
        self.last_blacklist_reason = reason
        self.tracker.blacklist_locked(now)
        self._last_approach_target = None
        self._set_state("SEARCH", now)
        self.last_status_text = "Searching"
        return [MineAction("hold", reason=f"blacklist:{reason}")]

    def _pick_detour_dir(self, ux: float, uy: float) -> tuple[tuple[str, ...], float, float]:
        ang = math.atan2(uy, ux) + self._detour_sign * (math.pi / 4.0)
        self._detour_sign = -self._detour_sign
        k = ObstacleMap.direction_index(math.cos(ang), math.sin(ang))
        keys, kux, kuy = DIRECTIONS_8[k]
        return keys, kux, kuy

    def _emit_approach_step(self, tgt: OreCandidate, *, cam_moved: bool, now: float) -> list[MineAction]:
        self._last_approach_target = tgt
        if tgt.dist_norm <= self.mine_radius:
            return self._enter_mine_wait(tgt, now)

        if (
            self.smart_camera
            and tgt.dist_norm >= 2.0 * self.mine_radius
            and (tgt.cx < 0.28 or tgt.cx > 0.72)
            and (now - self._last_approach_rot_t) >= 0.65
        ):
            self._last_approach_rot_t = now
            rot_dir = "left" if tgt.cx < 0.50 else "right"
            rot_ms = int(round(max(180.0, min(300.0, abs(tgt.cx - 0.50) * 600.0))))
            self.last_status_text = f"Centering ore ({rot_dir})"
            return [MineAction("rotate", dir=rot_dir, ms=rot_ms, reason="center_ore")]

        if not cam_moved:
            self._approach_pulses += 1
            if self._approach_anchor_dist is None:
                self._approach_anchor_dist = tgt.dist_norm
            elif self._approach_pulses >= 4:
                improved = tgt.dist_norm <= self._approach_anchor_dist * 0.90
                self._approach_pulses = 0
                self._approach_anchor_dist = tgt.dist_norm
                if not improved:
                    if self._detour_count < 2:
                        self._detour_count += 1
                        _, ux, uy = vector_to_wasd(tgt.dx_norm, tgt.dy_norm)
                        d_keys, dux, duy = self._pick_detour_dir(ux, uy)
                        dur_ms = max(140, min(self.base_step_ms, int(round(self.base_step_ms * 0.80))))
                        self.last_status_text = f"Detour ({tgt.dist_norm:.2f})"
                        return [MineAction("move", keys=d_keys, ux=dux, uy=duy, ms=dur_ms, reason="detour")]
                    if not self._approach_stalled_once:
                        self._approach_stalled_once = True
                        self.need_wall_stuck_check = True
                    else:
                        return self._blacklist_and_search("ore unreachable", now)
                else:
                    self._approach_stalled_once = False
                    self._detour_count = 0

        keys, ux, uy = vector_to_wasd(tgt.dx_norm, tgt.dy_norm)
        raw_ms = tgt.dist_norm * self.approach_ms_per_unit
        if tgt.dist_norm < 2.0 * self.mine_radius:
            raw_ms *= 0.55
        ms = int(round(max(float(MIN_APPROACH_PULSE_MS), min(float(self.base_step_ms), raw_ms))))
        self.last_status_text = f"Approach ({tgt.dist_norm:.2f})"
        return [MineAction("move", keys=keys, ux=ux, uy=uy, ms=ms, reason="approach")]

    def _plan_search_miss(self, frame: Image.Image) -> list[MineAction]:
        if self.smart_camera:
            blocked, open_dir = MonsterDetector.analyze_view_occlusion(frame)
            if blocked:
                self.sweep_dir = open_dir
                self.last_status_text = f"Smart Cam ({open_dir})"
                return [
                    MineAction("rotate", dir=open_dir, ms=400, reason="view_blocked"),
                    MineAction("zoom", dir="out", ms=220, reason="view_blocked"),
                ]
            if self.miss_scans == 1:
                self.sweep_dir = open_dir
                self.last_status_text = f"Scanning ({open_dir})"
                return [MineAction("rotate", dir=open_dir, ms=360, reason="scan_sweep_1")]
            if self.miss_scans == 2:
                self.last_status_text = f"Scanning ({self.sweep_dir})"
                return [
                    MineAction("rotate", dir=self.sweep_dir, ms=360, reason="scan_sweep_2"),
                    MineAction("zoom", dir="out", ms=180, reason="scan_sweep_2"),
                ]
            if self.miss_scans == 3:
                self.last_status_text = f"Scanning ({self.sweep_dir})"
                return [MineAction("rotate", dir=self.sweep_dir, ms=360, reason="scan_sweep_3")]

        roam_threshold = 4 if self.smart_camera else 2
        if self.miss_scans >= roam_threshold:
            self.miss_scans = 0
            dir_idx, keys, ux, uy, dur_ms = pick_patrol_step(
                self.est_x, self.est_y, self.base_step_ms, self.last_dir_idx
            )
            self.last_dir_idx = dir_idx
            self.last_status_text = f"Roam {'+'.join(keys)}"
            return [MineAction("move", keys=keys, ux=ux, uy=uy, ms=dur_ms, reason="roam")]

        self.last_status_text = "Searching"
        return [MineAction("none", reason="search_wait")]

    # ------------------------------------------------------------------
    # Main Step Dispatcher
    # ------------------------------------------------------------------

    def step(
        self,
        frame: Image.Image,
        candidates: list[OreCandidate],
        cam_moved: bool,
        now: float,
        *,
        hud_state: ElevatorHudState | None = None,
        elevator: ElevatorTarget | None = None,
        ladders: list[LadderCandidate] | None = None,
        prompt: PromptDetection | None = None,
        screen_dark: bool = False,
    ) -> list[MineAction]:
        """Advance mining/elevator state machine by one tick and return actions."""
        hud = hud_state if hud_state is not None else ElevatorHudState()
        ladder_list = list(ladders) if ladders else []
        self.last_candidates = list(candidates)
        self.last_elevator_det = elevator
        self.last_ladders = ladder_list
        self.last_prompt = prompt
        self.last_mined_event = False
        self.last_elevator_ride_event = False
        self.last_ladder_event = False
        self.last_surface_return_event = False
        self.last_blacklist_reason = None
        self.need_wall_stuck_check = False

        self._observe_hud(hud, now)

        # Dedicated Elevator & Ladder states
        if self.state == "ELEVATOR_FIND":
            return self._finish_step(self._step_elevator_find(frame, hud, elevator, now))
        if self.state == "ELEVATOR_WAIT":
            return self._finish_step(self._step_elevator_wait(hud, elevator, prompt, screen_dark, now))
        if self.state == "ELEVATOR_BOARD":
            return self._finish_step(self._step_elevator_board(hud, elevator, prompt, screen_dark, now))
        if self.state == "ELEVATOR_RIDING":
            return self._finish_step(self._step_elevator_riding(hud, screen_dark, now))
        if self.state == "LADDER_APPROACH":
            return self._finish_step(self._step_ladder_approach(hud, elevator, ladder_list, prompt, screen_dark, now))
        if self.state == "LADDER_CLIMB":
            return self._finish_step(self._step_ladder_climb(hud, prompt, screen_dark, now))

        # Priority interrupts from normal mining:
        # 1. Surface Elevator schedule (< lead_time or ELEVATOR OPEN)
        if self._should_seek_elevator(hud, now):
            self._enter_elevator_find(now)
            return self._finish_step(self._step_elevator_find(frame, hud, elevator, now))

        # 2. Hidden Ladder spotted in the Depths -> walk to it & press E!
        ladder_acts = self._maybe_trigger_ladder(hud, elevator, ladder_list, prompt, now)
        if ladder_acts is not None:
            return self._finish_step(ladder_acts)

        # Filter out any ore candidate overlapping a detected ladder well
        if ladder_list:
            candidates = [
                c for c in candidates if all(math.hypot(c.cx - l.cx, c.cy - l.cy) > 0.055 for l in ladder_list)
            ]

        # ==================== MINE_WAIT ====================
        if self.state == "MINE_WAIT":
            elapsed = now - self._mine_start_t
            if self.early_leave_on_break and self._mine_target is not None:
                ref = self._mine_target
                still_present = any(
                    math.hypot(c.dx_norm - ref.dx_norm, c.dy_norm - ref.dy_norm) <= 0.085
                    for c in candidates
                )
                self._mine_absent_frames = 0 if still_present else self._mine_absent_frames + 1
                min_wait = min(EARLY_BREAK_MIN_WAIT_SEC, self.mine_wait_sec)
                if elapsed >= min_wait and self._mine_absent_frames >= EARLY_BREAK_ABSENT_FRAMES:
                    return self._finish_step(self._finish_mine_wait(now, candidates))

            if elapsed >= self.mine_wait_sec:
                return self._finish_step(self._finish_mine_wait(now, candidates))

            self.last_status_text = f"Mining ({elapsed:.1f}s / {self.mine_wait_sec:.1f}s)"
            return self._finish_step([MineAction("hold", reason="mine_wait")])

        # ==================== SEARCH ====================
        if self.state == "SEARCH":
            tgt = self.tracker.select(candidates, now)
            if tgt is not None:
                self.miss_scans = 0
                if tgt.dist_norm <= self.mine_radius:
                    return self._finish_step(self._enter_mine_wait(tgt, now))
                self._enter_approach(tgt, now)
                return self._finish_step(self._emit_approach_step(tgt, cam_moved=cam_moved, now=now))

            self.miss_scans += 1
            return self._finish_step(self._plan_search_miss(frame))

        # ==================== APPROACH ====================
        if self.state == "APPROACH":
            prev_tgt = self._last_approach_target or self.tracker.locked
            tgt = self.tracker.select(candidates, now)
            if tgt is None:
                if (
                    prev_tgt is not None
                    and prev_tgt.dist_norm <= self.mine_radius * 1.45
                    and self._last_step_moved
                    and not cam_moved
                ):
                    return self._finish_step(self._enter_mine_wait(prev_tgt, now))
                self._set_state("SEARCH", now)
                self._last_approach_target = None
                self.last_status_text = "Searching"
                return self._finish_step([MineAction("hold", reason="ore_lost")])

            return self._finish_step(self._emit_approach_step(tgt, cam_moved=cam_moved, now=now))

        self._set_state("SEARCH", now)
        return self._finish_step([MineAction("none", reason="fallback")])

    def _finish_step(self, actions: list[MineAction]) -> list[MineAction]:
        self.last_actions = actions
        self._last_step_moved = any(a.kind == "move" for a in actions)
        return actions

    def render_debug(self, frame: Image.Image) -> Image.Image:
        """Draw ores, elevator, ladders, [E] prompt, mine radius, and state banner."""
        out = frame.convert("RGB").copy()
        w, h = out.size
        draw = ImageDraw.Draw(out)

        px = OreDetector.PLAYER_X_RATIO * w
        py = OreDetector.PLAYER_Y_RATIO * h
        rad = self.mine_radius * h
        draw.ellipse([px - rad, py - rad, px + rad, py + rad], outline=(0, 220, 255), width=2)
        draw.ellipse([px - 4, py - 4, px + 4, py + 4], fill=(0, 220, 255))

        ore_palette = {
            "gold": (255, 200, 60),
            "red": (255, 80, 75),
            "green": (90, 255, 130),
            "cyan": (80, 235, 255),
            "purple": (210, 120, 255),
            "silver": (220, 230, 240),
        }
        for c in self.last_candidates:
            x1, y1, x2, y2 = c.bbox
            box_col = ore_palette.get(c.ore_color, (255, 220, 40))
            draw.rectangle([x1 * w, y1 * h, x2 * w, y2 * h], outline=box_col, width=2)
            if c.ore_color and c.ore_color != "unknown":
                draw.text((x1 * w, max(2, y1 * h - 12)), c.ore_color, fill=box_col)

        if self.last_elevator_det is not None:
            e = self.last_elevator_det
            x1, y1, x2, y2 = e.bbox
            draw.rectangle([x1 * w, y1 * h, x2 * w, y2 * h], outline=(0, 255, 160), width=3)
            draw.line([px, py, e.entry_cx * w, e.entry_cy * h], fill=(0, 255, 160), width=2)
            draw.text((x1 * w, max(2, y1 * h - 14)), f"ELEVATOR d={e.dist_norm:.2f}", fill=(0, 255, 160))

        for l in self.last_ladders:
            x1, y1, x2, y2 = l.bbox
            draw.rectangle([x1 * w, y1 * h, x2 * w, y2 * h], outline=(255, 80, 255), width=3)
            draw.text((x1 * w, max(2, y1 * h - 14)), f"LADDER {l.confidence:.2f}", fill=(255, 120, 255))

        if self.last_prompt is not None:
            p = self.last_prompt
            draw.ellipse([p.cx * w - 16, p.cy * h - 16, p.cx * w + 16, p.cy * h + 16], outline=(255, 255, 255), width=2)
            draw.text((p.cx * w + 20, p.cy * h - 8), f"[E] {p.kind}", fill=(255, 255, 255))

        locked = self.tracker.locked or self._mine_target
        if locked is not None:
            x1, y1, x2, y2 = locked.bbox
            draw.rectangle([x1 * w - 2, y1 * h - 2, x2 * w + 2, y2 * h + 2], outline=(60, 255, 110), width=3)
            draw.line([px, py, locked.cx * w, locked.cy * h], fill=(60, 255, 110), width=2)

        hud_txt = self.last_hud.format_short()
        banner = (
            f"AUTO MINE | {self.state} | {self.last_status_text} | HUD={hud_txt} "
            f"| mined={self.ores_mined} rides={self.elevators_ridden} ladders={self.ladders_climbed}"
        )
        draw.rectangle([8, 8, min(w - 8, 720), 32], fill=(15, 20, 30))
        draw.text((14, 14), banner, fill=(240, 250, 255))
        return out
