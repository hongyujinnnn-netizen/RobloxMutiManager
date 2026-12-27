"""Offline tests for Auto Elevator, Depths Ladder detection, state machine, and engine integration."""

from __future__ import annotations

import ast
import math
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from rbx_manager.features.auto_mine.config import AutoMineConfig
from rbx_manager.features.auto_mine.detector import OreCandidate
from rbx_manager.features.auto_mine.elevator_detector import (
    ElevatorHudDetector,
    ElevatorHudState,
    ElevatorTarget,
    ElevatorWorldDetector,
    FlintBillboardDetector,
    LadderCandidate,
    LadderDetector,
    PromptDetection,
    PromptDetector,
    is_screen_dark,
)
from rbx_manager.features.auto_mine.state_machine import (
    ELEVATOR_BOARD_TIMEOUT_SEC,
    ELEVATOR_EXIT_DELAY_SEC,
    MineStateMachine,
)
from rbx_manager.models import AppSettings, Rect

ORE_DIR = Path(__file__).resolve().parent / "fixtures" / "ore"
ELV_DIR = Path(__file__).resolve().parent / "fixtures" / "elevator"
NOGO_DIR = Path(__file__).resolve().parents[2] / "unit" / "fixtures" / "nogo"
MONSTER_FRAMES_DIR = (
    Path(__file__).resolve().parents[2]
    / "features"
    / "switch_hit"
    / "fixtures"
    / "monster"
    / "frames"
)


def _blank(w: int = 960, h: int = 540) -> Image.Image:
    return Image.new("RGB", (w, h), (35, 85, 165))


def _ore(dx: float, dy: float) -> OreCandidate:
    cx, cy = 0.50 + dx / (16.0 / 9.0), 0.50 + dy
    return OreCandidate(
        cx=cx,
        cy=cy,
        bbox=(max(0.0, cx - 0.02), max(0.0, cy - 0.02), min(1.0, cx + 0.02), min(1.0, cy + 0.02)),
        area=0.001,
        dist_norm=math.hypot(dx, dy),
        dx_norm=dx,
        dy_norm=dy,
        confidence=0.85,
    )


def _elv(dx: float, dy: float) -> ElevatorTarget:
    cx, cy = 0.50 + dx / (16.0 / 9.0), 0.50 + dy
    return ElevatorTarget(
        cx=cx,
        cy=max(0.15, cy - 0.12),
        entry_cx=cx,
        entry_cy=cy,
        bbox=(max(0.0, cx - 0.08), max(0.0, cy - 0.18), min(1.0, cx + 0.08), min(1.0, cy)),
        dist_norm=math.hypot(dx, dy),
        dx_norm=dx,
        dy_norm=dy,
        confidence=0.90,
    )


def _ladder(dx: float, dy: float) -> LadderCandidate:
    cx, cy = 0.50 + dx / (16.0 / 9.0), 0.50 + dy
    return LadderCandidate(
        cx=cx,
        cy=cy,
        bbox=(max(0.0, cx - 0.03), max(0.0, cy - 0.05), min(1.0, cx + 0.03), min(1.0, cy + 0.03)),
        dist_norm=math.hypot(dx, dy),
        dx_norm=dx,
        dy_norm=dy,
        confidence=0.82,
    )


# ------------------------------------------------------------------
# Pure module boundary check
# ------------------------------------------------------------------


def test_elevator_detector_module_is_pure() -> None:
    repo_root = Path(__file__).resolve().parents[3]
    path = repo_root / "src" / "rbx_manager" / "features" / "auto_mine" / "elevator_detector.py"
    forbidden = {
        "mss",
        "win32gui",
        "win32api",
        "pynput",
        "rbx_manager.platform.capture",
        "rbx_manager.platform.input_controller",
        "rbx_manager.platform.window_manager",
    }
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module not in forbidden


# ------------------------------------------------------------------
# Offline CV Detector Tests (real game screenshots)
# ------------------------------------------------------------------


