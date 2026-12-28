"""Background worker task and one-shot ore detection test for Auto Mine."""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

import mss
from PIL import Image

from rbx_manager.vision.monsters import MonsterDetector
from rbx_manager.vision.movement import vector_to_wasd
from rbx_manager.vision.obstacles import WallStuckHelper
from rbx_manager.farm.base import TaskContext
from rbx_manager.platform.capture import bgr_to_pil, capture_region_bgr, resolve_scan_rect
from rbx_manager.platform.input_controller import interruptible_sleep
from rbx_manager.platform.window_manager import is_roblox_focused
from .config import AutoMineConfig
from .detector import OreDetector
from .elevator_detector import (
    ElevatorHudDetector,
    ElevatorHudState,
    ElevatorTarget,
    ElevatorWorldDetector,
    LadderCandidate,
    LadderDetector,
    PromptDetection,
    PromptDetector,
    is_screen_dark,
)
from .state_machine import MineStateMachine


def run_ore_detection_test(
    scan_target: Any,
    post_event: Callable[[str, Any], None] | None,
) -> None:
    """Capture one screenshot asynchronously and report visible highlighted ores."""

    def _emit(found: bool, detail: str) -> None:
        if post_event is not None:
            post_event("test_result", (found, detail))

    def _worker() -> None:
        try:
            scan_rect, target_desc = resolve_scan_rect(scan_target)
            if scan_rect is None:
                _emit(False, str(target_desc))
                return
            bgr = capture_region_bgr(scan_rect)
            if bgr is None:
                _emit(False, "Screen capture failed")
                return
            img = bgr_to_pil(bgr)
            ores = OreDetector.detect(img)
            if ores:
                nearest = ores[0]
                seen_colors = sorted({o.ore_color for o in ores if o.ore_color and o.ore_color != "unknown"})
                color_txt = f" [{', '.join(seen_colors)}]" if seen_colors else ""
                detail = f"{len(ores)} ore(s) found{color_txt} · nearest dist={nearest.dist_norm:.2f}"
                _emit(True, detail)
            else:
                _emit(False, "0 ores visible in current frame")
        except Exception as exc:
            _emit(False, f"Detection error: {exc}")

    threading.Thread(target=_worker, name="FarmTestOreDetect", daemon=True).start()


def run_elevator_detection_test(
    scan_target: Any,
    post_event: Callable[[str, Any], None] | None,
) -> None:
    """Capture one screenshot asynchronously and report Elevator, HUD timer, Ladder, and [E] prompt."""

    def _emit(found: bool, detail: str) -> None:
        if post_event is not None:
            post_event("elevator_test_result", (found, detail))

    def _worker() -> None:
        try:
            scan_rect, target_desc = resolve_scan_rect(scan_target)
            if scan_rect is None:
                _emit(False, str(target_desc))
                return
            bgr = capture_region_bgr(scan_rect)
            if bgr is None:
                _emit(False, "Screen capture failed")
                return
            img = bgr_to_pil(bgr)
            hud = ElevatorHudDetector.detect(img)
            elv = ElevatorWorldDetector.detect_any(img, include_flint=True)
            ladders = LadderDetector.detect(img)
            prompt = PromptDetector.detect(img)

            parts: list[str] = []
            if elv is not None:
                keys, _, _ = vector_to_wasd(elv.dx_norm, elv.dy_norm)
                dir_txt = "+".join(keys) if keys else "here"
                src_txt = "near FLINT" if elv.source == "flint_landmark" else "ELEVATOR sign"
                parts.append(f"{src_txt} · dist={elv.dist_norm:.2f}, move {dir_txt}")
            else:
                parts.append("not in view")

            if hud.mode != "unknown":
                parts.append(f"HUD: {hud.format_short()}")
            else:
                parts.append("HUD: not detected")

            if ladders:
                parts.append(f"Ladder d={ladders[0].dist_norm:.2f}")
            if prompt is not None:
                parts.append(f"[E] {prompt.kind}")

            _emit(elv is not None, " | ".join(parts))
        except Exception as exc:
            _emit(False, f"Detection error: {exc}")

    threading.Thread(target=_worker, name="FarmTestElevatorDetect", daemon=True).start()


