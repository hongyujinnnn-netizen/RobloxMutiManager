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
    ELEVATOR_EXIT_WALK_MS,
    ELEVATOR_RIDE_WAIT_SEC,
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

    # 7. Screen fades dark, waits full 5s in ELEVATOR_RIDING -> walks "W" 3s & resets Smart Camera!
    sm.step(frame, [], False, now=6.5, screen_dark=True)
    assert sm.state == "ELEVATOR_RIDING"

    hud_d1 = ElevatorHudState(mode="depth", remaining_sec=290, depth=1, raw_timer="4:50")
    acts_wait = sm.step(frame, [], False, now=8.0, hud_state=hud_d1)
    assert sm.state == "ELEVATOR_RIDING"
    assert acts_wait[0].kind == "hold"

    acts_exit = sm.step(frame, [], False, now=5.5 + ELEVATOR_RIDE_WAIT_SEC + 0.1, hud_state=hud_d1)
    assert sm.state == "SEARCH"
    assert sm.elevators_ridden == 1
    assert sm.last_elevator_ride_event is True
    assert sm.current_depth == 1
    assert any(a.kind == "move" and a.keys == ("W",) and a.ms == ELEVATOR_EXIT_WALK_MS for a in acts_exit)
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


def test_skip_surface_mining_idles_over_lead_time_and_activates_under_lead_time() -> None:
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
    hud_far = ElevatorHudState(mode="elevator_in", remaining_sec=24 * 60 + 35, raw_timer="24:35")

    # Above lead time (24:35 > 5:00): stays completely still in ELEVATOR_IDLE (no mining, no camera move!)
    acts_idle1 = sm.step(frame, [ore], False, now=0.0, hud_state=hud_far)
    acts_idle2 = sm.step(frame, [ore], False, now=0.5, hud_state=hud_far)
    assert sm.state == "ELEVATOR_IDLE"
    assert sm.is_stationary_state is True
    assert acts_idle1[0].kind == "hold"
    assert acts_idle2[0].kind == "hold"

    # Still holds still at 10:00 (> 5:00)
    hud_mid = ElevatorHudState(mode="elevator_in", remaining_sec=10 * 60, raw_timer="10:00")
    acts_idle3 = sm.step(frame, [ore], False, now=2.0, hud_state=hud_mid)
    assert sm.state == "ELEVATOR_IDLE"
    assert acts_idle3[0].kind == "hold"

    # Countdown drops under 5:00 (4:50 <= 5:00) -> enters ELEVATOR_FIND!
    hud_lead = ElevatorHudState(mode="elevator_in", remaining_sec=4 * 60 + 50, raw_timer="4:50")
    sm.step(frame, [ore], False, now=3.0, hud_state=hud_lead)
    sm.step(frame, [ore], False, now=3.2, hud_state=hud_lead)
    assert sm.state == "ELEVATOR_FIND"

    # Spots Elevator and parks in ELEVATOR_WAIT
    acts_wait = sm.step(frame, [ore], False, now=4.0, hud_state=hud_lead, elevator=_elv(0.0, -0.18))
    assert sm.state == "ELEVATOR_WAIT"
    assert acts_wait[0].kind == "hold"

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
    sm.step(frame, [], False, now=6.5 + ELEVATOR_RIDE_WAIT_SEC + 0.1, hud_state=hud_d1)
    assert sm.state == "SEARCH"
    assert sm.current_depth == 1

    # Mines ores normally inside Depths!
    acts_mine = sm.step(frame, [ore], False, now=12.0, hud_state=hud_d1)
    assert sm.state == "APPROACH"
    assert acts_mine[0].kind == "move"

    # When pulled back to Surface (ELEVATOR IN 24:55 > 5:00), returns to ELEVATOR_IDLE (no camera move)!
    hud_surf = ElevatorHudState(mode="elevator_in", remaining_sec=24 * 60 + 55, raw_timer="24:55")
    sm.step(frame, [ore], False, now=20.0, hud_state=hud_surf)
    sm.step(frame, [ore], False, now=20.2, hud_state=hud_surf)
    assert sm.current_depth == 0
    assert sm.last_surface_return_event is True
    acts_back = sm.step(frame, [ore], False, now=20.4, hud_state=hud_surf)
    assert sm.state == "ELEVATOR_IDLE"
    assert acts_back[0].kind == "hold"

    # Respects custom user lead_min input (e.g. 8.0 min: idle at 9:00, seeks at 7:50)
    sm_custom = MineStateMachine(
        auto_elevator=True,
        elevator_lead_min=8.0,
        elevator_skip_surface_mining=True,
    )
    hud_9m = ElevatorHudState(mode="elevator_in", remaining_sec=9 * 60, raw_timer="9:00")
    hud_750 = ElevatorHudState(mode="elevator_in", remaining_sec=7 * 60 + 50, raw_timer="7:50")
    acts_9m = sm_custom.step(frame, [ore], False, now=0.0, hud_state=hud_9m)
    assert sm_custom.state == "ELEVATOR_IDLE"
    assert acts_9m[0].kind == "hold"
    sm_custom.step(frame, [ore], False, now=1.0, hud_state=hud_750)
    sm_custom.step(frame, [ore], False, now=1.2, hud_state=hud_750)
    assert sm_custom.state == "ELEVATOR_FIND"


