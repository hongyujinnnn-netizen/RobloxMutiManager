"""Offline tests for Auto Mine ore detection, state machine, config, and engine integration."""

from __future__ import annotations

import ast
import json
import math
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from PIL import Image

from rbx_manager.models import (
    AppSettings,
    Rect,
)
from rbx_manager.features.switch_hit.config import SwitchHitConfig
from rbx_manager.features.auto_mine.config import AUTO_MINE_WAIT_PRESETS, AutoMineConfig
from rbx_manager.features.auto_mine.detector import OreCandidate, OreDetector
from rbx_manager.features.auto_mine.state_machine import MINE_RADIUS, MineStateMachine

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "ore"
NOGO_DIR = Path(__file__).resolve().parents[2] / "unit" / "fixtures" / "nogo"
MONSTER_DIR = (
    Path(__file__).resolve().parents[2]
    / "features"
    / "switch_hit"
    / "fixtures"
    / "monster"
)

# Normalized centers of the 5 primary highlighted ores in ores_annotated.jpg
ANNOTATED_ORE_CENTERS = [
    (0.551, 0.407),
    (0.582, 0.566),
    (0.592, 0.309),
    (0.376, 0.380),
    (0.333, 0.492),
]

# Regions that must NEVER produce ore detections in ores_annotated.jpg
ANNOTATED_FORBIDDEN_BOXES = [
    ("right_lantern", (0.70, 0.48, 0.78, 0.64)),
    ("left_lantern", (0.21, 0.32, 0.28, 0.46)),
    ("cyan_floor_crack", (0.14, 0.68, 0.42, 0.90)),
    ("shop_index_hud", (0.00, 0.39, 0.11, 0.62)),
    ("leaderboard_hud", (0.82, 0.00, 1.00, 0.28)),
]


def _make_blank_frame(w: int = 960, h: int = 540, color: tuple[int, int, int] = (35, 85, 165)) -> Image.Image:
    return Image.new("RGB", (w, h), color)


def _cand(
    dx: float,
    dy: float,
    *,
    aspect: float = 16.0 / 9.0,
    area: float = 0.001,
    conf: float = 0.85,
) -> OreCandidate:
    cx = 0.50 + dx / aspect
    cy = 0.50 + dy
    return OreCandidate(
        cx=cx,
        cy=cy,
        bbox=(max(0.0, cx - 0.02), max(0.0, cy - 0.02), min(1.0, cx + 0.02), min(1.0, cy + 0.02)),
        area=area,
        dist_norm=math.hypot(dx, dy),
        dx_norm=dx,
        dy_norm=dy,
        confidence=conf,
    )


# ------------------------------------------------------------------
# Pure module boundary check
# ------------------------------------------------------------------


def test_mining_module_is_pure() -> None:
    repo_root = Path(__file__).resolve().parents[3]
    am_dir = repo_root / "src" / "rbx_manager" / "features" / "auto_mine"
    forbidden = {
        "mss",
        "win32gui",
        "win32api",
        "pynput",
        "core.capture",
        "core.input_controller",
        "core.window_manager",
        "rbx_manager.platform.capture",
        "rbx_manager.platform.input_controller",
        "rbx_manager.platform.window_manager",
    }
    for fname in ("detector.py", "state_machine.py"):
        src = (am_dir / fname).read_text(encoding="utf-8")
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name not in forbidden, f"Forbidden import in auto_mine/{fname}: {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module not in forbidden, f"Forbidden import-from in auto_mine/{fname}: {node.module}"


# ------------------------------------------------------------------
# OreDetector tests
# ------------------------------------------------------------------