def test_hud_detector_reads_countdown_open_and_depths() -> None:
    hud_in = ElevatorHudDetector.detect(Image.open(ORE_DIR / "t00.0_approach_far.jpg").convert("RGB"))
    assert hud_in.mode == "elevator_in"
    assert hud_in.remaining_sec == 14 * 60 + 35
    assert hud_in.raw_timer == "14:35"

    hud_open = ElevatorHudDetector.detect(Image.open(ELV_DIR / "elevator_open_front.jpg").convert("RGB"))
    assert hud_open.mode == "elevator_open"
    assert hud_open.remaining_sec == 30
    assert hud_open.raw_timer == "0:30"

    hud_d1 = ElevatorHudDetector.detect(Image.open(ELV_DIR / "depth1_ladder_visible.jpg").convert("RGB"))
    assert hud_d1.mode == "depth"
    assert hud_d1.depth == 1
    assert hud_d1.remaining_sec == 13

    hud_d2 = ElevatorHudDetector.detect(Image.open(ELV_DIR / "depth2_prompt_flint.jpg").convert("RGB"))
    assert hud_d2.mode == "depth"
    assert hud_d2.depth == 2
    assert hud_d2.remaining_sec == 8

    assert is_screen_dark(Image.open(ELV_DIR / "elevator_ride_dark.jpg").convert("RGB")) is True
    assert is_screen_dark(Image.open(ELV_DIR / "elevator_open_front.jpg").convert("RGB")) is False


@pytest.mark.parametrize("size", [(800, 450), (1280, 720), (1920, 1080)])
def test_hud_and_world_detectors_resolution_independent(size: tuple[int, int]) -> None:
    open_img = Image.open(ELV_DIR / "elevator_open_front.jpg").convert("RGB").resize(size)
    hud = ElevatorHudDetector.detect(open_img)
    assert hud.mode == "elevator_open"
    assert hud.remaining_sec == 30

    elv = ElevatorWorldDetector.detect(open_img)
    assert elv is not None
    assert 0.40 <= elv.entry_cx <= 0.60

    lad_img = Image.open(ELV_DIR / "depth1_ladder_visible.jpg").convert("RGB").resize(size)
    ladders = LadderDetector.detect(lad_img)
    assert ladders, f"Ladder missed at {size}"
    assert math.hypot(ladders[0].cx - 0.53, ladders[0].cy - 0.23) <= 0.06


def test_prompt_detector_distinguishes_ride_climb_and_flint_talk() -> None:
    ride_p = PromptDetector.detect(Image.open(ELV_DIR / "elevator_prompt_ride.jpg").convert("RGB"))
    assert ride_p is not None
    assert ride_p.kind == "interact_down"

    climb_p = PromptDetector.detect(Image.open(ELV_DIR / "depth1_prompt_ladder.jpg").convert("RGB"))
    assert climb_p is not None
    assert climb_p.kind == "interact_down"

    flint_p = PromptDetector.detect(Image.open(ELV_DIR / "depth2_prompt_flint.jpg").convert("RGB"))
    assert flint_p is not None
    assert flint_p.kind == "talk"


def test_detectors_zero_false_positives_on_negatives() -> None:
    neg_paths = sorted(NOGO_DIR.glob("*.jpg")) + sorted(MONSTER_FRAMES_DIR.glob("*.jpg"))
    assert len(neg_paths) >= 20
    for path in neg_paths:
        img = Image.open(path).convert("RGB")
        assert ElevatorHudDetector.detect(img).mode == "unknown", f"HUD FP in {path.name}"
        assert ElevatorWorldDetector.detect(img) is None, f"Elevator FP in {path.name}"
        assert FlintBillboardDetector.detect(img) is None, f"FLINT FP in {path.name}"
        assert LadderDetector.detect(img) == [], f"Ladder FP in {path.name}"
        assert PromptDetector.detect(img) is None, f"Prompt FP in {path.name}"

    # Old Cave ore fixtures must produce zero Elevator/Ladder/Prompt false positives
    for path in sorted(ORE_DIR.glob("*.jpg")):
        img = Image.open(path).convert("RGB")
        assert ElevatorWorldDetector.detect(img) is None, f"Elevator FP in {path.name}"
        assert LadderDetector.detect(img) == [], f"Ladder FP in {path.name}"
        assert PromptDetector.detect(img) is None, f"Prompt FP in {path.name}"