def test_flint_billboard_detector_and_approach_near_flint() -> None:
    # Real game frames where FLINT / Mutation Exchange is visible
    for fname in ("elevator_open_front.jpg", "elevator_prompt_ride.jpg", "depth1_ladder_visible.jpg", "depth2_prompt_flint.jpg"):
        img = Image.open(ELV_DIR / fname).convert("RGB")
        flint = FlintBillboardDetector.detect(img)
        assert flint is not None, f"Expected FLINT billboard in {fname}"
        assert flint.source == "flint_landmark"

    # 1. FLINT is ignored when countdown > user's lead_min (e.g. 22:56 > 5:00),
    # and with skip_surface_mining=True it holds still in ELEVATOR_IDLE (no move, no camera spin!)
    frame = _blank()
    sm = MineStateMachine(auto_elevator=True, elevator_lead_min=5.0, elevator_skip_surface_mining=True)
    hud_far = ElevatorHudState(mode="elevator_in", remaining_sec=22 * 60 + 56, raw_timer="22:56")
    flint_far = ElevatorTarget(
        cx=0.51, cy=0.83, entry_cx=0.51, entry_cy=0.86,
        bbox=(0.45, 0.80, 0.57, 0.88),
        dist_norm=0.36, dx_norm=0.02, dy_norm=0.36,
        confidence=0.80, source="flint_landmark",
    )
    sm.step(frame, [], False, now=0.0, hud_state=hud_far, elevator=flint_far)
    acts_far = sm.step(frame, [], False, now=0.2, hud_state=hud_far, elevator=flint_far)
    assert sm.state == "ELEVATOR_IDLE"
    assert acts_far[0].kind == "hold"

    # 2. When countdown <= user's lead_min (4:30 <= 5:00) -> enters ELEVATOR_FIND & walks toward FLINT
    hud_lead = ElevatorHudState(mode="elevator_in", remaining_sec=4 * 60 + 30, raw_timer="4:30")
    sm.step(frame, [], False, now=0.5, hud_state=hud_lead, elevator=flint_far)
    sm.step(frame, [], False, now=0.7, hud_state=hud_lead, elevator=flint_far)
    acts = sm.step(frame, [], False, now=0.9, hud_state=hud_lead, elevator=flint_far)
    assert sm.state == "ELEVATOR_FIND"
    assert acts[0].kind == "move" and "S" in acts[0].keys

    # 3. Already near FLINT -> NEVER gets stuck in ELEVATOR_WAIT on FLINT;
    # instead moves down a bit ("S") to uncover the actual ELEVATOR sign!
    flint_near = ElevatorTarget(
        cx=0.51, cy=0.36, entry_cx=0.51, entry_cy=0.39,
        bbox=(0.45, 0.33, 0.57, 0.40),
        dist_norm=0.11, dx_norm=0.02, dy_norm=-0.11,
        confidence=0.80, source="flint_landmark",
    )
    acts_near = sm.step(frame, [], False, now=1.0, hud_state=hud_lead, elevator=flint_near)
    assert sm.state == "ELEVATOR_FIND"
    assert acts_near[0].kind == "move" and "S" in acts_near[0].keys
    assert acts_near[0].reason == "step_down_from_flint"

    # 4. Once real ELEVATOR sign comes into view nearby -> parks in ELEVATOR_WAIT!
    acts_wait = sm.step(frame, [], False, now=1.5, hud_state=hud_lead, elevator=_elv(0.0, -0.18))
    assert sm.state == "ELEVATOR_WAIT"
    assert acts_wait[0].kind == "hold"

    # 5. Respects custom user lead_min input (e.g. 8.0 min -> works at 7:00, blocked at 9:00)
    sm_custom = MineStateMachine(auto_elevator=True, elevator_lead_min=8.0, elevator_skip_surface_mining=False)
    hud_9m = ElevatorHudState(mode="elevator_in", remaining_sec=9 * 60, raw_timer="9:00")
    hud_7m = ElevatorHudState(mode="elevator_in", remaining_sec=7 * 60, raw_timer="7:00")
    sm_custom.step(frame, [], False, now=0.0, hud_state=hud_9m, elevator=flint_far)
    sm_custom.step(frame, [], False, now=0.2, hud_state=hud_9m, elevator=flint_far)
    assert sm_custom.state == "SEARCH"  # 9:00 > 8:00 user input

    sm_custom.step(frame, [], False, now=1.0, hud_state=hud_7m, elevator=flint_far)
    acts_7m = sm_custom.step(frame, [], False, now=1.2, hud_state=hud_7m, elevator=flint_far)
    assert sm_custom.state == "ELEVATOR_FIND"  # 7:00 <= 8:00 user input
    assert acts_7m[0].kind == "move" and "S" in acts_7m[0].keys


