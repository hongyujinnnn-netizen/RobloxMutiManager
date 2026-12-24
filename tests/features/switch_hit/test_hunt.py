"""Offline tests for Auto Monster Approach -> Engage -> Kill -> Next smart hunting."""

from __future__ import annotations

import ast
import json
import math
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from rbx_manager.features.switch_hit.config import SwitchHitConfig

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "monster"
FRAMES_DIR = FIXTURE_DIR / "frames"
LABELS = json.loads((FIXTURE_DIR / "labels.json").read_text(encoding="utf-8"))
VIDEO_PATH = FIXTURE_DIR / LABELS["video"]["file"]


def _center_px(cand, w: int, h: int) -> tuple[float, float]:
    """Convert a MonsterCandidate's normalized center (cx, cy in 0..1) to pixel coords."""
    return cand.cx * w, cand.cy * h


def _point_in_box(px: float, py: float, bbox: tuple[int, int, int, int]) -> bool:
    x1, y1, x2, y2 = bbox
    return (x1 <= px <= x2) and (y1 <= py <= y2)


def test_detect_static_monsters() -> None:
    from rbx_manager.vision.monsters import MonsterAppearanceDetector

    meta = LABELS["static_monsters_4_marked.jpg"]
    img = Image.open(FIXTURE_DIR / "static_monsters_4_marked.jpg").convert("RGB")
    w, h = img.size

    cands = MonsterAppearanceDetector.detect(img)
    tol_px = 0.04 * w

    matched_ids: list[str] = []
    for m in meta["monsters"]:
        mx, my = m["center"]
        if any(math.hypot(_center_px(c, w, h)[0] - mx, _center_px(c, w, h)[1] - my) <= tol_px for c in cands):
            matched_ids.append(m["id"])

    assert len(matched_ids) >= 3, (
        f"Expected >= 3 of 4 labelled monsters, matched {matched_ids}; "
        f"got {[(round(c.cx * w), round(c.cy * h), round(c.confidence, 2)) for c in cands]}"
    )

    # Zero detections inside forbidden regions (player, HUD, fence, ice floor, slate island)
    for c in cands:
        cx_px, cy_px = _center_px(c, w, h)
        # Ensure not landing on a red annotation circle ring
        r, g, b = img.getpixel((max(0, min(w - 1, int(round(cx_px)))), max(0, min(h - 1, int(round(cy_px))))))
        assert not (r > 200 and g < 80 and b < 80), f"Detection landed on red annotation at ({cx_px:.0f},{cy_px:.0f})"
        for reg in meta["forbidden_regions"]:
            assert not _point_in_box(cx_px, cy_px, tuple(reg["bbox"])), (
                f"False detection inside forbidden region '{reg['name']}' at ({cx_px:.0f},{cy_px:.0f})"
            )


def test_detect_engaged_monster() -> None:
    from rbx_manager.features.switch_hit.hunt import ENGAGE_RADIUS
    from rbx_manager.vision.monsters import MonsterAppearanceDetector

    meta = LABELS["frames"]["t03.0_engaged_adjacent.jpg"]
    img = Image.open(FRAMES_DIR / "t03.0_engaged_adjacent.jpg").convert("RGB")
    w, h = img.size
    tx, ty = meta["target_center"]

    cands = MonsterAppearanceDetector.detect(img)
    tol_px = 0.04 * w
    matches = [
        c for c in cands if math.hypot(_center_px(c, w, h)[0] - tx, _center_px(c, w, h)[1] - ty) <= tol_px
    ]
    assert matches, (
        f"Did not detect engaged monster near ({tx},{ty}); "
        f"got {[(round(c.cx * w), round(c.cy * h), round(c.dist_norm, 3)) for c in cands]}"
    )
    nearest = min(matches, key=lambda c: c.dist_norm)
    assert nearest.dist_norm <= ENGAGE_RADIUS, (
        f"Expected dist_norm <= {ENGAGE_RADIUS}, got {nearest.dist_norm:.3f}"
    )