# ------------------------------------------------------------------
# MineStateMachine Auto Elevator & Ladder Lifecycle Tests
# ------------------------------------------------------------------


def test_full_auto_elevator_and_ladder_lifecycle() -> None:
    frame = _blank()
    sm = MineStateMachine(
        mine_wait_sec=2.0,
        smart_camera=True,
        auto_elevator=True,
        elevator_lead_min=5.0,
        auto_ladder=True,
    )
    ore = _ore(0.02, -0.25)

    # 1. Surface countdown > 5 min (14:35) -> mines normally
    hud_far = ElevatorHudState(mode="elevator_in", remaining_sec=14 * 60 + 35, raw_timer="14:35")
    acts = sm.step(frame, [ore], False, now=0.0, hud_state=hud_far)
    assert sm.state == "APPROACH"
    assert acts[0].kind == "move"

    # 2. Countdown drops under 5 min (4:50) -> debounced over 2 frames -> ELEVATOR_FIND
    hud_lead = ElevatorHudState(mode="elevator_in", remaining_sec=4 * 60 + 50, raw_timer="4:50")
    sm.step(frame, [ore], False, now=1.0, hud_state=hud_lead)
    acts = sm.step(frame, [ore], False, now=1.2, hud_state=hud_lead)
    assert sm.state == "ELEVATOR_FIND"
    assert acts[0].kind == "rotate"  # sweeps Smart Camera to locate Elevator

    # 3. Spots Elevator farther away -> walks toward it
    acts = sm.step(frame, [ore], False, now=2.0, hud_state=hud_lead, elevator=_elv(0.0, -0.45))
    assert sm.state == "ELEVATOR_FIND"
    assert acts[0].kind == "move" and "W" in acts[0].keys

    # 4. Arrives near Elevator -> parks in ELEVATOR_WAIT (holds completely still!)
    acts = sm.step(frame, [ore], False, now=3.0, hud_state=hud_lead, elevator=_elv(0.0, -0.18))
    assert sm.state == "ELEVATOR_WAIT"
    assert acts[0].kind == "hold"
    assert sm.is_stationary_state is True

    # Stays waiting even while ores are visible nearby
    hud_wait = ElevatorHudState(mode="elevator_in", remaining_sec=15, raw_timer="0:15")
    acts = sm.step(frame, [_ore(0.05, 0.05)], False, now=4.0, hud_state=hud_wait, elevator=_elv(0.0, -0.18))
    assert sm.state == "ELEVATOR_WAIT"
    assert acts[0].kind == "hold"

    # 5. Timer completes -> ELEVATOR OPEN -> enters ELEVATOR_BOARD and walks into entrance
    hud_open = ElevatorHudState(mode="elevator_open", remaining_sec=300, raw_timer="5:00")
    acts = sm.step(frame, [], False, now=5.0, hud_state=hud_open, elevator=_elv(0.0, -0.18))
    assert sm.state == "ELEVATOR_BOARD"
    assert acts[0].kind == "move" and "W" in acts[0].keys

    # 6. [E] Elevator / Ride Down prompt appears -> presses E -> ELEVATOR_RIDING
    ride_prompt = PromptDetection(kind="interact_down", cx=0.48, cy=0.49, score=0.86, text_span=2.3)
    acts = sm.step(frame, [], False, now=5.5, hud_state=hud_open, elevator=_elv(0.0, -0.05), prompt=ride_prompt)
    assert sm.state == "ELEVATOR_RIDING"
    assert any(a.kind == "press_key" and a.key == "e" for a in acts)

    # 7. Screen fades dark, then DEPTH 1 loads -> waits for gates -> exits & resets Smart Camera!
    sm.step(frame, [], False, now=6.5, screen_dark=True)
    assert sm.state == "ELEVATOR_RIDING"

    hud_d1 = ElevatorHudState(mode="depth", remaining_sec=290, depth=1, raw_timer="4:50")
    acts_wait = sm.step(frame, [], False, now=8.0, hud_state=hud_d1)
    assert sm.state == "ELEVATOR_RIDING"
    assert acts_wait[0].kind == "hold"

    acts_exit = sm.step(frame, [], False, now=8.0 + ELEVATOR_EXIT_DELAY_SEC + 0.1, hud_state=hud_d1)
    assert sm.state == "SEARCH"
    assert sm.elevators_ridden == 1
    assert sm.last_elevator_ride_event is True
    assert sm.current_depth == 1
    assert any(a.kind == "move" and "S" in a.keys for a in acts_exit)
    assert any(a.kind == "camera_overview" for a in acts_exit)

    # 8. In Depth 1 (after cooldown), spots hidden Ladder over 2 frames -> LADDER_APPROACH
    lad_far = _ladder(0.02, -0.26)
    t_lad = 16.0
    sm.step(frame, [ore], False, now=t_lad, hud_state=hud_d1, ladders=[lad_far])
    acts_lad = sm.step(frame, [ore], False, now=t_lad + 0.2, hud_state=hud_d1, ladders=[lad_far])
    assert sm.state == "LADDER_APPROACH"
    assert acts_lad[0].kind == "move" and "W" in acts_lad[0].keys

    # 9. Reaches Ladder and [E] Climb Down appears -> presses E -> LADDER_CLIMB
    climb_prompt = PromptDetection(kind="interact_down", cx=0.47, cy=0.46, score=0.91, text_span=2.4)
    acts_climb = sm.step(frame, [], False, now=t_lad + 0.8, hud_state=hud_d1, prompt=climb_prompt)
    assert sm.state == "LADDER_CLIMB"
    assert any(a.kind == "press_key" and a.key == "e" for a in acts_climb)

    # 10. DEPTH 2 appears -> increments ladders_climbed, returns to SEARCH
    hud_d2 = ElevatorHudState(mode="depth", remaining_sec=280, depth=2, raw_timer="4:40")
    sm.step(frame, [], False, now=t_lad + 1.5, hud_state=hud_d2)
    assert sm.state == "SEARCH"
    assert sm.ladders_climbed == 1
    assert sm.last_ladder_event is True
    assert sm.current_depth == 2

    # 11. Next to Flint ([E] Talk) -> NEVER presses E!
    flint_prompt = PromptDetection(kind="talk", cx=0.47, cy=0.42, score=0.90, text_span=0.89)
    acts_flint = sm.step(frame, [ore], False, now=t_lad + 5.0, hud_state=hud_d2, prompt=flint_prompt)
    assert not any(a.kind == "press_key" for a in acts_flint)

    # 12. Timer expires and player is pulled back to Surface -> resets current_depth to 0
    hud_surf = ElevatorHudState(mode="elevator_in", remaining_sec=24 * 60 + 55, raw_timer="24:55")
    sm.step(frame, [ore], False, now=t_lad + 10.0, hud_state=hud_surf)
    sm.step(frame, [ore], False, now=t_lad + 10.2, hud_state=hud_surf)
    assert sm.current_depth == 0
    assert sm.last_surface_return_event is True


