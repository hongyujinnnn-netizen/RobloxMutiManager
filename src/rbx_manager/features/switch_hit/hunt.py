"""Pure offline-testable Auto Monster hunt state machine (Approach -> Engage -> Kill -> Next).

No window, screen capture, or input controller calls belong in this module; given
(frame, prev_frame, candidates, omap, cam_moved, now) it returns declarative Action
objects executed by FarmEngine (or recorded by tests/replay_video.py).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from PIL import Image, ImageDraw

from rbx_manager.vision._common import DIRECTIONS_8
from rbx_manager.vision.monsters import (
    KillConfirmer,
    KillEvent,
    MonsterAppearanceDetector,
    MonsterCandidate,
    MonsterDetector,
    TargetTracker,
    is_red_damage_tint,
)
from rbx_manager.vision.movement import pick_patrol_step, vector_to_wasd
from rbx_manager.vision.obstacles import ObstacleMap

# Tunable hunt constants (overridable from SwitchHitConfig)
ENGAGE_RADIUS: float = 0.11
APPROACH_MS_PER_UNIT: float = 2200.0
MICRO_STEP_MS: int = 120
ENGAGE_MAX_SEC: float = 10.0
NO_DAMAGE_SEC: float = 4.0
LOOT_PAUSE_MS: int = 350
LOST_GRACE: int = 3
BLACKLIST_SEC: float = 20.0
KILL_COOLDOWN_SEC: float = 0.8

CONFIRM_KILL_MAX_SEC: float = 0.65
MICRO_ADJUST_COOLDOWN_SEC: float = 0.80


@dataclass(frozen=True)
class Action:
    """Declarative motor/camera/cursor command emitted by HuntStateMachine."""

    kind: Literal["move", "hold", "rotate", "aim", "zoom", "none"]
    keys: tuple[str, ...] = ()
    ux: float = 0.0
    uy: float = 0.0
    ms: int = 0
    dir: str = ""
    x: int = 0
    y: int = 0
    reason: str = ""


def plan_search_miss_actions(
    frame: Image.Image,
    omap: ObstacleMap | None,
    *,
    miss_scans: int,
    smart_camera: bool,
    sweep_dir: str,
    est_x: float,
    est_y: float,
    base_step_ms: int,
    last_dir_idx: int | None,
    extra_blocked: set[int] | frozenset[int] = frozenset(),
) -> tuple[list[Action], int, str, int | None]:
    """Shared miss-scan camera sweep / roam helper used by SEARCH state.

    Returns (actions, new_miss_scans, new_sweep_dir, new_last_dir_idx).
    """
    if smart_camera:
        blocked, open_dir = MonsterDetector.analyze_view_occlusion(frame)
        if blocked:
            return (
                [
                    Action("rotate", dir=open_dir, ms=400, reason="view_blocked"),
                    Action("zoom", dir="out", ms=220, reason="view_blocked"),
                ],
                miss_scans,
                open_dir,
                last_dir_idx,
            )
        if miss_scans == 1:
            return (
                [Action("rotate", dir=open_dir, ms=360, reason="scan_sweep_1")],
                miss_scans,
                open_dir,
                last_dir_idx,
            )
        if miss_scans == 2:
            return (
                [
                    Action("rotate", dir=sweep_dir, ms=360, reason="scan_sweep_2"),
                    Action("zoom", dir="out", ms=180, reason="scan_sweep_2"),
                ],
                miss_scans,
                sweep_dir,
                last_dir_idx,
            )

    roam_threshold = 3 if smart_camera else 2
    if miss_scans >= roam_threshold:
        roam_blocked = set(extra_blocked)
        if omap is not None:
            roam_blocked |= omap.blocked_indices(0.30)
        dir_idx, keys, ux, uy, dur_ms = pick_patrol_step(
            est_x, est_y, base_step_ms, last_dir_idx, blocked_dirs=roam_blocked
        )
        if omap is not None and omap.moves_toward_portal(ux, uy):
            dir_idx, keys, ux, uy = omap.best_safe_direction()
        return (
            [Action("move", keys=keys, ux=ux, uy=uy, ms=dur_ms, reason="roam")],
            0,
            sweep_dir,
            dir_idx,
        )

    return ([Action("none", reason="search_wait")], miss_scans, sweep_dir, last_dir_idx)


class HuntStateMachine:
    """Pure decision state machine: SEARCH -> APPROACH -> ENGAGE -> CONFIRM_KILL -> LOOT_PAUSE."""

    def __init__(
        self,
        *,
        engage_radius: float = ENGAGE_RADIUS,
        approach_ms_per_unit: float = APPROACH_MS_PER_UNIT,
        micro_step_ms: int = MICRO_STEP_MS,
        engage_max_sec: float = ENGAGE_MAX_SEC,
        no_damage_sec: float = NO_DAMAGE_SEC,
        loot_pause_ms: int = LOOT_PAUSE_MS,
        lost_grace: int = LOST_GRACE,
        blacklist_sec: float = BLACKLIST_SEC,
        kill_cooldown_sec: float = KILL_COOLDOWN_SEC,
        base_step_ms: int = 350,
        smart_camera: bool = True,
        aim_cursor_at_target: bool = True,
        click_at_cursor: bool = True,
    ) -> None:
        self.engage_radius: float = float(engage_radius)
        self.approach_ms_per_unit: float = float(approach_ms_per_unit)
        self.micro_step_ms: int = int(micro_step_ms)
        self.engage_max_sec: float = float(engage_max_sec)
        self.no_damage_sec: float = float(no_damage_sec)
        self.loot_pause_ms: int = int(loot_pause_ms)
        self.base_step_ms: int = int(base_step_ms)
        self.smart_camera: bool = bool(smart_camera)
        self.aim_cursor_at_target: bool = bool(aim_cursor_at_target)
        self.click_at_cursor: bool = bool(click_at_cursor)

        self.tracker = TargetTracker(lost_grace=lost_grace, blacklist_sec=blacklist_sec)
        self.confirmer = KillConfirmer(cooldown_sec=kill_cooldown_sec)

        self.state: str = "SEARCH"
        self.state_entered_t: float = 0.0
        self.miss_scans: int = 0
        self.sweep_dir: str = "right"
        self.est_x: float = 0.0
        self.est_y: float = 0.0
        self.last_dir_idx: int | None = None

        # Approach state
        self._approach_pulses: int = 0
        self._approach_anchor_dist: float | None = None
        self._approach_stalled_once: bool = False
        self._nogo_redirect_streak: int = 0
        self._detour_count: int = 0
        self._detour_pending_step: int = 0
        self._detour_sign: float = 1.0
        self._last_approach_rot_t: float = -1e9
        self.need_wall_stuck_check: bool = False

        # Engage state
        self._engage_start_t: float = 0.0
        self._engage_track_id: int = -1
        self._last_engaged_target: MonsterCandidate | None = None
        self._last_micro_t: float = -1e9
        self._last_aim_px: tuple[int, int] | None = None
        self._engage_best_hp: float | None = None
        self._engage_hp_progress_t: float = 0.0
        self._no_damage_nudged: bool = False
        self._no_damage_nudge_t: float = 0.0

        # Confirm kill / loot state
        self._confirm_start_t: float = 0.0
        self._confirm_target: MonsterCandidate | None = None
        self._confirm_track_id: int = -1
        self._loot_start_t: float = 0.0

        # Diagnostics / UI hooks
        self.last_candidates: list[MonsterCandidate] = []
        self.last_actions: list[Action] = []
        self.last_kill_event: KillEvent | None = None
        self.last_blacklist_reason: str | None = None
        self.last_status_text: str = "Searching"
        self._last_step_moved: bool = False
        self._last_now: float = 0.0
        self._last_cues_display: tuple[str, ...] = ()

    def update_params(
        self,
        *,
        engage_radius: float | None = None,
        engage_max_sec: float | None = None,
        loot_pause_ms: int | None = None,
        base_step_ms: int | None = None,
        smart_camera: bool | None = None,
        aim_cursor_at_target: bool | None = None,
        click_at_cursor: bool | None = None,
    ) -> None:
        if engage_radius is not None:
            self.engage_radius = max(0.05, min(0.25, float(engage_radius)))
        if engage_max_sec is not None:
            self.engage_max_sec = max(3.0, min(30.0, float(engage_max_sec)))
        if loot_pause_ms is not None:
            self.loot_pause_ms = max(0, min(2000, int(loot_pause_ms)))
        if base_step_ms is not None:
            self.base_step_ms = max(120, min(2000, int(base_step_ms)))
        if smart_camera is not None:
            self.smart_camera = bool(smart_camera)
        if aim_cursor_at_target is not None:
            self.aim_cursor_at_target = bool(aim_cursor_at_target)
        if click_at_cursor is not None:
            self.click_at_cursor = bool(click_at_cursor)

    @property
    def kills(self) -> int:
        return self.confirmer.kills

    @property
    def avg_ttk(self) -> float:
        return self.confirmer.avg_ttk

    @property
    def ttk_sum_sec(self) -> float:
        return self.confirmer.ttk_sum_sec

    @property
    def ttk_count(self) -> int:
        return self.confirmer.ttk_count

    def hydrate_stats(self, kills: int, ttk_sum_sec: float = 0.0, ttk_count: int = 0) -> None:
        self.confirmer.hydrate_stats(kills, ttk_sum_sec, ttk_count)

    def reset_stats(self) -> None:
        self.confirmer.kills = 0
        self.confirmer.ttk_history.clear()
        self.confirmer.ttk_sum_sec = 0.0
        self.confirmer.ttk_count = 0

    def notify_camera_rotate(self, direction: str, duration_ms: int) -> None:
        self.tracker.on_camera_rotate(direction, duration_ms)

    def notify_move(self, ux: float, uy: float, duration_ms: int, redirected: bool = False) -> None:
        self.tracker.on_move(ux, uy, duration_ms)
        self.est_x += ux * duration_ms
        self.est_y += uy * duration_ms
        self._last_step_moved = duration_ms > 0
        if redirected:
            self._nogo_redirect_streak += 1
        else:
            self._nogo_redirect_streak = 0

    def _set_state(self, new_state: str, now: float) -> None:
        if self.state != new_state:
            self.state = new_state
            self.state_entered_t = now

    def _enter_approach(self, tgt: MonsterCandidate, now: float) -> None:
        self._set_state("APPROACH", now)
        self._approach_pulses = 0
        self._approach_anchor_dist = tgt.dist_norm
        self._approach_stalled_once = False
        self._nogo_redirect_streak = 0
        self._detour_count = 0
        self._detour_pending_step = 0
        self.need_wall_stuck_check = False

    def _enter_engage(self, tgt: MonsterCandidate, now: float) -> None:
        self._set_state("ENGAGE", now)
        self._engage_start_t = now
        self._engage_track_id = self.tracker.track_id
        self._last_engaged_target = tgt
        self._last_aim_px = None
        self._engage_best_hp = tgt.hp_fill
        self._engage_hp_progress_t = now
        self._no_damage_nudged = False
        self._no_damage_nudge_t = 0.0

    def _enter_confirm_kill(self, tgt: MonsterCandidate | None, track_id: int, now: float) -> None:
        self._set_state("CONFIRM_KILL", now)
        self._confirm_start_t = now
        self._confirm_target = tgt
        self._confirm_track_id = track_id

    def _enter_loot_pause(self, kill_ev: KillEvent, now: float, killed_tgt: MonsterCandidate | None = None) -> None:
        self.last_kill_event = kill_ev
        self._last_cues_display = kill_ev.cues
        spot = killed_tgt or self._confirm_target or self._last_engaged_target or self.tracker.locked
        self.tracker.unlock()
        if spot is not None:
            self.tracker.suppress_spot(spot.dx_norm, spot.dy_norm, now, duration_sec=1.5)
        self._last_engaged_target = None
        self._confirm_target = None
        self._last_aim_px = None
        self._loot_start_t = now
        self._set_state("LOOT_PAUSE", now)
        self.last_status_text = f"Kill ✓ ({kill_ev.ttk:.1f}s)"

    def _maybe_aim_action(self, tgt: MonsterCandidate, ow: int, oh: int, force: bool = False) -> Action | None:
        if not self.aim_cursor_at_target or not self.click_at_cursor:
            return None
        tx = int(round(tgt.cx * ow))
        ty = int(round(tgt.cy * oh))
        if not force and self._last_aim_px is not None:
            if abs(tx - self._last_aim_px[0]) <= 0.03 * ow and abs(ty - self._last_aim_px[1]) <= 0.03 * ow:
                return None
        self._last_aim_px = (tx, ty)
        return Action("aim", x=tx, y=ty, reason="aim_target")

    def _pick_detour_dir(self, ux: float, uy: float, omap: ObstacleMap | None) -> tuple[tuple[str, ...], float, float]:
        """Rotate desired approach vector by ±45 deg toward the more open side."""
        ang = math.atan2(uy, ux)
        best_choice: tuple[float, tuple[str, ...], float, float] | None = None
        for sign in (self._detour_sign, -self._detour_sign):
            a2 = ang + sign * (math.pi / 4.0)
            dux, duy = math.cos(a2), math.sin(a2)
            k = ObstacleMap.direction_index(dux, duy)
            keys, kux, kuy = DIRECTIONS_8[k]
            if omap is not None and omap.moves_toward_nogo(kux, kuy):
                continue
            sc = omap.scores[k] if omap is not None else 0.0
            if best_choice is None or sc < best_choice[0]:
                best_choice = (sc, keys, kux, kuy)
        self._detour_sign = -self._detour_sign
        if best_choice is not None:
            return best_choice[1], best_choice[2], best_choice[3]
        if omap is not None:
            _, keys, kux, kuy = omap.best_safe_direction()
            return keys, kux, kuy
        return vector_to_wasd(-uy, ux)

    def _blacklist_and_search(self, reason: str, now: float) -> list[Action]:
        self.last_blacklist_reason = reason
        self.tracker.blacklist_locked(now)
        self._last_engaged_target = None
        self._confirm_target = None
        self._last_aim_px = None
        self._set_state("SEARCH", now)
        self.last_status_text = "Searching"
        return [Action("hold", reason=f"blacklist:{reason}")]

    def _emit_approach_step(
        self,
        tgt: MonsterCandidate,
        omap: ObstacleMap | None,
        cam_moved: bool,
        now: float,
    ) -> list[Action]:
        # Already within engage distance
        if tgt.dist_norm <= self.engage_radius:
            self._enter_engage(tgt, now)
            self.last_status_text = f"Engage #{self.tracker.track_id} (0.0s)"
            return [Action("hold", reason="enter_engage")]

        # Smart camera centering before walking if target is in outer 30% of frame width
        if (
            self.smart_camera
            and tgt.dist_norm >= 2.0 * self.engage_radius
            and (tgt.cx < 0.30 or tgt.cx > 0.70)
            and (now - self._last_approach_rot_t) >= 0.60
        ):
            self._last_approach_rot_t = now
            rot_dir = "left" if tgt.cx < 0.50 else "right"
            rot_ms = int(round(max(180.0, min(300.0, abs(tgt.cx - 0.50) * 600.0))))
            self.last_status_text = f"Approach ({tgt.dist_norm:.2f})"
            return [Action("rotate", dir=rot_dir, ms=rot_ms, reason="center_target")]

        keys, ux, uy = vector_to_wasd(tgt.dx_norm, tgt.dy_norm)

        # No-go detour handling (if direct approach hits no-go twice in a row)
        direct_nogo = omap is not None and omap.moves_toward_nogo(ux, uy)
        if direct_nogo:
            self._nogo_redirect_streak += 1
        elif self._detour_pending_step == 0:
            self._nogo_redirect_streak = 0

        if self._nogo_redirect_streak >= 2:
            self._nogo_redirect_streak = 0
            self._detour_count += 1
            if self._detour_count > 3:
                return self._blacklist_and_search("approach blocked by no-go", now)
            d_keys, dux, duy = self._pick_detour_dir(ux, uy, omap)
            self._detour_pending_step = 1
            dur_ms = max(140, min(self.base_step_ms, int(round(self.base_step_ms * 0.75))))
            self.last_status_text = f"Approach detour ({tgt.dist_norm:.2f})"
            return [Action("move", keys=d_keys, ux=dux, uy=duy, ms=dur_ms, reason="detour")]

        if self._detour_pending_step > 0:
            self._detour_pending_step = 0

        # Progress check across 4 pulses
        if not cam_moved:
            self._approach_pulses += 1
            if self._approach_anchor_dist is None:
                self._approach_anchor_dist = tgt.dist_norm
            elif self._approach_pulses >= 4:
                improved = tgt.dist_norm <= self._approach_anchor_dist * 0.90
                self._approach_pulses = 0
                self._approach_anchor_dist = tgt.dist_norm
                if not improved:
                    if not self._approach_stalled_once:
                        self._approach_stalled_once = True
                        self.need_wall_stuck_check = True
                    else:
                        return self._blacklist_and_search("approach no progress", now)
                else:
                    self._approach_stalled_once = False

        # Short closed-loop pulse with deceleration near ENGAGE_RADIUS
        raw_ms = tgt.dist_norm * self.approach_ms_per_unit
        if tgt.dist_norm < 2.0 * self.engage_radius:
            raw_ms *= 0.60
        ms = int(round(max(120.0, min(float(self.base_step_ms), raw_ms))))
        self.last_status_text = f"Approach ({tgt.dist_norm:.2f})"
        return [Action("move", keys=keys, ux=ux, uy=uy, ms=ms, reason="approach")]

    def step(
        self,
        frame: Image.Image,
        prev_frame: Image.Image | None,
        candidates: list[MonsterCandidate],
        omap: ObstacleMap | None,
        cam_moved: bool,
        now: float,
        *,
        extra_blocked: set[int] | frozenset[int] = frozenset(),
    ) -> list[Action]:
        """Advance hunt state machine by one perception tick and return Actions to execute."""
        ow, oh = frame.size
        self._last_now = now
        self.last_candidates = list(candidates)
        self.last_kill_event = None
        self.last_blacklist_reason = None
        self.need_wall_stuck_check = False

        actions: list[Action] = []

        # ==================== LOOT_PAUSE ====================
        if self.state == "LOOT_PAUSE":
            # Keep snowflake counter synced during loot pause
            self.confirmer.update(
                frame, prev_frame, None, cam_moved=cam_moved, player_moved=False, now=now, active_combat=False
            )
            elapsed_ms = (now - self._loot_start_t) * 1000.0
            if elapsed_ms < float(self.loot_pause_ms):
                self.last_status_text = "Loot"
                actions = [Action("hold", reason="loot_pause")]
                self._finish_step(actions)
                return actions
            # Immediately try selecting next nearest monster from current frame (no camera sweep if visible)
            nxt = self.tracker.select(candidates, now, omap=omap, engaged=False)
            if nxt is not None:
                self.miss_scans = 0
                if nxt.dist_norm <= self.engage_radius:
                    self._enter_engage(nxt, now)
                    aim = self._maybe_aim_action(nxt, ow, oh, force=True)
                    actions = [Action("hold", reason="loot_to_engage")]
                    if aim is not None:
                        actions.append(aim)
                    self.last_status_text = f"Engage #{self.tracker.track_id} (0.0s)"
                else:
                    self._enter_approach(nxt, now)
                    actions = self._emit_approach_step(nxt, omap, cam_moved, now)
                self._finish_step(actions)
                return actions
            self._set_state("SEARCH", now)
            self.miss_scans = 0

        # ==================== SEARCH ====================
        if self.state == "SEARCH":
            self.confirmer.update(
                frame, prev_frame, None, cam_moved=cam_moved, player_moved=self._last_step_moved, now=now, active_combat=False
            )
            tgt = self.tracker.select(candidates, now, omap=omap, engaged=False)
            if tgt is not None:
                self.miss_scans = 0
                if tgt.dist_norm <= self.engage_radius:
                    self._enter_engage(tgt, now)
                    aim = self._maybe_aim_action(tgt, ow, oh, force=True)
                    actions = [Action("hold", reason="acquire_engage")]
                    if aim is not None:
                        actions.append(aim)
                    self.last_status_text = f"Engage #{self.tracker.track_id} (0.0s)"
                else:
                    self._enter_approach(tgt, now)
                    actions = self._emit_approach_step(tgt, omap, cam_moved, now)
                self._finish_step(actions)
                return actions

            self.miss_scans += 1
            actions, self.miss_scans, self.sweep_dir, self.last_dir_idx = plan_search_miss_actions(
                frame,
                omap,
                miss_scans=self.miss_scans,
                smart_camera=self.smart_camera,
                sweep_dir=self.sweep_dir,
                est_x=self.est_x,
                est_y=self.est_y,
                base_step_ms=self.base_step_ms,
                last_dir_idx=self.last_dir_idx,
                extra_blocked=extra_blocked,
            )
            self.last_status_text = "Searching"
            self._finish_step(actions)
            return actions

        # ==================== APPROACH ====================
        if self.state == "APPROACH":
            prev_locked = self.tracker.locked
            prev_tid = self.tracker.track_id
            tgt = self.tracker.select(candidates, now, omap=omap, engaged=False)

            # Check kill confirmer if target was within active combat reach (e.g. killed on approach)
            combat_reach = max(0.24, self.engage_radius * 2.2)
            eval_tgt = tgt if tgt is not None else prev_locked
            in_combat_reach = eval_tgt is not None and eval_tgt.dist_norm <= combat_reach
            kill_ev = self.confirmer.update(
                frame,
                prev_frame,
                eval_tgt if in_combat_reach else None,
                track_id=self.tracker.track_id if tgt is not None else prev_tid,
                lost_frames=self.tracker.lost_frames if tgt is not None else self.tracker.lost_grace,
                cam_moved=cam_moved,
                player_moved=self._last_step_moved,
                now=now,
                active_combat=in_combat_reach,
            )
            if kill_ev is not None:
                self._enter_loot_pause(kill_ev, now, killed_tgt=eval_tgt)
                actions = [Action("hold", reason="kill_on_approach")]
                self._finish_step(actions)
                return actions

            if in_combat_reach and self.confirmer.has_pending_weak_cue(now):
                self._enter_confirm_kill(eval_tgt, prev_tid, now)
                self.last_status_text = "Confirm kill..."
                actions = [Action("hold", reason="confirm_kill")]
                self._finish_step(actions)
                return actions

            if tgt is None:
                self._set_state("SEARCH", now)
                self.last_status_text = "Searching"
                actions = [Action("hold", reason="target_lost")]
                self._finish_step(actions)
                return actions

            if tgt.dist_norm <= self.engage_radius:
                self._enter_engage(tgt, now)
                aim = self._maybe_aim_action(tgt, ow, oh, force=True)
                actions = [Action("hold", reason="enter_engage")]
                if aim is not None:
                    actions.append(aim)
                self.last_status_text = f"Engage #{self.tracker.track_id} (0.0s)"
                self._finish_step(actions)
                return actions

            actions = self._emit_approach_step(tgt, omap, cam_moved, now)
            self._finish_step(actions)
            return actions

        # ==================== ENGAGE ====================
        if self.state == "ENGAGE":
            red_tint = is_red_damage_tint(frame, threshold=15.0)
            prev_tgt = self.tracker.locked or self._last_engaged_target
            tgt = self.tracker.select(candidates, now, omap=omap, engaged=True, freeze_loss=red_tint)
            eval_tgt = tgt if tgt is not None else prev_tgt
            lost_f = self.tracker.lost_frames if tgt is not None else self.tracker.lost_grace

            kill_ev = self.confirmer.update(
                frame,
                prev_frame,
                eval_tgt,
                track_id=self._engage_track_id,
                lost_frames=lost_f,
                cam_moved=cam_moved,
                player_moved=self._last_step_moved,
                now=now,
                active_combat=True,
            )
            if kill_ev is not None:
                self._enter_loot_pause(kill_ev, now, killed_tgt=eval_tgt)
                actions = [Action("hold", reason="kill_confirmed")]
                self._finish_step(actions)
                return actions

            # Single weak cue or vanished target -> CONFIRM_KILL (wait up to CONFIRM_KILL_MAX_SEC)
            if self.confirmer.has_pending_weak_cue(now) or (tgt is None and not cam_moved and not red_tint):
                self._enter_confirm_kill(eval_tgt, self._engage_track_id, now)
                self.last_status_text = "Confirm kill..."
                actions = [Action("hold", reason="confirm_kill")]
                self._finish_step(actions)
                return actions

            if tgt is None:
                # Target disappeared during camera move or red tint; hold briefly or return to SEARCH
                if red_tint:
                    actions = [Action("hold", reason="engage_red_tint")]
                    self.last_status_text = f"Engage #{self._engage_track_id} ({now - self._engage_start_t:.1f}s)"
                    self._finish_step(actions)
                    return actions
                self._set_state("SEARCH", now)
                self.last_status_text = "Searching"
                actions = [Action("hold", reason="engage_lost")]
                self._finish_step(actions)
                return actions

            self._last_engaged_target = tgt
            elapsed_eng = now - self._engage_start_t
            self.last_status_text = f"Engage #{self.tracker.track_id} ({elapsed_eng:.1f}s)"

            # Hard engage timeout -> blacklist -> SEARCH
            if elapsed_eng >= self.engage_max_sec:
                actions = self._blacklist_and_search(f"engage timeout ({elapsed_eng:.1f}s)", now)
                self._finish_step(actions)
                return actions

            # Red damage screen tint -> normal during combat, keep fighting (Hold)
            if red_tint:
                actions = [Action("hold", reason="engage_red_tint")]
                self._finish_step(actions)
                return actions

            # Track HP progress if HP bar is visible
            if tgt.hp_fill is not None:
                if self._engage_best_hp is None or tgt.hp_fill <= self._engage_best_hp - 0.04:
                    self._engage_best_hp = tgt.hp_fill
                    self._engage_hp_progress_t = now
                    self._no_damage_nudged = False
                elif (now - self._engage_hp_progress_t) >= self.no_damage_sec:
                    if not self._no_damage_nudged:
                        self._no_damage_nudged = True
                        self._no_damage_nudge_t = now
                        keys, ux, uy = vector_to_wasd(tgt.dx_norm, tgt.dy_norm)
                        actions = [Action("move", keys=keys, ux=ux, uy=uy, ms=self.micro_step_ms, reason="no_damage_nudge")]
                        aim = self._maybe_aim_action(tgt, ow, oh, force=True)
                        if aim is not None:
                            actions.append(aim)
                        self._finish_step(actions)
                        return actions
                    elif (now - self._no_damage_nudge_t) >= 2.0:
                        actions = self._blacklist_and_search("no damage dealt", now)
                        self._finish_step(actions)
                        return actions

            # Drift check: > 1.6x -> back to APPROACH; 1.0..1.6x -> occasional micro-adjust
            if tgt.dist_norm > self.engage_radius * 1.6:
                self._enter_approach(tgt, now)
                actions = self._emit_approach_step(tgt, omap, cam_moved, now)
                self._finish_step(actions)
                return actions

            if tgt.dist_norm > self.engage_radius and (now - self._last_micro_t) >= MICRO_ADJUST_COOLDOWN_SEC:
                self._last_micro_t = now
                keys, ux, uy = vector_to_wasd(tgt.dx_norm, tgt.dy_norm)
                actions = [Action("move", keys=keys, ux=ux, uy=uy, ms=self.micro_step_ms, reason="micro_adjust")]
                aim = self._maybe_aim_action(tgt, ow, oh, force=False)
                if aim is not None:
                    actions.append(aim)
                self._finish_step(actions)
                return actions

            # Standing adjacent -> Hold and keep hitting (no back-away, no roam, no sweep!)
            actions = [Action("hold", reason="engage")]
            aim = self._maybe_aim_action(tgt, ow, oh, force=False)
            if aim is not None:
                actions.append(aim)
            self._finish_step(actions)
            return actions

        # ==================== CONFIRM_KILL ====================
        if self.state == "CONFIRM_KILL":
            ref_tgt = self._confirm_target
            # Check if a candidate is still sitting right at ref_tgt
            matched: MonsterCandidate | None = None
            if ref_tgt is not None:
                best_d = 0.065
                for c in candidates:
                    d = math.hypot(c.dx_norm - ref_tgt.dx_norm, c.dy_norm - ref_tgt.dy_norm)
                    if d <= best_d:
                        best_d = d
                        matched = c

            eval_tgt = matched if matched is not None else ref_tgt
            lost_f = 0 if matched is not None else max(2, self.tracker.lost_frames + 1)
            kill_ev = self.confirmer.update(
                frame,
                prev_frame,
                eval_tgt,
                track_id=self._confirm_track_id,
                lost_frames=lost_f,
                cam_moved=cam_moved,
                player_moved=False,
                now=now,
                active_combat=True,
            )
            if kill_ev is not None:
                self._enter_loot_pause(kill_ev, now, killed_tgt=eval_tgt)
                actions = [Action("hold", reason="kill_confirmed")]
                self._finish_step(actions)
                return actions

            # If a fresh flash cue arrived during CONFIRM_KILL, give orb/counter up to 0.55s to follow
            if any(c[1] == "flash" and (now - c[0]) <= 0.15 for c in self.confirmer.active_cues(now)):
                self._confirm_start_t = max(self._confirm_start_t, now - 0.10)

            elapsed_cf = now - self._confirm_start_t
            # False alarm: target clearly still present with healthy HP bar after brief check
            if (
                matched is not None
                and matched.hp_fill is not None
                and matched.hp_fill > 0.12
                and elapsed_cf >= 0.25
                and not self.confirmer.has_pending_weak_cue(now)
            ):
                self.tracker.locked = matched
                self.tracker.lost_frames = 0
                self._last_engaged_target = matched
                self._set_state("ENGAGE", now)
                self.last_status_text = f"Engage #{self._engage_track_id} ({now - self._engage_start_t:.1f}s)"
                actions = [Action("hold", reason="false_alarm_resume")]
                self._finish_step(actions)
                return actions

            if elapsed_cf >= CONFIRM_KILL_MAX_SEC:
                # If target stayed gone and at least one real cue occurred (not red damage tint), confirm kill
                pending = [c[1] for c in self.confirmer.active_cues(now)]
                red_tint_cf = is_red_damage_tint(frame, threshold=15.0)
                if matched is None and not red_tint_cf and pending and (now - self.confirmer.last_kill_t) >= self.confirmer.cooldown_sec:
                    ttk = max(0.0, now - self._engage_start_t) if self._engage_start_t > 0 else 0.0
                    cues = tuple(pending + (["vanished"] if "vanished" not in pending else []))
                    self.confirmer.kills += 1
                    self.confirmer.last_kill_t = now
                    self.confirmer.record_ttk(ttk)
                    ev = KillEvent(t=now, cues=cues, track_id=self._confirm_track_id, ttk=ttk)
                    self.confirmer.reset_target(track_id=-1, now=now)
                    self._enter_loot_pause(ev, now, killed_tgt=ref_tgt)
                    actions = [Action("hold", reason="kill_confirmed_vanished")]
                    self._finish_step(actions)
                    return actions
                # Otherwise target is still alive -> return to ENGAGE (or SEARCH if lost)
                if matched is not None:
                    self.tracker.locked = matched
                    self.tracker.lost_frames = 0
                    self._last_engaged_target = matched
                    self._set_state("ENGAGE", now)
                    self.last_status_text = f"Engage #{self._engage_track_id} ({now - self._engage_start_t:.1f}s)"
                else:
                    self.tracker.unlock()
                    self._set_state("SEARCH", now)
                    self.last_status_text = "Searching"
                actions = [Action("hold", reason="confirm_timeout")]
                self._finish_step(actions)
                return actions

            self.last_status_text = "Confirm kill..."
            actions = [Action("hold", reason="confirm_kill")]
            self._finish_step(actions)
            return actions

        # Fallback
        self._set_state("SEARCH", now)
        actions = [Action("none", reason="fallback")]
        self._finish_step(actions)
        return actions

    def _finish_step(self, actions: list[Action]) -> None:
        self.last_actions = actions
        self._last_step_moved = any(a.kind == "move" for a in actions)

    def render_debug(self, frame: Image.Image) -> Image.Image:
        """Draw candidates (yellow), locked target (green + id), engage circle, state/timer, HP, kill cues."""
        out = frame.convert("RGB").copy()
        w, h = out.size
        draw = ImageDraw.Draw(out)

        # Engage radius circle around player center
        px = MonsterAppearanceDetector.PLAYER_X_RATIO * w
        py = MonsterAppearanceDetector.PLAYER_Y_RATIO * h
        rad = self.engage_radius * h
        draw.ellipse([px - rad, py - rad, px + rad, py + rad], outline=(0, 220, 255), width=2)
        draw.ellipse([px - 4, py - 4, px + 4, py + 4], fill=(0, 220, 255))

        # Candidates in yellow
        for c in self.last_candidates:
            x1, y1, x2, y2 = c.bbox
            bx1, by1, bx2, by2 = x1 * w, y1 * h, x2 * w, y2 * h
            draw.rectangle([bx1, by1, bx2, by2], outline=(255, 220, 40), width=2)
            hp_txt = f" hp={c.hp_fill:.0%}" if c.hp_fill is not None else ""
            lbl = f"d={c.dist_norm:.2f} c={c.confidence:.2f}{hp_txt}"
            draw.text((bx1, max(2, by1 - 13)), lbl, fill=(255, 230, 80))

        # Locked target in green
        locked = self.tracker.locked
        if locked is not None:
            x1, y1, x2, y2 = locked.bbox
            bx1, by1, bx2, by2 = x1 * w, y1 * h, x2 * w, y2 * h
            draw.rectangle([bx1 - 2, by1 - 2, bx2 + 2, by2 + 2], outline=(40, 240, 90), width=3)
            cx_px, cy_px = locked.cx * w, locked.cy * h
            draw.line([(px, py), (cx_px, cy_px)], fill=(40, 240, 90), width=2)
            hp_str = f" HP={locked.hp_fill:.0%}" if locked.hp_fill is not None else ""
            tlbl = f"LOCK #{self.tracker.track_id} d={locked.dist_norm:.2f}{hp_str}"
            draw.rectangle([bx1 - 2, max(0, by1 - 26), bx1 + len(tlbl) * 6 + 6, max(12, by1 - 12)], fill=(15, 30, 15))
            draw.text((bx1 + 1, max(1, by1 - 25)), tlbl, fill=(90, 255, 130))

        # Top banner: state, timer, kills, actions, kill cues
        state_dt = max(0.0, self._last_now - self.state_entered_t)
        act_str = ", ".join(
            f"{a.kind}({'+'.join(a.keys) or a.dir or a.reason}{f' {a.ms}ms' if a.ms else ''})"
            for a in self.last_actions
        ) or "none"
        active_cues = [c[1] for c in self.confirmer.active_cues(self._last_now)]
        cue_str = "+".join(active_cues) if active_cues else ("+".join(self._last_cues_display) if self.state == "LOOT_PAUSE" else "-")
        lines = [
            f"STATE: {self.state} ({state_dt:.2f}s) | Kills: {self.kills} | Avg TTK: {self.avg_ttk:.1f}s | Status: {self.last_status_text}",
            f"ACTION: {act_str} | Cands: {len(self.last_candidates)} | Cues: {cue_str}",
        ]
        banner_w = min(w - 16, max(len(l) for l in lines) * 7 + 16)
        draw.rectangle([8, 8, 8 + banner_w, 44], fill=(15, 18, 26))
        draw.text((14, 12), lines[0], fill=(240, 245, 255))
        draw.text((14, 28), lines[1], fill=(160, 235, 255))

        return out