def test_detect_annotated_ores_and_reject_lanterns() -> None:
    img = Image.open(FIXTURE_DIR / "ores_annotated.jpg").convert("RGB")
    cands = OreDetector.detect(img)

    matched = 0
    for tx, ty in ANNOTATED_ORE_CENTERS:
        if any(math.hypot(c.cx - tx, c.cy - ty) <= 0.035 for c in cands):
            matched += 1

    assert matched == 5, f"Expected all 5 main ores, matched {matched}; got {[(round(c.cx,3), round(c.cy,3)) for c in cands]}"
    assert cands == sorted(cands, key=lambda c: c.dist_norm)

    for c in cands:
        for name, (x1, y1, x2, y2) in ANNOTATED_FORBIDDEN_BOXES:
            assert not (x1 <= c.cx <= x2 and y1 <= c.cy <= y2), (
                f"False positive inside '{name}' at ({c.cx:.3f}, {c.cy:.3f})"
            )


@pytest.mark.parametrize("size", [(800, 450), (1280, 720), (1920, 1080)])
def test_ore_detector_resolution_independent(size: tuple[int, int]) -> None:
    img = Image.open(FIXTURE_DIR / "ores_annotated.jpg").convert("RGB").resize(size)
    cands = OreDetector.detect(img)
    matched = sum(
        1
        for tx, ty in ANNOTATED_ORE_CENTERS
        if any(math.hypot(c.cx - tx, c.cy - ty) <= 0.04 for c in cands)
    )
    assert matched >= 5, f"At {size}, matched only {matched}/5 ores"


def test_detect_video_mining_sequence() -> None:
    far_img = Image.open(FIXTURE_DIR / "t00.0_approach_far.jpg").convert("RGB")
    adj_img = Image.open(FIXTURE_DIR / "t01.0_mining_adjacent.jpg").convert("RGB")
    act_img = Image.open(FIXTURE_DIR / "t02.0_mining_active.jpg").convert("RGB")
    brk_img = Image.open(FIXTURE_DIR / "t03.5_ore_broken_next.jpg").convert("RGB")

    far_ores = OreDetector.detect(far_img)
    assert len(far_ores) >= 7
    assert far_ores[0].dist_norm > MINE_RADIUS

    adj_ores = OreDetector.detect(adj_img)
    assert adj_ores and adj_ores[0].dist_norm <= MINE_RADIUS

    act_ores = OreDetector.detect(act_img)
    assert act_ores and act_ores[0].dist_norm <= MINE_RADIUS

    brk_ores = OreDetector.detect(brk_img)
    assert len(brk_ores) >= 5
    # The mined ore next to player is gone; next nearest ore is farther than MINE_RADIUS
    assert brk_ores[0].dist_norm > MINE_RADIUS
    assert math.hypot(brk_ores[0].cx - 0.438, brk_ores[0].cy - 0.412) <= 0.03


def test_ore_detector_zero_false_positives_on_snow_biome() -> None:
    neg_paths = sorted(NOGO_DIR.glob("*.jpg")) + [MONSTER_DIR / "static_monsters_4_marked.jpg"]
    assert len(neg_paths) >= 10
    for path in neg_paths:
        img = Image.open(path).convert("RGB")
        cands = OreDetector.detect(img)
        assert not cands, f"Unexpected ore FP in {path.name}: {[(round(c.cx,3), round(c.cy,3)) for c in cands]}"


@pytest.mark.parametrize(
    ("expected_color", "vein_rgb"),
    [
        ("gold", (255, 198, 84)),
        ("red", (255, 78, 72)),
        ("green", (172, 255, 186)),
        ("cyan", (179, 252, 255)),
        ("purple", (205, 110, 255)),
    ],
)
def test_ore_detector_detects_all_ore_colors_with_cream_outline(
    expected_color: str,
    vein_rgb: tuple[int, int, int],
) -> None:
    from PIL import ImageDraw

    frame = _make_blank_frame(960, 540, color=(55, 96, 168))
    draw = ImageDraw.Draw(frame)
    cx, cy, rx, ry = 480, 270, 32, 26
    # Pale cream/yellow highlight outline matching in-game Roblox Highlight
    draw.ellipse([cx - rx - 3, cy - ry - 3, cx + rx + 3, cy + ry + 3], fill=(235, 227, 182))
    # Dark blue-slate rock dome
    draw.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=(24, 54, 110))
    # Glowing mineral veins inside the rock
    draw.line([cx - 18, cy - 8, cx, cy - 2, cx + 16, cy - 10], fill=vein_rgb, width=3)
    draw.line([cx - 10, cy + 12, cx + 4, cy + 2, cx + 18, cy + 9], fill=vein_rgb, width=3)
    draw.ellipse([cx - 5, cy - 16, cx + 3, cy - 10], fill=vein_rgb)

    cands = OreDetector.detect(frame)
    assert len(cands) == 1, f"Expected 1 {expected_color} ore, got {cands}"
    assert cands[0].ore_color == expected_color
    assert math.hypot(cands[0].cx - 0.50, cands[0].cy - 0.50) <= 0.02