@pytest.mark.parametrize("size", [(1280, 720), (1906, 984)])
def test_resolution_independent(size: tuple[int, int]) -> None:
    from rbx_manager.features.switch_hit.hunt import ENGAGE_RADIUS
    from rbx_manager.vision.monsters import MonsterAppearanceDetector

    rw, rh = size

    # 1. Resized static_monsters_4_marked.jpg still finds >= 3 of 4 and 0 forbidden
    meta = LABELS["static_monsters_4_marked.jpg"]
    ow, oh = meta["size"]
    img_static = Image.open(FIXTURE_DIR / "static_monsters_4_marked.jpg").convert("RGB").resize((rw, rh))
    cands = MonsterAppearanceDetector.detect(img_static)
    tol_px = 0.04 * rw
    sx, sy = rw / ow, rh / oh

    matched = 0
    for m in meta["monsters"]:
        mx, my = m["center"][0] * sx, m["center"][1] * sy
        if any(math.hypot(_center_px(c, rw, rh)[0] - mx, _center_px(c, rw, rh)[1] - my) <= tol_px for c in cands):
            matched += 1
    assert matched >= 3, f"At {size}, matched only {matched}/4 static monsters"

    for c in cands:
        cx_px, cy_px = _center_px(c, rw, rh)
        for reg in meta["forbidden_regions"]:
            bx1, by1, bx2, by2 = reg["bbox"]
            scaled_box = (bx1 * sx, by1 * sy, bx2 * sx, by2 * sy)
            assert not (scaled_box[0] <= cx_px <= scaled_box[2] and scaled_box[1] <= cy_px <= scaled_box[3]), (
                f"At {size}, false detection in '{reg['name']}' at ({cx_px:.0f},{cy_px:.0f})"
            )

    # 2. Resized engaged frame still detects monster within ENGAGE_RADIUS
    emeta = LABELS["frames"]["t03.0_engaged_adjacent.jpg"]
    eow, eoh = emeta["size"]
    img_eng = Image.open(FRAMES_DIR / "t03.0_engaged_adjacent.jpg").convert("RGB").resize((rw, rh))
    ecands = MonsterAppearanceDetector.detect(img_eng)
    tx, ty = emeta["target_center"][0] * rw / eow, emeta["target_center"][1] * rh / eoh
    ematches = [c for c in ecands if math.hypot(_center_px(c, rw, rh)[0] - tx, _center_px(c, rw, rh)[1] - ty) <= tol_px]
    assert ematches and min(c.dist_norm for c in ematches) <= ENGAGE_RADIUS


def test_tracker_stickiness_rotation_and_blacklist() -> None:
    from rbx_manager.vision.monsters import MonsterCandidate, TargetTracker

    tracker = TargetTracker()
    c1 = MonsterCandidate(0.55, 0.35, (0.53, 0.32, 0.57, 0.38), 0.002, 0.16, 0.09, -0.14, 0.8, 1.0)
    c2 = MonsterCandidate(0.40, 0.35, (0.38, 0.32, 0.42, 0.38), 0.002, 0.22, -0.18, -0.14, 0.7, 1.0)

    sel = tracker.select([c1, c2], now=1.0)
    assert sel is not None and sel.cx == pytest.approx(0.55)
    tid = tracker.track_id

    # Stickiness: another slightly closer candidate should not steal lock when < 40% closer
    c_other = MonsterCandidate(0.35, 0.45, (0.33, 0.42, 0.37, 0.48), 0.002, 0.13, -0.13, -0.04, 0.8, 1.0)
    sel2 = tracker.select([c1, c_other], now=1.2, engaged=False)
    assert sel2 is not None and tracker.track_id == tid

    # While engaged, even a much closer candidate must not steal lock
    c_very_close = MonsterCandidate(0.48, 0.48, (0.46, 0.45, 0.50, 0.51), 0.002, 0.04, -0.04, -0.01, 0.9, 1.0)
    sel3 = tracker.select([c1, c_very_close], now=1.4, engaged=True)
    assert sel3 is not None and tracker.track_id == tid

    # Lost grace: survives 2 missing frames, unlocks on 3rd (LOST_GRACE=3)
    assert tracker.select([], now=1.6) is not None
    assert tracker.select([], now=1.8) is not None
    assert tracker.select([], now=2.0) is None
    assert tracker.locked is None

    # Blacklist skips bearing until expiry
    tracker.select([c1], now=3.0)
    tracker.blacklist_locked(now=3.1)
    assert tracker.select([c1], now=3.5) is None
    assert tracker.select([c1], now=30.0) is not None