# ------------------------------------------------------------------
# Regression tests for Elevator & Ladder flow fixes (1-7)
# ------------------------------------------------------------------


def test_board_keeps_dead_reckoning_when_sign_scrolls_off_top() -> None:
    """Fix 1: Losing overhead ELEVATOR sign near gate keeps dead-reckoning & zooms out."""
    frame = _blank()
    sm = MineStateMachine(auto_elevator=True, smart_camera=True)
    hud_open = ElevatorHudState(mode="elevator_open", remaining_sec=250, raw_timer="4:10")

    # Confirm open and start boarding with sign slightly right-forward
    sm.step(frame, [], False, now=0.0, hud_state=hud_open, elevator=_elv(0.18, -0.18))
    sm.step(frame, [], False, now=0.2, hud_state=hud_open, elevator=_elv(0.18, -0.18))
    assert sm.state == "ELEVATOR_BOARD"

    # Sign scrolls off top of screen -> stays in ELEVATOR_BOARD well past old 2.5s cutoff
    acts1 = sm.step(frame, [], False, now=1.0, hud_state=hud_open, elevator=None)
    assert sm.state == "ELEVATOR_BOARD"
    assert acts1[0].kind == "move" and "D" in acts1[0].keys and "W" in acts1[0].keys

    # Second blind step zooms out to re-frame gate without spinning away
    acts2 = sm.step(frame, [], False, now=2.0, hud_state=hud_open, elevator=None)
    assert sm.state == "ELEVATOR_BOARD"
    assert acts2[0].kind == "zoom" and acts2[0].dir == "out"

    # Still stays in ELEVATOR_BOARD at 4.0s (> old 2.5s limit, <= 6.0s grace)
    acts3 = sm.step(frame, [], False, now=4.0, hud_state=hud_open, elevator=None)
    assert sm.state == "ELEVATOR_BOARD"
    assert acts3[0].kind in ("move", "hold", "zoom")

    # After 6.0s grace expires, cleanly returns to ELEVATOR_FIND
    sm.step(frame, [], False, now=6.5, hud_state=hud_open, elevator=None)
    assert sm.state == "ELEVATOR_FIND"