def test_ore_detector_depths_multi_color_and_rejects_prompts_and_ladder() -> None:
    elv_dir = Path(__file__).resolve().parent / "fixtures" / "elevator"

    # Depth 2 has cyan, green, and gold ores plus an [E] Talk prompt at (0.472, 0.415)
    d2 = Image.open(elv_dir / "depth2_prompt_flint.jpg").convert("RGB")
    d2_ores = OreDetector.detect(d2)
    d2_colors = {c.ore_color for c in d2_ores}
    assert {"cyan", "green", "gold"}.issubset(d2_colors), f"Missing ore colors in depth2: {d2_ores}"
    assert not any(math.hypot(c.cx - 0.472, c.cy - 0.415) <= 0.03 for c in d2_ores), (
        f"[E] prompt false positive in depth2: {d2_ores}"
    )

    # Elevator prompt frame has red ore at (0.883, 0.381), cyan ores, and [E] prompt at (0.480, 0.485)
    ep = Image.open(elv_dir / "elevator_prompt_ride.jpg").convert("RGB")
    ep_ores = OreDetector.detect(ep)
    assert any(c.ore_color == "red" and math.hypot(c.cx - 0.883, c.cy - 0.381) <= 0.03 for c in ep_ores), (
        f"Red ore missed in elevator_prompt_ride: {ep_ores}"
    )
    assert not any(math.hypot(c.cx - 0.480, c.cy - 0.485) <= 0.03 for c in ep_ores), (
        f"[E] prompt false positive in elevator_prompt_ride: {ep_ores}"
    )

    # Depth 1 ladder frame must reject the ladder well at (0.528, 0.227) and player at (0.512, 0.439)
    d1 = Image.open(elv_dir / "depth1_ladder_visible.jpg").convert("RGB")
    d1_ores = OreDetector.detect(d1)
    assert not any(math.hypot(c.cx - 0.528, c.cy - 0.227) <= 0.03 for c in d1_ores), (
        f"Ladder well false positive in depth1: {d1_ores}"
    )
    assert not any(math.hypot(c.cx - 0.512, c.cy - 0.439) <= 0.03 for c in d1_ores), (
        f"Player false positive in depth1: {d1_ores}"
    )


# ------------------------------------------------------------------
# MineStateMachine tests
# ------------------------------------------------------------------