def test_kill_confirmer_rules_and_cooldown() -> None:
    from rbx_manager.vision.monsters import KillConfirmer, MonsterCandidate

    kc = KillConfirmer()
    # Synthetic frames (320x180)
    base = np.full((180, 320, 3), 210, dtype=np.uint8)
    # Draw white radial flash near target bbox (0.45, 0.35, 0.55, 0.45)
    flash = base.copy()
    flash[55:95, 130:190] = 252
    # Draw purple orb near target
    orb = base.copy()
    orb[65:80, 150:170] = (140, 50, 220)

    tgt = MonsterCandidate(0.50, 0.40, (0.47, 0.37, 0.53, 0.43), 0.003, 0.09, 0.0, -0.09, 0.9, 0.5)

    # Single weak cue (flash alone) should NOT trigger immediate kill
    ev1 = kc.update(Image.fromarray(flash), Image.fromarray(base), tgt, lost_frames=0, cam_moved=False, player_moved=False, now=1.0, active_combat=True)
    assert ev1 is None

    # Purple orb within 1.5s after flash triggers confirmed kill!
    ev2 = kc.update(Image.fromarray(orb), Image.fromarray(flash), tgt, lost_frames=1, cam_moved=False, player_moved=False, now=1.4, active_combat=True)
    assert ev2 is not None and "orb" in ev2.cues

    # Cooldown 0.8s suppresses duplicate kill immediately after
    ev3 = kc.update(Image.fromarray(orb), Image.fromarray(orb), tgt, lost_frames=2, cam_moved=False, player_moved=False, now=1.8, active_combat=True)
    assert ev3 is None


@pytest.fixture(scope="module")
def video_replay_result():
    from tests.replay_video import replay_video

    return replay_video(VIDEO_PATH, out_dir=None)


def test_kill_confirm_on_video(video_replay_result) -> None:
    res = video_replay_result
    expected_ts = LABELS["video"]["kill_timestamps"]
    tol = LABELS["video"]["kill_tolerance_sec"]
    detected = [ev.t for ev in res.kills]

    matched_detected: set[int] = set()
    for exp_t in expected_ts:
        found_idx = None
        for idx, det_t in enumerate(detected):
            if idx not in matched_detected and abs(det_t - exp_t) <= tol:
                found_idx = idx
                break
        assert found_idx is not None, (
            f"Expected kill near t={exp_t:.1f}s (±{tol}s), got kills={[(round(k.t,2), k.cues) for k in res.kills]}"
        )
        matched_detected.add(found_idx)

    false_kills = len(detected) - len(matched_detected)
    assert false_kills <= 1, (
        f"Too many false kills ({false_kills}); kills={[(round(k.t,2), k.cues) for k in res.kills]}"
    )


def test_no_backaway_while_engaged(video_replay_result) -> None:
    from rbx_manager.features.switch_hit.hunt import MICRO_STEP_MS

    res = video_replay_result
    t_start, t_end = LABELS["video"]["engage_window"]
    window_steps = [s for s in res.steps if t_start <= s.t <= t_end]
    assert window_steps, "No replay steps in engage window"

    engage_steps = [s for s in window_steps if s.state == "ENGAGE"]
    assert len(engage_steps) >= int(len(window_steps) * 0.85), (
        f"Expected ENGAGE throughout [{t_start}, {t_end}], got states: "
        f"{[(round(s.t, 2), s.state) for s in window_steps]}"
    )

    for s in window_steps:
        for act in s.actions:
            if act.kind == "move":
                assert act.ms <= MICRO_STEP_MS, (
                    f"Non-micro move during engage at t={s.t:.2f}s: {act}"
                )
            assert act.kind != "rotate", f"Unexpected camera rotate while engaged at t={s.t:.2f}s: {act}"


def test_replay_search_during_idle_window(video_replay_result) -> None:
    res = video_replay_result
    t_start, t_end = LABELS["video"]["idle_window"]
    idle_steps = [s for s in res.steps if t_start <= s.t <= t_end]
    assert idle_steps
    search_steps = [s for s in idle_steps if s.state == "SEARCH"]
    assert len(search_steps) >= int(len(idle_steps) * 0.8), (
        f"Expected mostly SEARCH during [{t_start}, {t_end}], got {[(round(s.t,2), s.state, s.target) for s in idle_steps]}"
    )