def test_board_via_flint_scans_360_and_orbits_orientation_independently() -> None:
    """Fix 2: Near FLINT without ELEVATOR sign zooms out, scans 360°, then orbits FLINT."""
    frame = _blank()
    sm = MineStateMachine(auto_elevator=True, smart_camera=True)
    hud_open = ElevatorHudState(mode="elevator_open", remaining_sec=240, raw_timer="4:00")
    flint_near = ElevatorTarget(
        cx=0.50, cy=0.65, entry_cx=0.50, entry_cy=0.68,
        bbox=(0.45, 0.62, 0.55, 0.70),
        dist_norm=0.18, dx_norm=0.0, dy_norm=0.18,
        confidence=0.80, source="flint_landmark",
    )

    sm.step(frame, [], False, now=0.0, hud_state=hud_open, elevator=flint_near)
    acts0 = sm.step(frame, [], False, now=0.2, hud_state=hud_open, elevator=flint_near)
    assert sm.state == "ELEVATOR_BOARD"
    # Step 1 near FLINT: move down a bit first to step away from FLINT's table
    assert acts0[0].kind == "move" and "S" in acts0[0].keys
    assert acts0[0].reason == "step_down_from_flint"

    # Step 2 near FLINT: zoom out
    acts1 = sm.step(frame, [], False, now=0.4, hud_state=hud_open, elevator=flint_near)
    assert acts1[0].kind == "zoom" and acts1[0].dir == "out"

    # Steps 3..8: 6 camera rotation steps covering 360°
    for i in range(6):
        acts_r = sm.step(frame, [], False, now=0.7 + i * 0.3, hud_state=hud_open, elevator=flint_near)
        assert acts_r[0].kind == "rotate"

    # Step 9: tethered tangential orbit around FLINT (flint is at dy=+0.18 -> tangent is (-1, 0) = A, not hardcoded W+A)
    acts_orb = sm.step(frame, [], False, now=3.0, hud_state=hud_open, elevator=flint_near)
    assert acts_orb[0].kind == "move"
    assert acts_orb[0].reason == "orbit_flint_to_gate"
    assert acts_orb[0].keys == ("A",)


def test_never_presses_e_on_return_to_surface_during_elevator_board() -> None:
    """Standing right at Elevator with [E] Return to Surface must NEVER press E."""
    frame = _blank()
    sm = MineStateMachine(auto_elevator=True, smart_camera=True)
    hud_open = ElevatorHudState(mode="elevator_open", remaining_sec=210, raw_timer="3:30")
    elv_close = _elv(0.05, -0.04)  # dist_norm ~ 0.064 <= ELEVATOR_BOARD_RADIUS (0.14)
    ret_prompt = PromptDetection(kind="return_surface", cx=0.43, cy=0.49, score=0.75, text_span=5.5)

    # Confirm ELEVATOR OPEN and enter ELEVATOR_BOARD
    sm.step(frame, [], False, now=0.0, hud_state=hud_open, elevator=elv_close, prompt=ret_prompt)
    acts = sm.step(frame, [], False, now=0.2, hud_state=hud_open, elevator=elv_close, prompt=ret_prompt)
    assert sm.state == "ELEVATOR_BOARD"
    assert not any(a.kind == "press_key" for a in acts), f"Pressed E on Return to Surface! {acts}"
    assert acts[0].kind == "move" and "D" in acts[0].keys
    assert acts[0].reason == "avoid_return_surface"


def test_elevator_cab_entry_waits_5s_then_walks_w_3s_without_jitter() -> None:
    """Reproduces ggg.mp4: at gate threshold (d=0.02, prompt=None), step inside once,
    press E, wait 5s, then walk W for 3s and resume normal mining (no back-and-forth jitter)."""
    frame = _blank()
    sm = MineStateMachine(auto_elevator=True, smart_camera=True)
    hud_open = ElevatorHudState(mode="elevator_open", remaining_sec=276, raw_timer="4:36")
    elv_at_gate = _elv(0.01, -0.02)  # exact ggg.mp4 distance (d ~ 0.022)

    # Confirm ELEVATOR OPEN -> enters ELEVATOR_BOARD and steps cleanly inside cab once ("W")
    sm.step(frame, [], False, now=0.0, hud_state=hud_open, elevator=elv_at_gate)
    acts_in = sm.step(frame, [], False, now=0.2, hud_state=hud_open, elevator=elv_at_gate)
    assert sm.state == "ELEVATOR_BOARD"
    assert acts_in[0].kind == "move" and acts_in[0].keys == ("W",)
    assert acts_in[0].reason == "enter_elevator_cab"

    # Next tick inside cab (even if translucent [E] prompt wasn't detected yet) -> holds and presses E!
    acts_e = sm.step(frame, [], False, now=0.6, hud_state=hud_open, elevator=_elv(-0.02, 0.02))
    assert sm.state == "ELEVATOR_RIDING"
    assert any(a.kind == "press_key" and a.key == "e" for a in acts_e)

    # Holds completely still for the full 5.0s wait (e.g. at 2.5s and 4.9s)
    hud_d1 = ElevatorHudState(mode="depth", remaining_sec=290, depth=1, raw_timer="4:50")
    acts_w1 = sm.step(frame, [], False, now=3.1, hud_state=hud_d1)
    assert sm.state == "ELEVATOR_RIDING"
    assert acts_w1[0].kind == "hold"

    acts_w2 = sm.step(frame, [], False, now=5.5, hud_state=hud_d1)
    assert sm.state == "ELEVATOR_RIDING"
    assert acts_w2[0].kind == "hold"

    # After 5.0s wait (at 0.6 + 5.0 = 5.6s) -> walks "W" for 3s (3000ms), then SEARCH (mine normally)!
    acts_exit = sm.step(frame, [], False, now=5.65, hud_state=hud_d1)
    assert sm.state == "SEARCH"
    assert sm.elevators_ridden == 1
    assert acts_exit[0].kind == "move"
    assert acts_exit[0].keys == ("W",)
    assert acts_exit[0].ms == 3000
    assert acts_exit[1].kind == "camera_overview"