def test_never_presses_e_for_return_to_surface_or_when_disabled() -> None:
    frame = _blank()
    sm = MineStateMachine(auto_elevator=True, auto_ladder=True)
    sm.current_depth = 1
    hud_d1 = ElevatorHudState(mode="depth", remaining_sec=120, depth=1, raw_timer="2:00")

    # Even if an interact_down prompt appeared while standing right at the Elevator in Depths -> ignored!
    p_down = PromptDetection(kind="interact_down", cx=0.50, cy=0.50, score=0.88, text_span=2.3)
    acts = sm.step(frame, [], False, now=1.0, hud_state=hud_d1, elevator=_elv(0.0, -0.10), prompt=p_down)
    assert not any(a.kind == "press_key" for a in acts)

    # Explicit return_surface prompt -> ignored!
    p_ret = PromptDetection(kind="return_surface", cx=0.50, cy=0.50, score=0.88, text_span=4.9)
    acts2 = sm.step(frame, [], False, now=2.0, hud_state=hud_d1, prompt=p_ret)
    assert not any(a.kind == "press_key" for a in acts2)

    # Disabled flags -> never enters ELEVATOR_FIND or LADDER_APPROACH
    sm_off = MineStateMachine(auto_elevator=False, auto_ladder=False)
    hud_lead = ElevatorHudState(mode="elevator_in", remaining_sec=60, raw_timer="1:00")
    sm_off.step(frame, [_ore(0.0, -0.25)], False, now=0.0, hud_state=hud_lead)
    sm_off.step(frame, [_ore(0.0, -0.25)], False, now=0.2, hud_state=hud_lead)
    assert sm_off.state == "APPROACH"