def test_hunt_state_machine_transitions_and_blacklist() -> None:
    from rbx_manager.features.switch_hit.hunt import HuntStateMachine
    from rbx_manager.vision.monsters import MonsterCandidate

    base = Image.fromarray(np.full((180, 320, 3), 210, dtype=np.uint8))
    sm = HuntStateMachine(engage_radius=0.11, engage_max_sec=3.0, loot_pause_ms=300)

    # 1. SEARCH with no candidates -> rotate sweep
    acts = sm.step(base, None, [], None, False, now=0.0)
    assert sm.state == "SEARCH" and acts[0].kind == "rotate"

    # 2. Target far -> APPROACH with decelerating pulse
    far = MonsterCandidate(0.55, 0.25, (0.52, 0.22, 0.58, 0.28), 0.002, 0.25, 0.09, -0.24, 0.8, 1.0)
    acts = sm.step(base, base, [far], None, False, now=0.5)
    assert sm.state == "APPROACH" and acts[0].kind == "move"

    # 3. Target arrives inside ENGAGE_RADIUS -> ENGAGE (Hold + Aim)
    near = MonsterCandidate(0.51, 0.41, (0.48, 0.38, 0.54, 0.44), 0.004, 0.08, 0.02, -0.08, 0.9, 1.0)
    acts = sm.step(base, base, [near], None, False, now=1.0)
    assert sm.state == "ENGAGE"
    assert any(a.kind == "hold" for a in acts)
    assert any(a.kind == "aim" for a in acts)

    # 4. Timeout after ENGAGE_MAX_SEC -> blacklist -> SEARCH
    acts = sm.step(base, base, [near], None, False, now=4.5)
    assert sm.state == "SEARCH" and sm.last_blacklist_reason is not None
    # Same target is ignored while blacklisted
    sm.step(base, base, [near], None, False, now=5.0)
    assert sm.state == "SEARCH"


def test_legacy_mode_and_debug_overlay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading
    from rbx_manager.farm.base import TaskContext
    from rbx_manager.features.switch_hit.task import SwitchHitTask

    class _DummyCtrl:
        def hold_movement_keys(self, *_a, **_kw):
            return True

        def release_movement_keys(self):
            pass

        def rotate_camera(self, *_a, **_kw):
            return True

        def move_cursor(self, x: int, y: int) -> None:
            pass

        def release_all(self, *_a, **_kw):
            pass

    ctx = TaskContext(
        controller=_DummyCtrl(),
        stop_event=threading.Event(),
        input_paused=threading.Event(),
        lock=threading.Lock(),
        emit_status=lambda *_a, **_kw: None,
        log=lambda _m: None,
        stats={},
        get_settings=lambda: None,
    )
    task = SwitchHitTask(ctx)
    cfg_legacy = SwitchHitConfig.from_dict({"hunt_mode": "legacy", "move_mode": "auto_monster"})
    assert cfg_legacy.hunt_mode == "legacy"

    # Verify RMM_HUNT_DEBUG=1 dumps overlay PNG without raising
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RMM_HUNT_DEBUG", "1")
    img = Image.fromarray(np.full((180, 320, 3), 220, dtype=np.uint8))
    task._maybe_save_hunt_debug(img)
    saved = list((tmp_path / "data" / "debug").glob("hunt_*.png"))
    assert len(saved) == 1


def test_idle_no_phantom_ice_targets() -> None:
    from rbx_manager.vision.monsters import MonsterAppearanceDetector

    meta = LABELS["frames"]["t11.0_idle_no_monster.jpg"]
    img = Image.open(FRAMES_DIR / "t11.0_idle_no_monster.jpg").convert("RGB")
    w, h = img.size
    ice_box = tuple(meta["ice_floor_bbox"])
    cands = MonsterAppearanceDetector.detect(img)
    for c in cands:
        cx_px, cy_px = _center_px(c, w, h)
        assert not _point_in_box(cx_px, cy_px, ice_box), (
            f"Phantom target on ice floor in t11.0 at ({cx_px:.0f},{cy_px:.0f})"
        )


