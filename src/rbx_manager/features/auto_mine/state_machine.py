"""Pure offline-testable Auto Mine tracker and state machine.

No window, screen capture, or input controller calls belong in this module;
given captured PIL frames, detected ores, and timestamps, `MineStateMachine`
returns declarative `MineAction` commands executed by `AutoMineTask`.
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


@dataclass(frozen=True)
class MineAction:
    """Declarative motor/camera command emitted by MineStateMachine."""

    kind: Literal["move", "hold", "rotate", "zoom", "none"]
    keys: tuple[str, ...] = ()
    ux: float = 0.0
    uy: float = 0.0
    ms: int = 0
    dir: str = ""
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
            # Close-range spots (e.g. just mined near player center) have noisy bearing,
            # so match by Euclidean distance as well as polar tolerance.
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
        """Briefly suppress a just-mined spot so we move directly to the next ore."""
        bearing = math.atan2(dy_norm, dx_norm)
        dist = math.hypot(dx_norm, dy_norm)
        self.blacklist.append((bearing, dist, now + max(0.3, float(duration_sec))))

    def on_camera_rotate(self, direction: str, duration_ms: int) -> None:
        if duration_ms <= 0:
            return
        yaw_rad = math.radians(YAW_DEG_PER_MS * float(duration_ms))
        delta = -yaw_rad if str(direction).strip().lower() == "right" else yaw_rad
        if self.locked is not None:
            cos_d = math.cos(delta)
            sin_d = math.sin(delta)
            ndx = self._pred_dx * cos_d - self._pred_dy * sin_d
            ndy = self._pred_dx * sin_d + self._pred_dy * cos_d
            self._pred_dx, self._pred_dy = ndx, ndy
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
                # Switch only if another ore is substantially closer than the locked one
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

        nearest = min(valid, key=lambda c: c.dist_norm)
        return self._acquire(nearest, now)


class MineStateMachine:
    """Pure decision state machine: SEARCH -> APPROACH -> MINE_WAIT -> next ore."""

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
    ) -> None:
        self.mine_wait_sec: float = max(0.0, float(mine_wait_sec))
        self.early_leave_on_break: bool = bool(early_leave_on_break)
        self.mine_radius: float = max(0.05, min(0.25, float(mine_radius)))
        self.approach_ms_per_unit: float = float(approach_ms_per_unit)
        self.base_step_ms: int = max(120, min(2000, int(base_step_ms)))
        self.smart_camera: bool = bool(smart_camera)

        self.tracker = OreTracker(lost_grace=lost_grace, blacklist_sec=blacklist_sec)

        self.state: str = "SEARCH"
        self.state_entered_t: float = 0.0
        self.miss_scans: int = 0
        self.sweep_dir: str = "right"
        self.est_x: float = 0.0
        self.est_y: float = 0.0
        self.last_dir_idx: int | None = None

        # Approach progress / detour state
        self._approach_pulses: int = 0
        self._approach_anchor_dist: float | None = None
        self._approach_stalled_once: bool = False
        self._detour_count: int = 0
        self._detour_sign: float = 1.0
        self._last_approach_rot_t: float = -1e9
        self._last_approach_target: OreCandidate | None = None
        self.need_wall_stuck_check: bool = False

        # Mining wait state
        self._mine_start_t: float = 0.0
        self._mine_target: OreCandidate | None = None
        self._mine_absent_frames: int = 0

        # Session stats & diagnostics
        self.ores_mined: int = 0
        self.last_candidates: list[OreCandidate] = []
        self.last_actions: list[MineAction] = []
        self.last_status_text: str = "Searching"
        self.last_mined_event: bool = False
        self.last_blacklist_reason: str | None = None
        self._last_step_moved: bool = False

    def update_params(
        self,
        *,
        mine_wait_sec: float | None = None,
        early_leave_on_break: bool | None = None,
        mine_radius: float | None = None,
        base_step_ms: int | None = None,
        smart_camera: bool | None = None,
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

    def reset_session(self, now: float = 0.0) -> None:
        """Reset transient tracking state for a new run (keeps cumulative session counter)."""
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
        self.last_status_text = "Searching"

    def reset_stats(self) -> None:
        self.ores_mined = 0

    def notify_camera_rotate(self, direction: str, duration_ms: int) -> None:
        self.tracker.on_camera_rotate(direction, duration_ms)

    def notify_move(self, ux: float, uy: float, duration_ms: int) -> None:
        self.tracker.on_move(ux, uy, duration_ms)
        self.est_x += ux * duration_ms
        self.est_y += uy * duration_ms
        self._last_step_moved = duration_ms > 0

    def _set_state(self, new_state: str, now: float) -> None:
        if self.state != new_state:
            self.state = new_state
            self.state_entered_t = now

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
            # User opted for 0s wait -> immediately record arrival and move to next ore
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

        # Immediately acquire next nearest visible ore without wasting a camera sweep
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

    def _emit_approach_step(
        self,
        tgt: OreCandidate,
        *,
        cam_moved: bool,
        now: float,
    ) -> list[MineAction]:
        self._last_approach_target = tgt

        # Arrived close enough to ore -> stop moving and wait while mining!
        if tgt.dist_norm <= self.mine_radius:
            return self._enter_mine_wait(tgt, now)

        # Smart camera centering when distant ore is near outer left/right edge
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

        # Progress guard across 4 approach pulses (detour around pillar/ledge, then wall-check/blacklist)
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

    def step(
        self,
        frame: Image.Image,
        candidates: list[OreCandidate],
        cam_moved: bool,
        now: float,
    ) -> list[MineAction]:
        """Advance mining state machine by one tick and return declarative actions."""
        self.last_candidates = list(candidates)
        self.last_mined_event = False
        self.last_blacklist_reason = None
        self.need_wall_stuck_check = False

        # ==================== MINE_WAIT ====================
        if self.state == "MINE_WAIT":
            elapsed = now - self._mine_start_t

            # Optional early leave if ore clearly broke and vanished
            if self.early_leave_on_break and self._mine_target is not None:
                ref = self._mine_target
                still_present = any(
                    math.hypot(c.dx_norm - ref.dx_norm, c.dy_norm - ref.dy_norm) <= 0.085
                    for c in candidates
                )
                if still_present:
                    self._mine_absent_frames = 0
                else:
                    self._mine_absent_frames += 1

                min_wait = min(EARLY_BREAK_MIN_WAIT_SEC, self.mine_wait_sec)
                if elapsed >= min_wait and self._mine_absent_frames >= EARLY_BREAK_ABSENT_FRAMES:
                    actions = self._finish_mine_wait(now, candidates)
                    self._finish_step(actions)
                    return actions

            if elapsed >= self.mine_wait_sec:
                actions = self._finish_mine_wait(now, candidates)
                self._finish_step(actions)
                return actions

            self.last_status_text = f"Mining ({elapsed:.1f}s / {self.mine_wait_sec:.1f}s)"
            actions = [MineAction("hold", reason="mine_wait")]
            self._finish_step(actions)
            return actions

        # ==================== SEARCH ====================
        if self.state == "SEARCH":
            tgt = self.tracker.select(candidates, now)
            if tgt is not None:
                self.miss_scans = 0
                if tgt.dist_norm <= self.mine_radius:
                    actions = self._enter_mine_wait(tgt, now)
                else:
                    self._enter_approach(tgt, now)
                    actions = self._emit_approach_step(tgt, cam_moved=cam_moved, now=now)
                self._finish_step(actions)
                return actions

            self.miss_scans += 1
            actions = self._plan_search_miss(frame)
            self._finish_step(actions)
            return actions

        # ==================== APPROACH ====================
        if self.state == "APPROACH":
            prev_tgt = self._last_approach_target or self.tracker.locked
            tgt = self.tracker.select(candidates, now)

            if tgt is None:
                # If we were already right beside the ore and walked onto it so the player
                # body temporarily covered its outline, still stop and mine it!
                if (
                    prev_tgt is not None
                    and prev_tgt.dist_norm <= self.mine_radius * 1.45
                    and self._last_step_moved
                    and not cam_moved
                ):
                    actions = self._enter_mine_wait(prev_tgt, now)
                    self._finish_step(actions)
                    return actions

                self._set_state("SEARCH", now)
                self._last_approach_target = None
                self.last_status_text = "Searching"
                actions = [MineAction("hold", reason="ore_lost")]
                self._finish_step(actions)
                return actions

            actions = self._emit_approach_step(tgt, cam_moved=cam_moved, now=now)
            self._finish_step(actions)
            return actions

        # Fallback
        self._set_state("SEARCH", now)
        actions = [MineAction("none", reason="fallback")]
        self._finish_step(actions)
        return actions

    def _finish_step(self, actions: list[MineAction]) -> None:
        self.last_actions = actions
        self._last_step_moved = any(a.kind == "move" for a in actions)

    def render_debug(self, frame: Image.Image) -> Image.Image:
        """Draw detected ores (yellow), locked ore (green), mine radius circle, and state."""
        out = frame.convert("RGB").copy()
        w, h = out.size
        draw = ImageDraw.Draw(out)

        px = OreDetector.PLAYER_X_RATIO * w
        py = OreDetector.PLAYER_Y_RATIO * h
        rad = self.mine_radius * h
        draw.ellipse([px - rad, py - rad, px + rad, py + rad], outline=(0, 220, 255), width=2)
        draw.ellipse([px - 4, py - 4, px + 4, py + 4], fill=(0, 220, 255))

        for c in self.last_candidates:
            x1, y1, x2, y2 = c.bbox
            bx1, by1, bx2, by2 = x1 * w, y1 * h, x2 * w, y2 * h
            draw.rectangle([bx1, by1, bx2, by2], outline=(255, 220, 40), width=2)
            draw.text((bx1, max(2, by1 - 13)), f"d={c.dist_norm:.2f}", fill=(255, 230, 80))

        locked = self.tracker.locked or self._mine_target
        if locked is not None:
            x1, y1, x2, y2 = locked.bbox
            bx1, by1, bx2, by2 = x1 * w, y1 * h, x2 * w, y2 * h
            draw.rectangle([bx1 - 2, by1 - 2, bx2 + 2, by2 + 2], outline=(60, 255, 110), width=3)
            draw.line([px, py, locked.cx * w, locked.cy * h], fill=(60, 255, 110), width=2)

        banner = f"AUTO MINE | {self.state} | {self.last_status_text} | mined={self.ores_mined} | vis={len(self.last_candidates)}"
        draw.rectangle([8, 8, min(w - 8, 560), 32], fill=(15, 20, 30))
        draw.text((14, 14), banner, fill=(240, 250, 255))
        return out