def test_board_timeout_recovers_if_elevator_locked() -> None:
    frame = _blank()
    sm = MineStateMachine(auto_elevator=True, smart_camera=False)
    hud_open = ElevatorHudState(mode="elevator_open", remaining_sec=280, raw_timer="4:40")

    sm.step(frame, [], False, now=0.0, hud_state=hud_open, elevator=_elv(0.0, -0.15))
    sm.step(frame, [], False, now=0.2, hud_state=hud_open, elevator=_elv(0.0, -0.15))
    assert sm.state == "ELEVATOR_BOARD"

    # Simulate 26s stuck trying to board an unlocked elevator -> safely skips and resumes SEARCH
    sm.step(frame, [], False, now=0.2 + ELEVATOR_BOARD_TIMEOUT_SEC + 1.0, hud_state=hud_open, elevator=_elv(0.0, -0.15))
    assert sm.state == "SEARCH"


def test_auto_mine_config_elevator_fields_and_clamping() -> None:
    cfg = AutoMineConfig.from_dict(
        {
            "auto_elevator": False,
            "elevator_lead_min": 99.0,
            "elevator_skip_surface_mining": True,
            "auto_ladder": False,
        }
    )
    assert cfg.auto_elevator is False
    assert cfg.elevator_lead_min == 15.0
    assert cfg.elevator_skip_surface_mining is True
    assert cfg.auto_ladder is False

    cfg_low = AutoMineConfig.from_dict({"elevator_lead_min": 0.0})
    assert cfg_low.elevator_lead_min == 0.5

    # Legacy dict without new keys uses sensible defaults
    legacy = AutoMineConfig.from_dict({"mine_wait_sec": 3.0})
    assert legacy.auto_elevator is True
    assert legacy.elevator_lead_min == 5.0
    assert legacy.elevator_skip_surface_mining is False
    assert legacy.auto_ladder is True


def test_engine_auto_mine_presses_e_on_depth_ladder_prompt() -> None:
    from rbx_manager.farm.engine import FarmEngine

    lad_prompt_img = Image.open(ELV_DIR / "depth1_prompt_ladder.jpg").convert("RGB")
    d2_flint_img = Image.open(ELV_DIR / "depth2_prompt_flint.jpg").convert("RGB")

    frames = [lad_prompt_img, lad_prompt_img, lad_prompt_img, d2_flint_img, d2_flint_img]
    idx = [0]

    def _fake_capture(_sct, _settings):
        i = min(idx[0], len(frames) - 1)
        idx[0] += 1
        return frames[i]

    ctrl = MagicMock()
    ctrl.set_camera_overview.return_value = True
    ctrl.hold_movement_keys.return_value = True
    ctrl.press_key.return_value = True
    ctrl.rotate_camera.return_value = True
    ctrl.zoom_camera.return_value = True

    engine = FarmEngine(controller=ctrl)
    cfg = AutoMineConfig(smart_camera=False, auto_elevator=True, auto_ladder=True)
    settings = AppSettings(only_when_roblox_focused=False, auto_focus_roblox_on_start=False, anti_afk_enabled=False)

    with (
        patch.object(engine, "_capture_pil_frame", side_effect=_fake_capture),
        patch("rbx_manager.features.auto_mine.task.resolve_scan_rect", return_value=(Rect(0, 0, 1920, 1080), "mock")),
        patch("rbx_manager.features.auto_mine.task.is_roblox_focused", return_value=True),
    ):
        assert engine.start({"auto_mine": cfg}, None, settings, active_task="auto_mine") is True
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline and engine.get_feature_stats("auto_mine").get("ladders_climbed", 0) < 1:
            time.sleep(0.05)
        engine.stop()

    assert any(call.args and call.args[0] == "e" for call in ctrl.press_key.call_args_list), (
        "Expected Auto Mine to press E when [E] Ladder / Climb Down is visible in Depth 1"
    )
    assert engine.get_feature_stats("auto_mine").get("ladders_climbed", 0) >= 1