def test_detector_and_hunt_step_perf() -> None:
    from rbx_manager.features.switch_hit.hunt import HuntStateMachine
    from rbx_manager.vision.monsters import MonsterAppearanceDetector
    from rbx_manager.vision.obstacles import ObstacleMap

    img1 = Image.open(FRAMES_DIR / "t03.0_engaged_adjacent.jpg").convert("RGB")
    img2 = Image.open(FRAMES_DIR / "t04.5_engaged_hitting.jpg").convert("RGB")

    # Warm-up
    MonsterAppearanceDetector.detect(img1)
    omap = ObstacleMap.build(img1)
    sm = HuntStateMachine()
    sm.step(img1, None, MonsterAppearanceDetector.detect(img1), omap, False, now=0.0)

    det_times: list[float] = []
    step_times: list[float] = []
    for i in range(6):
        cur = img2 if i % 2 else img1
        prev = img1 if i % 2 else img2
        t0 = time.perf_counter()
        cands = MonsterAppearanceDetector.detect(cur)
        det_ms = (time.perf_counter() - t0) * 1000.0
        det_times.append(det_ms)

        t1 = time.perf_counter()
        sm.step(cur, prev, cands, omap, False, now=1.0 + i * 0.2)
        step_ms = (time.perf_counter() - t1) * 1000.0
        step_times.append(det_ms + step_ms)

    avg_det = sum(det_times) / len(det_times)
    avg_step = sum(step_times) / len(step_times)
    assert avg_det <= 15.0, f"Detector too slow at 1906x984: avg={avg_det:.1f}ms ({[round(x,1) for x in det_times]})"
    assert avg_step <= 30.0, f"Full hunt step too slow: avg={avg_step:.1f}ms ({[round(x,1) for x in step_times]})"


def test_old_profile_loads_hunt_defaults() -> None:
    old_data = {
        "enabled": True,
        "move_mode": "auto_monster",
        "smart_camera": True,
        "avoid_landmarks": True,
        "landmark_safe_distance": 40,
    }
    cfg = SwitchHitConfig.from_dict(old_data)
    assert cfg.engage_radius == pytest.approx(0.11)
    assert cfg.engage_max_sec == pytest.approx(10.0)
    assert cfg.loot_pause_ms == 350
    assert cfg.aim_cursor_at_target is True
    assert cfg.hunt_mode == "engage"

    # Clamping + legacy mode
    assert SwitchHitConfig.from_dict({"engage_radius": 0.01}).engage_radius == pytest.approx(0.05)
    assert SwitchHitConfig.from_dict({"engage_radius": 0.90}).engage_radius == pytest.approx(0.25)
    assert SwitchHitConfig.from_dict({"engage_max_sec": 1.0}).engage_max_sec == pytest.approx(3.0)
    assert SwitchHitConfig.from_dict({"engage_max_sec": 99.0}).engage_max_sec == pytest.approx(30.0)
    assert SwitchHitConfig.from_dict({"loot_pause_ms": -50}).loot_pause_ms == 0
    assert SwitchHitConfig.from_dict({"loot_pause_ms": 9999}).loot_pause_ms == 2000
    assert SwitchHitConfig.from_dict({"hunt_mode": "legacy"}).hunt_mode == "legacy"
    assert SwitchHitConfig.from_dict({"hunt_mode": "bogus"}).hunt_mode == "engage"


def test_no_direct_hold_movement_keys_outside_safe_move() -> None:
    engine_path = (
        Path(__file__).resolve().parents[3]
        / "src"
        / "rbx_manager"
        / "features"
        / "switch_hit"
        / "task.py"
    )
    tree = ast.parse(engine_path.read_text(encoding="utf-8"))

    bad_calls: list[tuple[str, int]] = []

    class _Visitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self._func_stack: list[str] = []

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            self._func_stack.append(node.name)
            self.generic_visit(node)
            self._func_stack.pop()

        def visit_Call(self, node: ast.Call) -> None:
            if isinstance(node.func, ast.Attribute) and node.func.attr == "hold_movement_keys":
                cur_fn = self._func_stack[-1] if self._func_stack else "<module>"
                if cur_fn != "_safe_move":
                    bad_calls.append((cur_fn, node.lineno))
            self.generic_visit(node)

    _Visitor().visit(tree)
    assert not bad_calls, f"Direct hold_movement_keys calls outside _safe_move: {bad_calls}"


def _clean_red_annotations(img: Image.Image) -> Image.Image:
    import cv2

    arr = np.array(img.convert("RGB"))
    red = (arr[:, :, 0] > 165) & (arr[:, :, 1] < 85) & (arr[:, :, 2] < 85)
    red_u8 = cv2.dilate(red.astype(np.uint8) * 255, np.ones((5, 5), np.uint8))
    cleaned = cv2.inpaint(cv2.cvtColor(arr, cv2.COLOR_RGB2BGR), red_u8, 3, cv2.INPAINT_TELEA)
    return Image.fromarray(cv2.cvtColor(cleaned, cv2.COLOR_BGR2RGB))