def test_state_machine_approach_wait_and_chain_to_next() -> None:
    frame = _make_blank_frame()
    sm = MineStateMachine(mine_wait_sec=2.5, mine_radius=0.09, smart_camera=True)

    ore_a_far = _cand(0.02, -0.22)
    ore_b = _cand(-0.28, -0.10)

    # Tick 0: SEARCH -> APPROACH ore_a (W forward)
    acts = sm.step(frame, [ore_a_far, ore_b], cam_moved=False, now=0.0)
    assert sm.state == "APPROACH"
    assert acts[0].kind == "move"
    assert "W" in acts[0].keys

    # Tick 1: Decelerated closer step
    ore_a_mid = _cand(0.02, -0.12)
    acts_mid = sm.step(frame, [ore_a_mid, ore_b], cam_moved=False, now=0.35)
    assert sm.state == "APPROACH"
    assert acts_mid[0].kind == "move"
    assert acts_mid[0].ms < acts[0].ms  # decelerates near mine_radius

    # Tick 2: Arrived within mine_radius -> MINE_WAIT (hold still, no movement)
    ore_a_near = _cand(0.04, -0.02)
    acts_arr = sm.step(frame, [ore_a_near, ore_b], cam_moved=False, now=0.70)
    assert sm.state == "MINE_WAIT"
    assert acts_arr[0].kind == "hold"

    # Tick 3 (1.5s elapsed < 2.5s): Even if ore flickers out, stays in MINE_WAIT when early_leave=False
    acts_wait = sm.step(frame, [ore_b], cam_moved=False, now=2.20)
    assert sm.state == "MINE_WAIT"
    assert acts_wait[0].kind == "hold"
    assert sm.ores_mined == 0

    # Tick 4 (2.6s elapsed >= 2.5s): Finishes ore A, increments ores_mined, immediately approaches ore B!
    acts_next = sm.step(frame, [ore_a_near, ore_b], cam_moved=False, now=3.30)
    assert sm.ores_mined == 1
    assert sm.last_mined_event is True
    assert sm.state == "APPROACH"
    assert acts_next[0].kind == "move"
    assert "A" in acts_next[0].keys  # moving left/up-left toward ore_b


@pytest.mark.parametrize("wait_sec", [0.0, 2.0, 3.0])
def test_state_machine_respects_user_wait_duration(wait_sec: float) -> None:
    frame = _make_blank_frame()
    sm = MineStateMachine(mine_wait_sec=wait_sec, mine_radius=0.09)
    ore_near = _cand(0.03, 0.02)
    ore_next = _cand(0.25, 0.00)

    sm.step(frame, [ore_near, ore_next], cam_moved=False, now=10.0)
    if wait_sec == 0.0:
        assert sm.ores_mined == 1
        assert sm.state == "APPROACH"
        return

    assert sm.state == "MINE_WAIT"
    sm.step(frame, [ore_near, ore_next], cam_moved=False, now=10.0 + wait_sec - 0.15)
    assert sm.state == "MINE_WAIT"
    assert sm.ores_mined == 0

    sm.step(frame, [ore_near, ore_next], cam_moved=False, now=10.0 + wait_sec + 0.05)
    assert sm.ores_mined == 1
    assert sm.state == "APPROACH"


def test_state_machine_early_leave_on_break() -> None:
    frame = _make_blank_frame()
    sm = MineStateMachine(mine_wait_sec=5.0, early_leave_on_break=True, mine_radius=0.09)
    ore_near = _cand(0.03, 0.02)
    ore_next = _cand(-0.22, -0.05)

    sm.step(frame, [ore_near, ore_next], cam_moved=False, now=0.0)
    assert sm.state == "MINE_WAIT"

    # Single flicker frame resets when ore returns
    sm.step(frame, [ore_next], cam_moved=False, now=0.5)
    sm.step(frame, [ore_near, ore_next], cam_moved=False, now=0.7)
    assert sm.state == "MINE_WAIT"

    # 3 consecutive absent frames after >= 1.0s triggers early leave
    sm.step(frame, [ore_next], cam_moved=False, now=1.1)
    assert sm.state == "MINE_WAIT"
    sm.step(frame, [ore_next], cam_moved=False, now=1.25)
    assert sm.state == "MINE_WAIT"
    sm.step(frame, [ore_next], cam_moved=False, now=1.40)
    assert sm.ores_mined == 1
    assert sm.state == "APPROACH"


def test_state_machine_smart_camera_centering_and_search_sweep() -> None:
    frame = _make_blank_frame()
    sm = MineStateMachine(mine_wait_sec=2.5, mine_radius=0.09, smart_camera=True)

    # Outer-left distant ore -> Smart Camera centers left before walking
    far_left = _cand(-0.55, -0.08)  # cx ≈ 0.19 < 0.28
    acts = sm.step(frame, [far_left], cam_moved=False, now=0.0)
    assert sm.state == "APPROACH"
    assert acts[0].kind == "rotate"
    assert acts[0].dir == "left"

    # Empty scene -> SEARCH smart camera sweep: rotate -> rotate+zoom -> rotate -> roam
    sm_s = MineStateMachine(smart_camera=True)
    a1 = sm_s.step(frame, [], cam_moved=False, now=1.0)
    a2 = sm_s.step(frame, [], cam_moved=False, now=1.5)
    a3 = sm_s.step(frame, [], cam_moved=False, now=2.0)
    a4 = sm_s.step(frame, [], cam_moved=False, now=2.5)
    assert a1[0].kind == "rotate"
    assert a2[0].kind == "rotate" and any(a.kind == "zoom" for a in a2)
    assert a3[0].kind == "rotate"
    assert a4[0].kind == "move" and a4[0].reason == "roam"


