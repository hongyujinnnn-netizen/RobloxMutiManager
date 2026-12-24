"""Offline tests for No-Go Landmark detection, ObstacleMap integration,
choose_safe_direction, NoGoMemory, config defaults, and frame performance.
"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path

import pytest
from PIL import Image

from rbx_manager.features.switch_hit.config import SwitchHitConfig
from rbx_manager.vision._common import DIRECTIONS_8
from rbx_manager.vision.landmarks import Landmark, LandmarkDetector, NoGoMemory
from rbx_manager.vision.obstacles import ObstacleMap, choose_safe_direction

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "nogo"
FLOOR_DIR = Path(__file__).resolve().parent / "fixtures" / "floor"
LABELS = json.loads((FIXTURE_DIR / "labels.json").read_text(encoding="utf-8"))

POSITIVE_CASES = [
    pytest.param(name, meta["kind"], tuple(meta["bbox"]), id=name)
    for name, meta in sorted(LABELS.items())
]


def _negative_paths() -> list[Path]:
    paths = sorted(FIXTURE_DIR.glob("neg_*.jpg"))
    if FLOOR_DIR.is_dir():
        for ext in ("*.jpg", "*.jpeg", "*.png"):
            paths.extend(sorted(FLOOR_DIR.glob(ext)))
    return paths


NEGATIVE_CASES = [pytest.param(p, id=p.name) for p in _negative_paths()]


def _bbox_iou(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1 = max(ax1, bx1)
    iy1 = max(ay1, by1)
    ix2 = min(ax2, bx2)
    iy2 = min(ay2, by2)
    if ix2 < ix1 or iy2 < iy1:
        return 0.0
    inter = float((ix2 - ix1 + 1) * (iy2 - iy1 + 1))
    area_a = float(max(1, (ax2 - ax1 + 1) * (ay2 - ay1 + 1)))
    area_b = float(max(1, (bx2 - bx1 + 1) * (by2 - by1 + 1)))
    return inter / max(1.0, area_a + area_b - inter)


def _point_in_bbox(gx: float, gy: float, bbox: tuple[int, int, int, int]) -> bool:
    x1, y1, x2, y2 = bbox
    return (x1 <= gx <= x2) and (y1 <= gy <= y2)


@pytest.mark.parametrize("filename,expected_kind,expected_bbox", POSITIVE_CASES)
def test_detects_landmark(
    filename: str, expected_kind: str, expected_bbox: tuple[int, int, int, int]
) -> None:
    img = Image.open(FIXTURE_DIR / filename).convert("RGB")
    landmarks = LandmarkDetector.detect(img)
    matches = [
        lm
        for lm in landmarks
        if lm.kind == expected_kind
        and (
            _bbox_iou(lm.keepout, expected_bbox) >= 0.30
            or _point_in_bbox(lm.gx, lm.gy, expected_bbox)
        )
    ]
    assert matches, (
        f"Expected {expected_kind} overlapping {expected_bbox} in {filename}; "
        f"got {[(lm.kind, lm.keepout, round(lm.confidence, 2)) for lm in landmarks]}"
    )


@pytest.mark.parametrize("neg_path", NEGATIVE_CASES)
def test_no_false_positive(neg_path: Path) -> None:
    img = Image.open(neg_path).convert("RGB")
    landmarks = LandmarkDetector.detect(img)
    high_conf = [lm for lm in landmarks if lm.confidence >= 0.5]
    assert not high_conf, (
        f"False positive(s) in {neg_path.name}: "
        f"{[(lm.kind, lm.keepout, round(lm.confidence, 2)) for lm in high_conf]}"
    )


@pytest.mark.parametrize("filename,expected_kind,expected_bbox", POSITIVE_CASES)
def test_obstacle_map_blocks_direction(
    filename: str, expected_kind: str, expected_bbox: tuple[int, int, int, int]
) -> None:
    img = Image.open(FIXTURE_DIR / filename).convert("RGB")
    omap = ObstacleMap.build(img)
    x1, y1, x2, y2 = expected_bbox
    cx, cy = (x1 + x2) * 0.5, (y1 + y2) * 0.5
    dx, dy = cx - ObstacleMap.GRID_W * 0.50, cy - ObstacleMap.GRID_H * 0.50
    sec = ObstacleMap.direction_index(dx, dy)
    blocked = omap.blocked_indices()
    assert sec in blocked, (
        f"Sector {sec} toward {expected_kind} ({filename}) not in blocked={sorted(blocked)}; "
        f"scores={[round(s, 2) for s in omap.scores]}"
    )


@pytest.mark.parametrize("filename,expected_kind,expected_bbox", POSITIVE_CASES)
def test_safe_move_redirects(
    filename: str, expected_kind: str, expected_bbox: tuple[int, int, int, int]
) -> None:
    img = Image.open(FIXTURE_DIR / filename).convert("RGB")
    omap = ObstacleMap.build(img)
    x1, y1, x2, y2 = expected_bbox
    cx, cy = (x1 + x2) * 0.5, (y1 + y2) * 0.5
    dx, dy = cx - ObstacleMap.GRID_W * 0.50, cy - ObstacleMap.GRID_H * 0.50
    mag = math.hypot(dx, dy) or 1.0
    ux, uy = dx / mag, dy / mag

    _keys, sux, suy, reason = choose_safe_direction(omap, ux, uy)
    dot = sux * ux + suy * uy
    assert dot <= 0.1 + 1e-6, (
        f"choose_safe_direction did not redirect away from {expected_kind} in {filename}: "
        f"in=({ux:.2f},{uy:.2f}) out=({sux:.2f},{suy:.2f}) dot={dot:.2f} reason={reason}"
    )
    assert reason is not None


def test_perf() -> None:
    images = [
        Image.open(FIXTURE_DIR / name).convert("RGB")
        for name in sorted(LABELS.keys())
    ]
    # Warm-up (JIT / OpenCV init)
    ObstacleMap.build(images[0])
    times_ms: list[float] = []
    for img in images:
        t0 = time.perf_counter()
        ObstacleMap.build(img)
        times_ms.append((time.perf_counter() - t0) * 1000.0)
    worst = max(times_ms)
    avg = sum(times_ms) / len(times_ms)
    assert worst < 25.0, f"ObstacleMap.build too slow: max={worst:.1f}ms avg={avg:.1f}ms ({[round(t,1) for t in times_ms]})"


def test_avoid_landmarks_false_skips_detector(monkeypatch: pytest.MonkeyPatch) -> None:
    def _fail(*_args, **_kwargs):
        raise AssertionError("LandmarkDetector.detect should not be called when avoid_landmarks=False")

    monkeypatch.setattr(LandmarkDetector, "detect", _fail)
    monkeypatch.setattr(LandmarkDetector, "detect_from_array", _fail)
    img = Image.open(FIXTURE_DIR / "01_brazier_stairs_front.jpg").convert("RGB")
    omap = ObstacleMap.build(img, avoid_landmarks=False)
    assert omap.landmarks == []


def test_old_profile_loads_defaults() -> None:
    old_data = {
        "enabled": True,
        "move_mode": "auto_monster",
        "smart_camera": True,
        "wall_stuck_timeout_sec": 5.0,
        "wall_escape_hold_ms": 1000,
    }
    cfg = SwitchHitConfig.from_dict(old_data)
    assert cfg.avoid_landmarks is True
    assert cfg.landmark_safe_distance == 40
    # Clamp check
    assert SwitchHitConfig.from_dict({"landmark_safe_distance": 5}).landmark_safe_distance == 15
    assert SwitchHitConfig.from_dict({"landmark_safe_distance": 200}).landmark_safe_distance == 70


def test_nogo_memory_rotation_and_decay() -> None:
    mem = NoGoMemory()
    lm = Landmark(
        kind="brazier_stairs",
        bbox=(70, 15, 90, 30),
        keepout=(66, 10, 94, 34),
        gx=80.0,
        gy=22.0,
        dist_edge=11.0,
        ux=0.0,
        uy=-1.0,
        confidence=0.85,
    )
    mem.update([lm], now=100.0)
    assert 0 in mem.blocked_dirs(now=100.5)

    # Rotate camera right by 90 deg -> landmark shifts left (~index 6 = A)
    mem.on_camera_rotate("right", duration_ms=360)  # 0.25 deg/ms * 360 = 90 deg
    blocked = mem.blocked_dirs(now=101.0)
    assert 6 in blocked and 0 not in blocked

    # After TTL expires, memory clears
    assert mem.blocked_dirs(now=110.0) == set()


def test_engine_safe_move_redirects_and_logs() -> None:
    import threading
    from rbx_manager.farm.base import TaskContext
    from rbx_manager.features.switch_hit.task import SwitchHitTask

    class _DummyController:
        def __init__(self) -> None:
            self.calls: list[tuple[tuple[str, ...], int]] = []

        def hold_movement_keys(self, keys, dur_ms, stop_event=None) -> bool:
            self.calls.append((tuple(keys), int(dur_ms)))
            return True

        def rotate_camera(self, direction, duration_ms=0, stop_event=None) -> bool:
            return True

        def release_all(self, *_a, **_kw) -> None:
            pass

    logs: list[str] = []
    ctrl = _DummyController()
    ctx = TaskContext(
        controller=ctrl,
        stop_event=threading.Event(),
        input_paused=threading.Event(),
        lock=threading.Lock(),
        emit_status=lambda *_a, **_kw: None,
        log=logs.append,
        stats={},
        get_settings=lambda: None,
    )
    task = SwitchHitTask(ctx)
    img = Image.open(FIXTURE_DIR / "01_brazier_stairs_front.jpg").convert("RGB")
    omap = ObstacleMap.build(img)

    ok, skeys, sux, suy, sdur = task._safe_move(
        ("W",), 0.0, -1.0, 400, omap, tag="AUTO MONSTER", avoid_landmarks=True, safe_distance=40.0, frame=img
    )
    assert ok is True
    assert skeys != ("W",)
    assert suy >= -0.1  # redirected away from stairs at top
    assert ctrl.calls and ctrl.calls[0][0] == skeys
    assert any("[AUTO MONSTER] No-go brazier stairs: W → " in line for line in logs), f"Unexpected logs: {logs}"


def test_closer_landmark_blocks_target_beyond_stairs() -> None:
    img = Image.open(FIXTURE_DIR / "01_brazier_stairs_front.jpg").convert("RGB")
    omap = ObstacleMap.build(img)
    # Monster at (80, 10) is beyond the stairs (dist ~35 > stairs dist_edge ~6)
    assert omap.has_closer_landmark_on_vector(0.0, -35.0, 35.0) is True
    assert omap.is_path_blocked(80.0, 10.0) is True
    # Monster behind player at (80, 75) is away from stairs
    assert omap.has_closer_landmark_on_vector(0.0, 30.0, 30.0) is False