def test_rejects_snowflake_and_snow_ledges_user_fixture() -> None:
    from rbx_manager.vision.monsters import MonsterAppearanceDetector
    from rbx_manager.vision.obstacles import ObstacleMap

    fp_path = FIXTURE_DIR / "false_pos_snowflake_particle.jpg"
    raw = Image.open(fp_path).convert("RGB")
    cleaned = _clean_red_annotations(raw)
    w, h = raw.size

    # Forbidden snow/snowflake spots from user screenshot (circled snowflake + snow-ledge corners)
    forbidden_pts = [
        ("circled_snowflake", (459, 164), 32),
        ("snow_ledge_corner_near_player", (485, 299), 32),
        ("snow_ledge_above_snowflake", (449, 126), 28),
        ("pine_snow_edge", (428, 102), 28),
        ("snow_cliff_corner_lower", (388, 370), 28),
        ("snow_cliff_left_upper", (128, 200), 28),
        ("snow_cliff_left_lower", (81, 381), 28),
    ]

    for tag, img in (("raw", raw), ("cleaned", cleaned)):
        omap = ObstacleMap.build(img)
        for mode_name, cands in (
            ("no_omap", MonsterAppearanceDetector.detect(img, omap=None)),
            ("with_omap", MonsterAppearanceDetector.detect(img, omap=omap)),
        ):
            for c in cands:
                cx_px, cy_px = _center_px(c, w, h)
                for fname, (fx, fy), rad in forbidden_pts:
                    assert math.hypot(cx_px - fx, cy_px - fy) > rad, (
                        f"Snow/snowflake false positive ({fname}) in {tag}/{mode_name} at "
                        f"({cx_px:.0f},{cy_px:.0f}), conf={c.confidence:.2f}, hp={c.hp_fill}"
                    )

    # Real open-floor golems in the same screenshot are still detected
    cands_clean = MonsterAppearanceDetector.detect(cleaned, omap=None)
    for gx, gy in ((513, 97), (776, 144)):
        assert any(math.hypot(_center_px(c, w, h)[0] - gx, _center_px(c, w, h)[1] - gy) <= 30 for c in cands_clean), (
            f"Missed real golem at ({gx},{gy}) in cleaned false_pos_snowflake_particle.jpg"
        )


def test_rejects_spinning_snowflake_in_nogo_fixture() -> None:
    from rbx_manager.vision.monsters import MonsterAppearanceDetector

    nogo_03 = Path(__file__).resolve().parents[2] / "unit" / "fixtures" / "nogo" / "03_brazier_stairs_side_far.jpg"
    cleaned = _clean_red_annotations(Image.open(nogo_03).convert("RGB"))
    w, h = cleaned.size
    cands = MonsterAppearanceDetector.detect(cleaned, omap=None)
    for c in cands:
        cx_px, cy_px = _center_px(c, w, h)
        assert math.hypot(cx_px - 96, cy_px - 93) > 40, (
            f"Spinning snowflake at (96,93) falsely detected at ({cx_px:.0f},{cy_px:.0f}), "
            f"conf={c.confidence:.2f}, hp={c.hp_fill}"
        )