def test_state_machine_stall_detour_and_blacklist() -> None:
    frame = _make_blank_frame()
    sm = MineStateMachine(mine_radius=0.09, smart_camera=False)
    stuck_ore = _cand(0.0, -0.25)

    # First 4 pulses without closing distance -> detour 1
    detours = 0
    wall_checks = 0
    blacklisted = False
    t = 0.0
    for _ in range(25):
        t += 0.25
        acts = sm.step(frame, [stuck_ore], cam_moved=False, now=t)
        if any(a.reason == "detour" for a in acts):
            detours += 1
        if sm.need_wall_stuck_check:
            wall_checks += 1
        if sm.last_blacklist_reason:
            blacklisted = True
            break

    assert detours >= 2
    assert wall_checks >= 1
    assert blacklisted is True
    assert sm.state == "SEARCH"


def test_state_machine_close_arrival_occlusion_enters_mine_wait() -> None:
    frame = _make_blank_frame()
    sm = MineStateMachine(mine_wait_sec=2.0, mine_radius=0.09, smart_camera=False)
    very_close = _cand(0.0, -0.11)  # <= 1.45 * 0.09 = 0.1305

    acts1 = sm.step(frame, [very_close], cam_moved=False, now=0.0)
    assert sm.state == "APPROACH"
    assert acts1[0].kind == "move"

    # Simulate player walking over the ore so its outline is lost for lost_grace ticks
    for idx in range(3):
        sm.step(frame, [], cam_moved=False, now=0.2 + idx * 0.1)
    assert sm.state == "MINE_WAIT"


# ------------------------------------------------------------------
# Config & Storage persistence tests
# ------------------------------------------------------------------


def test_auto_mine_config_serialization_and_clamping() -> None:
    cfg = AutoMineConfig.from_dict(
        {
            "mine_wait_sec": 99.0,
            "early_leave_on_break": True,
            "smart_camera": False,
            "move_step_ms": 50,
            "move_pause_ms": -10,
            "mine_radius": 0.99,
            "wall_stuck_timeout_sec": 0.1,
            "wall_escape_hold_ms": 99999,
        }
    )
    assert cfg.mine_wait_sec == 15.0
    assert cfg.early_leave_on_break is True
    assert cfg.smart_camera is False
    assert cfg.move_step_ms == 120
    assert cfg.move_pause_ms == 0
    assert cfg.mine_radius == 0.25
    assert cfg.wall_stuck_timeout_sec == 1.0
    assert cfg.wall_escape_hold_ms == 5000

    assert AutoMineConfig(mine_wait_sec=2.0).wait_preset_name() == "2s"
    assert AutoMineConfig(mine_wait_sec=2.5).wait_preset_name() == "2.5s"
    assert AutoMineConfig(mine_wait_sec=3.0).wait_preset_name() == "3s"
    assert AutoMineConfig(mine_wait_sec=4.5).wait_preset_name() == "Custom"
    assert set(AUTO_MINE_WAIT_PRESETS.keys()) == {"2s", "2.5s", "3s"}