class AutoMineTask:
    """Runs Auto Mine: Smart Camera -> Move closer to nearest ore -> Wait to mine -> Next."""

    def __init__(self, ctx: TaskContext) -> None:
        self._ctx = ctx
        self._mine = MineStateMachine()
        self._ores_detected = 0
        self._last_mine_debug_save = 0.0
        self._last_mine_approach_log = 0.0
        self._last_passive_elv_scan = 0.0
        self._last_anti_afk = time.monotonic()

        raw_cfg = ctx.get_config() if ctx.get_config is not None else None
        if isinstance(raw_cfg, AutoMineConfig):
            self._cfg = AutoMineConfig.from_dict(raw_cfg.to_dict())
        elif isinstance(raw_cfg, dict):
            self._cfg = AutoMineConfig.from_dict(raw_cfg)
        else:
            self._cfg = AutoMineConfig()

        if isinstance(ctx.stats, dict):
            for attr, key in (
                ("ores_mined", "ores_mined"),
                ("elevators_ridden", "elevators_ridden"),
                ("ladders_climbed", "ladders_climbed"),
            ):
                try:
                    setattr(self._mine, attr, max(0, int(ctx.stats.get(key, 0) or 0)))
                except (TypeError, ValueError):
                    setattr(self._mine, attr, 0)

    def on_config_changed(self, cfg: Any) -> None:
        if isinstance(cfg, AutoMineConfig):
            new_cfg = AutoMineConfig.from_dict(cfg.to_dict())
        elif isinstance(cfg, dict):
            new_cfg = AutoMineConfig.from_dict(cfg)
        else:
            return
        with self._ctx.lock:
            self._cfg = new_cfg

    def reset_stats(self) -> None:
        with self._ctx.lock:
            self._ores_detected = 0
            self._mine.reset_stats()

    def _capture_frame(self, sct: mss.mss, settings: Any) -> Image.Image | None:
        if self._ctx.capture_pil_frame is not None:
            return self._ctx.capture_pil_frame(sct, settings)
        scan_rect, _ = resolve_scan_rect(settings.scan_target)
        if scan_rect is None:
            return None
        bgr = capture_region_bgr(scan_rect, sct=sct)
        if bgr is None:
            return None
        return bgr_to_pil(bgr)

    def _safe_move(self, *args: Any, **kwargs: Any):
        if self._ctx.safe_move is not None:
            return self._ctx.safe_move(*args, **kwargs)
        keys, ux, uy, dur_ms = args[0], args[1], args[2], args[3]
        ok = self._ctx.controller.hold_movement_keys(keys, duration_ms=dur_ms, stop_event=self._ctx.stop_event)
        return ok, keys, ux, uy, dur_ms

    def _emit_mine_status(self, running: bool, label: str, move_status: str = "") -> None:
        hud_txt = self._mine.last_hud.format_short() if running else "—"
        self._ctx.emit_status(
            running,
            label,
            0.0,
            move_status=move_status,
            feature_stats={
                "ores_mined": self._mine.ores_mined,
                "elevators_ridden": self._mine.elevators_ridden,
                "ladders_climbed": self._mine.ladders_climbed,
            },
            feature_live={
                "ores_detected": self._ores_detected if running else 0,
                "elevator_hud": hud_txt,
            },
        )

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
        settings: Any,
        wall_helper: WallStuckHelper,
        reason: str,
        pre_img: Image.Image,
        use_smart_cam: bool,
        stop_event: threading.Event,
    ) -> tuple[bool, bool]:
        """Cave-safe wall recovery for Auto Mine: test camera first, then S -> S+A -> S+D -> W."""
        _, occ_open_dir = MonsterDetector.analyze_view_occlusion(pre_img)
        check_dir = wall_helper.next_camera_check_direction(occ_open_dir)
        move_status = f"Wall-check ({check_dir})"
        self._emit_mine_status(True, move_status, move_status=move_status)
        self._ctx.log(f"[AUTO MINE] Wall-stuck check ({reason}) — testing camera ({check_dir}) first...")

        pre_cam_bytes = MonsterDetector._downsample_bytes(pre_img)
        ok_rot = self._ctx.controller.rotate_camera(check_dir, duration_ms=420, stop_event=stop_event)
        if ok_rot:
            self._mine.notify_camera_rotate(check_dir, 420)
        if stop_event.is_set():
            return False, False
        if not interruptible_sleep(0.18, stop_event):
            return False, False

        after_cam_img = self._capture_frame(sct, settings)
        if stop_event.is_set():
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
                self._ctx.log(
                    f"[AUTO MINE] Camera moved ({cam_delta * 100:.0f}%) — not stuck, scanning new view."
                )
                wall_helper.mark_camera_free(post_img=after_cam_img)
                if not interruptible_sleep(0.15, stop_event):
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
            move_status = f"Wall escape {step_label}"
            self._emit_mine_status(True, move_status, move_status=move_status)
            if not tried_labels:
                self._ctx.log(f"[AUTO MINE] Wall-stuck confirmed — holding {step_label} ({dur_ms}ms).")
            else:
                self._ctx.log(f"[AUTO MINE] Still stuck after {tried_labels[-1]} — trying {step_label} ({dur_ms}ms).")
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
            if stop_event.is_set():
                return False, True
            if ok_m:
                self._mine.notify_move(m_ux, m_uy, m_dur)
            else:
                break

            if not interruptible_sleep(0.20, stop_event):
                return False, True

            img_p = self._capture_frame(sct, settings)
            if stop_event.is_set():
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
                self._ctx.log(
                    f"[AUTO MINE] Cleared wall via {step_label} ({moved_r * 100:.0f}% change, {len(ores_post)} ore spotted)."
                )
                break

        broke_free = ore_spotted or any_moved
        if use_smart_cam and not stop_event.is_set():
            self._ctx.controller.zoom_camera("out", duration_ms=240, stop_event=stop_event)
            if stop_event.is_set():
                return False, True
            need_rot = not broke_free
            open_dir = "right"
            if post_img is not None:
                occ, open_dir = MonsterDetector.analyze_view_occlusion(post_img)
                need_rot = need_rot or occ
            if need_rot:
                if self._ctx.controller.rotate_camera(open_dir, duration_ms=420, stop_event=stop_event):
                    self._mine.notify_camera_rotate(open_dir, 420)
                if stop_event.is_set():
                    return False, True
                img_after = self._capture_frame(sct, settings)
                if img_after is not None:
                    post_img = img_after

        wall_helper.finish_escape(post_img=post_img)
        if not ore_spotted:
            seq_label = " → ".join(tried_labels) if tried_labels else "S → S+A → S+D → W"
            self._ctx.log(
                f"[AUTO MINE] Finished {seq_label} recovery ({'moved' if any_moved else 'resuming scan'})."
            )
        interruptible_sleep(0.20, stop_event)
        return True, True

    def run(self, stop_event: threading.Event) -> None:
        """Runs Auto Mine: Smart Camera -> Move closer to nearest ore -> Wait to mine -> Next."""
        last_wait_log = 0.0
        last_status_emit = 0.0
        camera_setup_done = False
        prev_frame: Image.Image | None = None
        pre_walk_frame: Image.Image | None = None
        self._last_mine_debug_save = 0.0
        self._last_mine_approach_log = 0.0
        self._last_passive_elv_scan = 0.0
        self._last_anti_afk = time.monotonic()
        self._ores_detected = 0
        self._mine.reset_session(now=time.monotonic())

        with self._ctx.lock:
            init_mine = self._cfg

        cam_txt = "Smart Cam ON" if init_mine.smart_camera else "Smart Cam OFF"
        early_txt = ", early-leave ON" if init_mine.early_leave_on_break else ""
        if init_mine.auto_elevator:
            skip_txt = ", skip surface" if init_mine.elevator_skip_surface_mining else f" <{init_mine.elevator_lead_min:.1f}m"
            elv_txt = f"Auto Elevator ON ({skip_txt.lstrip(', ')})"
        else:
            elv_txt = "Auto Elevator OFF"
        lad_txt = "Auto Ladder ON" if init_mine.auto_ladder else "Auto Ladder OFF"
        self._ctx.log(
            f"STARTED [AUTO MINE]: Wait {init_mine.mine_wait_sec:.1f}s{early_txt} | "
            f"Step {init_mine.move_step_ms}ms | Near {init_mine.mine_radius:.2f} | "
            f"{cam_txt} | {elv_txt} | {lad_txt}. "
            f"Press {self._ctx.estop_key_label} for Emergency Stop."
        )
        self._emit_mine_status(True, "Starting Auto Mine...", move_status="")

        wall_helper = WallStuckHelper(
            timeout_sec=init_mine.wall_stuck_timeout_sec,
            hold_ms=init_mine.wall_escape_hold_ms,
        )

        try:
            with mss.mss() as sct:
                while not stop_event.is_set():
                    with self._ctx.lock:
                        cfg = self._cfg
                    settings = self._ctx.get_settings()

                    if self._ctx.input_paused.is_set():
                        self._ctx.controller.release_movement_keys()
                        interruptible_sleep(0.05, stop_event)
                        continue

                    if settings.only_when_roblox_focused and not is_roblox_focused():
                        self._ctx.controller.release_movement_keys()
                        now_m = time.monotonic()
                        if now_m - last_wait_log > 6.0:
                            self._ctx.log("[AUTO MINE] Paused: waiting for Roblox Player window to be focused...")
                            last_wait_log = now_m
                        if now_m - last_status_emit >= 0.30:
                            self._emit_mine_status(True, "Waiting for Roblox focus", move_status="Paused (unfocused)")
                            last_status_emit = now_m
                        interruptible_sleep(0.20, stop_event)
                        continue

                    use_smart_cam = bool(cfg.smart_camera)

                    # One-time Smart Camera bird's-eye overview once Roblox is focused
                    if not camera_setup_done and use_smart_cam:
                        scan_rect, _ = resolve_scan_rect(settings.scan_target)
                        self._emit_mine_status(True, "Setting Smart Camera...", move_status="Setting Smart Camera...")
                        self._ctx.controller.set_camera_overview(
                            center_xy=scan_rect.center if scan_rect else None,
                            stop_event=stop_event,
                        )
                        camera_setup_done = True
                        self._ctx.log("[AUTO MINE] Smart Camera bird's-eye overview set.")
                        if stop_event.is_set():
                            break
                        if not interruptible_sleep(0.20, stop_event):
                            break

                    self._mine.update_params(
                        mine_wait_sec=cfg.mine_wait_sec,
                        early_leave_on_break=cfg.early_leave_on_break,
                        mine_radius=cfg.mine_radius,
                        base_step_ms=cfg.move_step_ms,
                        smart_camera=use_smart_cam,
                        auto_elevator=cfg.auto_elevator,
                        elevator_lead_min=cfg.elevator_lead_min,
                        elevator_skip_surface_mining=cfg.elevator_skip_surface_mining,
                        auto_ladder=cfg.auto_ladder,
                    )
                    wall_helper.timeout_sec = max(1.0, float(cfg.wall_stuck_timeout_sec))
                    wall_helper.hold_ms = max(500, min(5000, int(cfg.wall_escape_hold_ms)))

                    t0 = time.monotonic()
                    img = self._capture_frame(sct, settings)
                    if stop_event.is_set():
                        break
                    if img is None:
                        interruptible_sleep(0.35, stop_event)
                        continue

                    # 1. Wall-stuck safety (paused during intentional stationary/fade states)
                    if self._mine.is_stationary_state:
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
                                stop_event=stop_event,
                            )
                            if not ok_esc or stop_event.is_set():
                                break
                            if self._mine.state not in ("ELEVATOR_FIND", "ELEVATOR_BOARD"):
                                self._mine.tracker.blacklist_locked(time.monotonic())
                                self._mine.state = "SEARCH"
                                self._mine.miss_scans = 0
                            prev_frame = None
                            pre_walk_frame = None
                            continue

                    # 2. Ore + Elevator + Ladder + [E] Prompt detection
                    cam_moved = False
                    if prev_frame is not None:
                        cam_moved = (
                            MonsterDetector.view_change_ratio(prev_frame, img)
                            > MonsterDetector.MAX_GLOBAL_CHANGE
                        )

                    hud_state = ElevatorHudState()
                    elevator_det: ElevatorTarget | None = None
                    ladders_det: list[LadderCandidate] = []
                    prompt_det: PromptDetection | None = None
                    dark_now = False

                    if cfg.auto_elevator or cfg.auto_ladder:
                        hud_state = ElevatorHudDetector.detect(img)
                        dark_now = is_screen_dark(img)
                        in_depths = self._mine.current_depth > 0 or hud_state.mode == "depth"
                        need_elevator_world = (
                            self._mine.state in ("ELEVATOR_FIND", "ELEVATOR_WAIT", "ELEVATOR_BOARD")
                            or (self._mine.state == "ELEVATOR_RIDING" and hud_state.mode == "depth")
                            or (cfg.auto_elevator and hud_state.mode == "elevator_open")
                            or (
                                cfg.auto_elevator
                                and hud_state.mode == "elevator_in"
                                and hud_state.remaining_sec is not None
                                and hud_state.remaining_sec <= self._mine.elevator_lead_sec
                            )
                            or (cfg.auto_ladder and in_depths)
                        )
                        if need_elevator_world:
                            allow_flint = (
                                not in_depths
                                and (
                                    hud_state.mode == "elevator_open"
                                    or (
                                        hud_state.mode == "elevator_in"
                                        and hud_state.remaining_sec is not None
                                        and hud_state.remaining_sec <= self._mine.elevator_lead_sec
                                    )
                                )
                            )
                            elevator_det = ElevatorWorldDetector.detect_any(img, include_flint=allow_flint)
                        elif (
                            cfg.auto_elevator
                            and not in_depths
                            and self._mine.state != "ELEVATOR_IDLE"
                            and (t0 - self._last_passive_elv_scan) >= 1.5
                        ):
                            # Passively remember Elevator location if seen while surface mining
                            self._last_passive_elv_scan = t0
                            elevator_det = ElevatorWorldDetector.detect(img)
                        if cfg.auto_ladder and in_depths and self._mine.state not in (
                            "ELEVATOR_IDLE",
                            "ELEVATOR_FIND",
                            "ELEVATOR_WAIT",
                            "ELEVATOR_BOARD",
                            "ELEVATOR_RIDING",
                        ):
                            ladders_det = LadderDetector.detect(img)
                        need_prompt = (
                            self._mine.state in ("ELEVATOR_WAIT", "ELEVATOR_BOARD", "LADDER_APPROACH", "LADDER_CLIMB")
                            or (cfg.auto_ladder and in_depths)
                        )
                        if need_prompt and not dark_now:
                            prompt_det = PromptDetector.detect(img)

                    # Skip ore detection during pure elevator/ladder transition states
                    if self._mine.state in (
                        "ELEVATOR_IDLE",
                        "ELEVATOR_FIND",
                        "ELEVATOR_WAIT",
                        "ELEVATOR_BOARD",
                        "ELEVATOR_RIDING",
                        "LADDER_CLIMB",
                    ):
                        cands = []
                    else:
                        cands = OreDetector.detect(img)
                    self._ores_detected = len(cands)

                    prev_state = self._mine.state
                    now_step = time.monotonic()
                    actions = self._mine.step(
                        img,
                        cands,
                        cam_moved,
                        now_step,
                        hud_state=hud_state,
                        elevator=elevator_det,
                        ladders=ladders_det,
                        prompt=prompt_det,
                        screen_dark=dark_now,
                    )
                    move_status = self._mine.last_status_text

                    if self._mine.state != prev_state:
                        self._maybe_save_mine_debug(img)
                        if self._mine.state == "MINE_WAIT":
                            self._ctx.log(
                                f"[AUTO MINE] Near ore — waiting {cfg.mine_wait_sec:.1f}s to mine..."
                            )
                        elif self._mine.state == "ELEVATOR_FIND":
                            self._ctx.log(
                                f"[AUTO ELEVATOR] Timer {hud_state.format_short()} — searching for Elevator..."
                            )
                        elif self._mine.state == "ELEVATOR_WAIT":
                            self._ctx.log(
                                f"[AUTO ELEVATOR] Elevator found — waiting at entrance ({hud_state.format_short()})..."
                            )
                        elif self._mine.state == "ELEVATOR_BOARD":
                            self._ctx.log("[AUTO ELEVATOR] Elevator OPEN — walking in to ride down!")
                        elif self._mine.state == "LADDER_APPROACH":
                            self._ctx.log("[AUTO ELEVATOR] Hidden Ladder spotted — moving to climb down!")

                    if self._mine.last_mined_event:
                        self._ctx.log(
                            f"[AUTO MINE] Finished ore #{self._mine.ores_mined} (visible ores: {len(cands)})."
                        )
                    if self._mine.last_elevator_ride_event:
                        self._ctx.log(
                            f"[AUTO ELEVATOR] Arrived at Depth {self._mine.current_depth} "
                            f"(total rides: {self._mine.elevators_ridden})."
                        )
                    if self._mine.last_ladder_event:
                        self._ctx.log(
                            f"[AUTO ELEVATOR] Climbed ladder to Depth {self._mine.current_depth} "
                            f"(total ladders: {self._mine.ladders_climbed})."
                        )
                    if self._mine.last_surface_return_event:
                        self._ctx.log("[AUTO ELEVATOR] Returned to Surface (Old Cave) — resuming normal mining.")
                    if self._mine.last_blacklist_reason:
                        self._ctx.log(
                            f"[AUTO MINE] Skipped ore ({self._mine.last_blacklist_reason})."
                        )

                    # 3. Execute emitted movement / camera / interact-key actions
                    did_move_or_rot = False
                    for act in actions:
                        if stop_event.is_set():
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
                            if stop_event.is_set():
                                break
                            if ok_m:
                                self._mine.notify_move(sux, suy, sdur)
                                pre_walk_frame = img
                                did_move_or_rot = True
                                if act.reason in ("approach", "detour", "approach_elevator", "approach_ladder") and (
                                    now_step - self._last_mine_approach_log
                                ) >= 2.5:
                                    self._last_mine_approach_log = now_step
                                    self._ctx.log(
                                        f"[AUTO MINE] {self._mine.last_status_text} -> {'+'.join(skeys)} ({sdur}ms)"
                                    )
                        elif act.kind == "hold":
                            self._ctx.controller.release_movement_keys()
                        elif act.kind == "press_key" and act.key:
                            self._ctx.controller.release_movement_keys()
                            tap_s = max(0.06, act.ms / 1000.0) if act.ms > 0 else 0.09
                            self._ctx.controller.press_key(act.key, tap_duration=tap_s, stop_event=stop_event)
                            self._ctx.log(f"[AUTO ELEVATOR] Pressed [{act.key.upper()}] ({act.reason}).")
                            pre_walk_frame = None
                        elif act.kind == "camera_overview":
                            scan_rect, _ = resolve_scan_rect(settings.scan_target)
                            self._ctx.controller.set_camera_overview(
                                center_xy=scan_rect.center if scan_rect else None,
                                stop_event=stop_event,
                            )
                            self._ctx.log("[AUTO ELEVATOR] Re-leveled Smart Camera overview for Depths.")
                            did_move_or_rot = True
                            pre_walk_frame = None
                        elif act.kind == "rotate" and act.dir:
                            rot_ms = max(120, act.ms)
                            if self._ctx.controller.rotate_camera(
                                act.dir, duration_ms=rot_ms, stop_event=stop_event
                            ):
                                self._mine.notify_camera_rotate(act.dir, rot_ms)
                                did_move_or_rot = True
                                pre_walk_frame = None
                        elif act.kind == "zoom":
                            self._ctx.controller.zoom_camera(
                                act.dir or "out",
                                duration_ms=max(120, act.ms),
                                stop_event=stop_event,
                            )
                            did_move_or_rot = True
                            pre_walk_frame = None

                    prev_frame = img

                    now_emit = time.monotonic()
                    if (
                        (now_emit - last_status_emit) >= 0.15
                        or self._mine.state != prev_state
                        or self._mine.last_mined_event
                        or self._mine.last_elevator_ride_event
                        or self._mine.last_ladder_event
                    ):
                        self._emit_mine_status(True, self._mine.last_status_text, move_status=move_status)
                        last_status_emit = now_emit

                    # Anti-AFK heartbeat
                    if (
                        not stop_event.is_set()
                        and settings.anti_afk_enabled
                        and (time.monotonic() - self._last_anti_afk) >= settings.anti_afk_interval_sec
                    ):
                        self._last_anti_afk = time.monotonic()
                        if not settings.only_when_roblox_focused or is_roblox_focused():
                            self._ctx.controller.press_key(settings.anti_afk_key, stop_event=stop_event)
                            self._ctx.log(f"[AUTO MINE] Anti-AFK heartbeat: pressed [{settings.anti_afk_key.upper()}]")

                    # Responsive cadence per state
                    elapsed_tick = time.monotonic() - t0
                    pause_sec = max(0.0, min(5.0, cfg.move_pause_ms / 1000.0))
                    if self._mine.state in ("ELEVATOR_BOARD", "LADDER_APPROACH", "LADDER_CLIMB"):
                        sleep_s = 0.05 if did_move_or_rot else max(0.05, 0.12 - elapsed_tick)
                    elif self._mine.state in ("MINE_WAIT", "ELEVATOR_IDLE", "ELEVATOR_WAIT", "ELEVATOR_RIDING"):
                        sleep_s = max(0.05, 0.18 - elapsed_tick)
                    elif self._mine.state == "APPROACH":
                        sleep_s = 0.06 if did_move_or_rot else max(0.05, 0.12 - elapsed_tick)
                    else:
                        sleep_s = (
                            max(0.12, min(0.45, pause_sec))
                            if did_move_or_rot
                            else max(0.10, 0.18 - elapsed_tick)
                        )
                    if not interruptible_sleep(sleep_s, stop_event):
                        break
        except Exception as exc:
            if not stop_event.is_set():
                self._ctx.log(f"[AUTO MINE] Error: {exc}")
        finally:
            self._ctx.controller.release_movement_keys()
            self._ores_detected = 0
            self._emit_mine_status(False, "Stopped", move_status="")