def test_rejects_falling_snowflake_and_cyan_drop_in_motion() -> None:
    from rbx_manager.vision.monsters import MonsterAppearanceDetector, MonsterDetector

    base_img = _clean_red_annotations(
        Image.open(FIXTURE_DIR / "false_pos_snowflake_particle.jpg").convert("RGB")
    )
    base = np.array(base_img)

    # Extract real falling snowflake sprite from nogo/03 (96, 93)
    src03 = np.array(
        Image.open(Path(__file__).resolve().parents[2] / "unit" / "fixtures" / "nogo" / "03_brazier_stairs_side_far.jpg").convert("RGB")
    )
    sf = src03[77:109, 82:114]
    lum_sf = 0.299 * sf[:, :, 0] + 0.587 * sf[:, :, 1] + 0.114 * sf[:, :, 2]
    alpha = np.clip((lum_sf - 150.0) / 85.0, 0.0, 1.0)[:, :, None]

    # 1. Falling white snowflake drifting across dark grey slate path
    f1 = base.copy()
    f2 = base.copy()
    for arr, (px, py) in ((f1, (560, 260)), (f2, (540, 305))):
        roi = arr[py - 16 : py + 16, px - 16 : px + 16].astype(np.float32)
        arr[py - 16 : py + 16, px - 16 : px + 16] = np.clip(
            roi * (1.0 - alpha) + sf.astype(np.float32) * alpha, 0, 255
        ).astype(np.uint8)
    pil1, pil2 = Image.fromarray(f1), Image.fromarray(f2)
    mc, cam = MonsterAppearanceDetector._detect_motion_candidates(pil1, pil2)
    assert not cam and len(mc) == 0, f"Falling snowflake triggered motion candidates: {mc}"
    tgt, cam_leg, _, _, _ = MonsterDetector.scan_frame(pil1, pil2)
    assert not cam_leg and tgt is None, f"Falling snowflake triggered legacy scan_frame: {tgt}"

    # 2. Vivid turquoise snowflake collectible drop moving on slate
    d1 = base.copy()
    d2 = base.copy()
    for arr, (px, py) in ((d1, (565, 290)), (d2, (565, 325))):
        arr[py - 8 : py + 8, px - 8 : px + 8] = (72, 185, 200)
    dp1, dp2 = Image.fromarray(d1), Image.fromarray(d2)
    mc_d, cam_d = MonsterAppearanceDetector._detect_motion_candidates(dp1, dp2)
    assert not cam_d and len(mc_d) == 0, f"Turquoise snowflake drop triggered motion candidates: {mc_d}"
    tgt_d, _, _, _, _ = MonsterDetector.scan_frame(dp1, dp2)
    assert tgt_d is None, f"Turquoise snowflake drop triggered legacy scan_frame: {tgt_d}"

    # 3. Positive control: a real moving icy golem arriving on snow IS still detected by motion
    st = np.array(Image.open(FIXTURE_DIR / "static_monsters_4_marked.jpg").convert("RGB"))
    golem_patch = st[191:219, 172:200]  # 28x28 real golem
    snow_bg = np.full((529, 1024, 3), (222, 235, 248), dtype=np.uint8)
    m1 = snow_bg.copy()
    m2 = snow_bg.copy()
    m1[200:228, 340:368] = golem_patch
    m2[200:228, 395:423] = golem_patch
    mc_real, cam_r = MonsterAppearanceDetector._detect_motion_candidates(
        Image.fromarray(m1), Image.fromarray(m2)
    )
    assert not cam_r and len(mc_real) >= 1, "Real moving golem on snow should still be detected by motion"


def test_engine_switch_hit_starts_runs_updates_and_stops_without_deadlock() -> None:
    from unittest.mock import MagicMock
    from rbx_manager.models import AppSettings
    from rbx_manager.farm.engine import FarmEngine

    ctrl = MagicMock()
    logs: list[str] = []
    statuses = []
    engine = FarmEngine(
        controller=ctrl,
        on_log=logs.append,
        on_status=statuses.append,
    )
    sh_cfg = SwitchHitConfig(
        enabled=True,
        slots=["1", "3"],
        equip_delay_ms=10,
        switch_delay_ms=10,
    )
    settings = AppSettings(
        only_when_roblox_focused=False,
        auto_focus_roblox_on_start=False,
        anti_afk_enabled=False,
    )

    started = engine.start(
        {"switch_hit": sh_cfg},
        None,
        settings,
        active_task="switch_hit",
    )
    assert started is True

    try:
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not (
            ctrl.press_key.called and ctrl.click_in_place.called
        ):
            time.sleep(0.02)

        assert any(msg.startswith("STARTED:") for msg in logs), f"Missing STARTED log: {logs}"
        assert ctrl.press_key.called, "SwitchHitTask did not press any hotbar key"
        assert ctrl.click_in_place.called, "SwitchHitTask did not perform hit click"
        assert any(st.running and st.task_mode == "switch_hit" for st in statuses)

        # Live config update must acquire lock immediately without deadlocking
        sh_updated = SwitchHitConfig(
            enabled=True,
            slots=["1", "4"],
            equip_delay_ms=10,
            switch_delay_ms=10,
        )
        t_upd = time.monotonic()
        engine.update_config(
            {"switch_hit": sh_updated},
            None,
            settings,
            active_task="switch_hit",
        )
        assert (time.monotonic() - t_upd) < 0.5
    finally:
        t_stop = time.monotonic()
        engine.stop()
        assert (time.monotonic() - t_stop) < 1.0
        assert engine._thread is None