def test_surface_return_resets_depth_on_short_countdown_and_open() -> None:
    """Fix 4: Returning to surface when timer <= lead_min or ELEVATOR OPEN resets current_depth to 0."""
    frame = _blank()
    sm = MineStateMachine(auto_elevator=True, elevator_lead_min=5.0)
    sm.current_depth = 2

    # Returned to surface with only 2:00 left (< 5:00 lead_min)
    hud_short = ElevatorHudState(mode="elevator_in", remaining_sec=120, raw_timer="2:00")
    sm.step(frame, [], False, now=0.0, hud_state=hud_short)
    sm.step(frame, [], False, now=0.2, hud_state=hud_short)
    assert sm.current_depth == 0
    assert sm.last_surface_return_event is True
    assert sm.state == "ELEVATOR_FIND"

    # Returned to surface directly into ELEVATOR OPEN
    sm2 = MineStateMachine(auto_elevator=True, elevator_lead_min=5.0)
    sm2.current_depth = 3
    hud_open = ElevatorHudState(mode="elevator_open", remaining_sec=200, raw_timer="3:20")
    sm2.step(frame, [], False, now=0.0, hud_state=hud_open)
    sm2.step(frame, [], False, now=0.2, hud_state=hud_open)
    assert sm2.current_depth == 0
    assert sm2.last_surface_return_event is True
    assert sm2.state == "ELEVATOR_FIND"


def test_ladder_climb_timeout_without_confirmation_does_not_false_count() -> None:
    """Fix 5: Unconfirmed ladder timeout must NOT increment ladders_climbed or current_depth."""
    frame = _blank()
    sm = MineStateMachine(auto_ladder=True)
    sm.current_depth = 1
    hud_d1 = ElevatorHudState(mode="depth", remaining_sec=200, depth=1, raw_timer="3:20")
    climb_prompt = PromptDetection(kind="interact_down", cx=0.50, cy=0.50, score=0.90, text_span=2.3)

    # Trigger ladder climb
    acts = sm.step(frame, [], False, now=0.0, hud_state=hud_d1, prompt=climb_prompt)
    assert sm.state == "LADDER_CLIMB"
    assert any(a.kind == "press_key" and a.key == "e" for a in acts)

    # Prompt disappears, NO dark fade, depth stays 1 -> after timeout, fail cleanly without incrementing!
    acts_done = sm.step(frame, [], False, now=3.0, hud_state=hud_d1, prompt=None, screen_dark=False)
    assert sm.state == "SEARCH"
    assert sm.ladders_climbed == 0
    assert sm.current_depth == 1
    assert sm.last_ladder_event is False
    assert acts_done[0].reason == "ladder_climb_failed"