def test_run_elevator_detection_test_reports_found_and_not_found() -> None:
    import threading
    import cv2
    import numpy as np
    from rbx_manager.features.auto_mine.task import run_elevator_detection_test

    def _run_on_fixture(img_path: Path) -> tuple[str, tuple[bool, str]]:
        rgb = np.asarray(Image.open(img_path).convert("RGB"), dtype=np.uint8)
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        done = threading.Event()
        result: list[tuple[str, tuple[bool, str]]] = []

        def _post(ev: str, payload: tuple[bool, str]) -> None:
            result.append((ev, payload))
            done.set()

        with (
            patch("rbx_manager.features.auto_mine.task.resolve_scan_rect", return_value=(Rect(0, 0, bgr.shape[1], bgr.shape[0]), "mock")),
            patch("rbx_manager.features.auto_mine.task.capture_region_bgr", return_value=bgr),
        ):
            run_elevator_detection_test("mock", _post)
            assert done.wait(timeout=5.0)
        return result[0]

    ev1, (found1, detail1) = _run_on_fixture(ELV_DIR / "elevator_open_front.jpg")
    assert ev1 == "elevator_test_result"
    assert found1 is True
    assert "HUD: OPEN 0:30" in detail1
    assert "dist=" in detail1

    ev2, (found2, detail2) = _run_on_fixture(ORE_DIR / "t00.0_approach_far.jpg")
    assert ev2 == "elevator_test_result"
    assert found2 is False
    assert "HUD: In 14:35" in detail2