def test_storage_profile_roundtrip_and_v3_compat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import rbx_manager.storage.profiles as st

    monkeypatch.setattr(st, "get_profiles_dir", lambda: tmp_path)

    # 1. Backward compatibility with legacy v3 JSON lacking "auto_mine"
    v3_path = tmp_path / "legacy_v3.json"
    v3_path.write_text(
        json.dumps({"version": 3, "profile_name": "legacy_v3", "active_task": "switch_hit"}),
        encoding="utf-8",
    )
    task, rule, settings, feature_configs = st.load_profile("legacy_v3")
    mine = feature_configs["auto_mine"]
    assert task == "switch_hit"
    assert mine.mine_wait_sec == 2.5
    assert mine.smart_camera is True

    # 2. Save & reload Auto Mine profile
    custom_mine = AutoMineConfig(mine_wait_sec=3.0, early_leave_on_break=True, smart_camera=True, move_step_ms=280)
    st.save_profile(
        "mine_test",
        st.create_default_screen_rule(),
        AppSettings(),
        active_task="auto_mine",
        feature_configs={"auto_mine": custom_mine},
    )
    task2, _rule2, _set2, feature_configs2 = st.load_profile("mine_test")
    mine2 = feature_configs2["auto_mine"]
    assert task2 == "auto_mine"
    assert mine2.mine_wait_sec == 3.0
    assert mine2.early_leave_on_break is True
    assert mine2.move_step_ms == 280


# ------------------------------------------------------------------
# FarmEngine Auto Mine integration test (fully mocked OS/capture)
# ------------------------------------------------------------------


def test_engine_auto_mine_moves_closer_and_never_clicks_or_switches() -> None:
    from rbx_manager.farm.engine import FarmEngine

    far_img = Image.open(FIXTURE_DIR / "t00.0_approach_far.jpg").convert("RGB")
    adj_img = Image.open(FIXTURE_DIR / "t01.0_mining_adjacent.jpg").convert("RGB")
    brk_img = Image.open(FIXTURE_DIR / "t03.5_ore_broken_next.jpg").convert("RGB")

    # Sequence: 2 far frames (approach), then adjacent frames (mine wait), then broken frame
    frames = [far_img, far_img, adj_img, adj_img, adj_img, adj_img, brk_img, brk_img]
    frame_idx = [0]

    def _fake_capture(_sct, _settings):
        idx = min(frame_idx[0], len(frames) - 1)
        frame_idx[0] += 1
        return frames[idx]

    ctrl = MagicMock()
    ctrl.set_camera_overview.return_value = True
    ctrl.hold_movement_keys.return_value = True
    ctrl.rotate_camera.return_value = True
    ctrl.zoom_camera.return_value = True

    statuses = []
    engine = FarmEngine(controller=ctrl, on_status=statuses.append)

    mine_cfg = AutoMineConfig(
        mine_wait_sec=0.3,
        smart_camera=True,
        move_step_ms=150,
        move_pause_ms=50,
        mine_radius=0.09,
    )
    settings = AppSettings(only_when_roblox_focused=False, auto_focus_roblox_on_start=False, anti_afk_enabled=False)

    with (
        patch.object(engine, "_capture_pil_frame", side_effect=_fake_capture),
        patch("rbx_manager.features.auto_mine.task.resolve_scan_rect", return_value=(Rect(0, 0, 1920, 1080), "mock")),
        patch("rbx_manager.features.auto_mine.task.is_roblox_focused", return_value=True),
    ):
        started = engine.start(
            {"auto_mine": mine_cfg},
            None,
            settings,
            active_task="auto_mine",
        )
        assert started is True

        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline and engine.get_feature_stats("auto_mine").get("ores_mined", 0) < 1:
            time.sleep(0.05)

        engine.stop()

    assert ctrl.set_camera_overview.called, "Smart Camera overview should run on start"
    assert ctrl.hold_movement_keys.called, "Auto Mine should move closer to ore using WASD"
    assert engine.get_feature_stats("auto_mine").get("ores_mined", 0) >= 1, "Should finish waiting near ore and count >= 1 mined ore"
    # Verify Auto Mine NEVER clicks or presses hotbar keys!
    assert not ctrl.click.called
    assert not ctrl.click_in_place.called
    assert not ctrl.fast_click.called
    assert not ctrl.press_key.called
    assert any(st.task_mode == "auto_mine" for st in statuses)