def test_elevator_find_uses_spatial_memory_and_times_out() -> None:
    """Fix 6: ELEVATOR_FIND uses remembered elevator direction and respects search timeout."""
    from rbx_manager.features.auto_mine.state_machine import ELEVATOR_FIND_TIMEOUT_SEC

    frame = _blank()
    sm = MineStateMachine(auto_elevator=True, smart_camera=True, elevator_lead_min=5.0)
    hud_far = ElevatorHudState(mode="elevator_in", remaining_sec=600, raw_timer="10:00")
    hud_lead = ElevatorHudState(mode="elevator_in", remaining_sec=180, raw_timer="3:00")

    # Passively spot Elevator to the LEFT while mining on surface
    sm.step(frame, [_ore(0.3, 0.0)], False, now=0.0, hud_state=hud_far, elevator=_elv(-0.60, -0.35))

    # Timer drops under lead_min -> enters ELEVATOR_FIND; first sweep must bias LEFT toward memory
    sm.step(frame, [], False, now=1.0, hud_state=hud_lead)
    acts_sweep1 = sm.step(frame, [], False, now=1.2, hud_state=hud_lead)
    assert sm.state == "ELEVATOR_FIND"
    assert acts_sweep1[0].kind == "rotate" and acts_sweep1[0].dir == "left"

    # After 3 failed sweep scans, walks back toward remembered elevator via find_elevator_memory
    for i in range(2):
        sm.step(frame, [], False, now=1.5 + i * 0.2, hud_state=hud_lead)
    acts_mem = sm.step(frame, [], False, now=3.0, hud_state=hud_lead)
    assert acts_mem[0].kind == "move"
    assert acts_mem[0].reason == "find_elevator_memory"

    # If countdown goes back above lead_min (e.g. 25:00 > 5:00) with skip_surface=False -> normal mining!
    hud_over = ElevatorHudState(mode="elevator_in", remaining_sec=25 * 60, raw_timer="25:00")
    sm_norm = MineStateMachine(auto_elevator=True, smart_camera=True, elevator_lead_min=5.0, elevator_skip_surface_mining=False)
    ore = _ore(0.0, -0.25)
    for t_i in range(4):
        acts_n = sm_norm.step(frame, [ore], False, now=float(t_i), hud_state=hud_over)
        assert sm_norm.state == "APPROACH"
        assert acts_n[0].kind == "move"

    # Timeout after ELEVATOR_FIND_TIMEOUT_SEC cleanly returns to SEARCH
    acts_to = sm.step(frame, [], False, now=1.2 + ELEVATOR_FIND_TIMEOUT_SEC + 1.0, hud_state=hud_lead)
    assert sm.state == "SEARCH"
    assert acts_to[0].reason == "elevator_find_timeout"


def test_prompt_detector_rejects_bright_background_inflation() -> None:
    """Fix 7: Bright background blob next to [E] Ride Down / Talk must not inflate text_span."""
    from PIL import ImageDraw

    # Paint a bright solid white background object to the right of "[E] Ride Down"
    ride_img = Image.open(ELV_DIR / "elevator_prompt_ride.jpg").convert("RGB")
    base_ride = PromptDetector.detect(ride_img)
    assert base_ride is not None and base_ride.kind == "interact_down"

    ow, oh = ride_img.size
    noisy_ride = ride_img.copy()
    draw = ImageDraw.Draw(noisy_ride)
    # Paint a bright snowy patch starting slightly right of "Ride Down"
    px = int(base_ride.cx * ow)
    py = int(base_ride.cy * oh)
    draw.rectangle([px + 135, py - 25, px + 280, py + 35], fill=(242, 245, 250))

    res_ride = PromptDetector.detect(noisy_ride)
    assert res_ride is not None
    assert res_ride.kind == "interact_down", f"Bright background inflated ride prompt: {res_ride}"

    # Same test on "[E] Talk": bright snow patch to the right must NOT inflate Talk into interact_down!
    talk_img = Image.open(ELV_DIR / "depth2_prompt_flint.jpg").convert("RGB")
    base_talk = PromptDetector.detect(talk_img)
    assert base_talk is not None and base_talk.kind == "talk"

    noisy_talk = talk_img.copy()
    draw_t = ImageDraw.Draw(noisy_talk)
    tx = int(base_talk.cx * ow)
    ty = int(base_talk.cy * oh)
    draw_t.rectangle([tx + 95, ty - 20, tx + 210, ty + 30], fill=(240, 244, 248))

    res_talk = PromptDetector.detect(noisy_talk)
    assert res_talk is not None
    assert res_talk.kind == "talk", f"Bright background inflated talk prompt: {res_talk}"