def test_skip_surface_mining_finds_and_waits_even_over_5_min() -> None:
    frame = _blank()
    sm = MineStateMachine(
        mine_wait_sec=2.0,
        smart_camera=True,
        auto_elevator=True,
        elevator_lead_min=5.0,
        elevator_skip_surface_mining=True,
        auto_ladder=True,
    )
    ore = _ore(0.02, -0.20)
    hud_far = ElevatorHudState(mode="elevator_in", remaining_sec=14 * 60 + 35, raw_timer="14:35")

    # Even with 14:35 left (> 5:00) and an ore nearby -> immediately enters ELEVATOR_FIND after 2 frames
    sm.step(frame, [ore], False, now=0.0, hud_state=hud_far)
    acts = sm.step(frame, [ore], False, now=0.2, hud_state=hud_far)
    assert sm.state == "ELEVATOR_FIND"
    assert acts[0].kind == "rotate"

    # Spots Elevator and parks in ELEVATOR_WAIT — stays parked even though > 5:00 remains!
    acts_wait = sm.step(frame, [ore], False, now=1.0, hud_state=hud_far, elevator=_elv(0.0, -0.18))
    assert sm.state == "ELEVATOR_WAIT"
    assert acts_wait[0].kind == "hold"

    hud_mid = ElevatorHudState(mode="elevator_in", remaining_sec=10 * 60, raw_timer="10:00")
    acts_wait2 = sm.step(frame, [ore], False, now=5.0, hud_state=hud_mid, elevator=_elv(0.0, -0.18))
    assert sm.state == "ELEVATOR_WAIT"
    assert acts_wait2[0].kind == "hold"

    # Elevator opens -> boards -> rides down -> mines normally in DEPTH 1!
    hud_open = ElevatorHudState(mode="elevator_open", remaining_sec=300, raw_timer="5:00")
    ride_prompt = PromptDetection(kind="interact_down", cx=0.48, cy=0.49, score=0.88, text_span=2.3)
    sm.step(frame, [], False, now=6.0, hud_state=hud_open, elevator=_elv(0.0, -0.18))
    assert sm.state == "ELEVATOR_BOARD"
    acts_e = sm.step(frame, [], False, now=6.5, hud_state=hud_open, elevator=_elv(0.0, -0.05), prompt=ride_prompt)
    assert sm.state == "ELEVATOR_RIDING"
    assert any(a.kind == "press_key" and a.key == "e" for a in acts_e)

    hud_d1 = ElevatorHudState(mode="depth", remaining_sec=290, depth=1, raw_timer="4:50")
    sm.step(frame, [], False, now=8.0, hud_state=hud_d1)
    sm.step(frame, [], False, now=8.0 + ELEVATOR_EXIT_DELAY_SEC + 0.1, hud_state=hud_d1)
    assert sm.state == "SEARCH"
    assert sm.current_depth == 1

    # Mines ores normally inside Depths!
    acts_mine = sm.step(frame, [ore], False, now=12.0, hud_state=hud_d1)
    assert sm.state == "APPROACH"
    assert acts_mine[0].kind == "move"

    # When pulled back to Surface (ELEVATOR IN 24:55), immediately goes straight back to ELEVATOR_FIND!
    hud_surf = ElevatorHudState(mode="elevator_in", remaining_sec=24 * 60 + 55, raw_timer="24:55")
    sm.step(frame, [ore], False, now=20.0, hud_state=hud_surf)
    sm.step(frame, [ore], False, now=20.2, hud_state=hud_surf)
    assert sm.current_depth == 0
    assert sm.last_surface_return_event is True
    sm.step(frame, [ore], False, now=20.4, hud_state=hud_surf)
    assert sm.state == "ELEVATOR_FIND"


def test_flint_billboard_detector_and_approach_near_flint() -> None:
    # Real game frames where FLINT / Mutation Exchange is visible
    for fname in ("elevator_open_front.jpg", "elevator_prompt_ride.jpg", "depth1_ladder_visible.jpg", "depth2_prompt_flint.jpg"):
        img = Image.open(ELV_DIR / fname).convert("RGB")
        flint = FlintBillboardDetector.detect(img)
        assert flint is not None, f"Expected FLINT billboard in {fname}"
        assert flint.source == "flint_landmark"

    # State machine uses FLINT beacon to walk near the Elevator and wait when sign is hidden
    frame = _blank()
    sm = MineStateMachine(auto_elevator=True, elevator_skip_surface_mining=True)
    hud_far = ElevatorHudState(mode="elevator_in", remaining_sec=12 * 60 + 31, raw_timer="12:31")
    flint_far = ElevatorTarget(
        cx=0.51, cy=0.83, entry_cx=0.51, entry_cy=0.86,
        bbox=(0.45, 0.80, 0.57, 0.88),
        dist_norm=0.36, dx_norm=0.02, dy_norm=0.36,
        confidence=0.80, source="flint_landmark",
    )
    sm.step(frame, [], False, now=0.0, hud_state=hud_far, elevator=flint_far)
    acts = sm.step(frame, [], False, now=0.2, hud_state=hud_far, elevator=flint_far)
    assert sm.state == "ELEVATOR_FIND"
    assert acts[0].kind == "move" and "S" in acts[0].keys

    # Arrives near FLINT -> waits at FLINT/Elevator until ELEVATOR OPEN
    flint_near = ElevatorTarget(
        cx=0.51, cy=0.36, entry_cx=0.51, entry_cy=0.39,
        bbox=(0.45, 0.33, 0.57, 0.40),
        dist_norm=0.11, dx_norm=0.02, dy_norm=-0.11,
        confidence=0.80, source="flint_landmark",
    )
    acts_wait = sm.step(frame, [], False, now=1.0, hud_state=hud_far, elevator=flint_near)
    assert sm.state == "ELEVATOR_WAIT"
    assert acts_wait[0].kind == "hold"



