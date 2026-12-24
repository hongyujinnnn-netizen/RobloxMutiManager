"""WASD direction quantization and tethered random patrol stepping."""

from __future__ import annotations

import math
import random

from ._common import DIRECTIONS_8


def vector_to_wasd(dx: float, dy: float) -> tuple[tuple[str, ...], float, float]:
    """Convert screen-space direction vector (dx, dy) into 8-way WASD keys and unit vector."""
    if dx == 0.0 and dy == 0.0:
        return ("W",), 0.0, -1.0
    keys: list[str] = []
    adx, ady = abs(dx), abs(dy)
    tan_22_5 = 0.4142
    if dy < 0 and ady > tan_22_5 * adx:
        keys.append("W")
    elif dy > 0 and ady > tan_22_5 * adx:
        keys.append("S")
    if dx < 0 and adx > tan_22_5 * ady:
        keys.append("A")
    elif dx > 0 and adx > tan_22_5 * ady:
        keys.append("D")
    if not keys:
        keys.append("D" if dx >= 0 else "A")
    key_tuple = tuple(keys)
    for d_keys, ux, uy in DIRECTIONS_8:
        if d_keys == key_tuple:
            return d_keys, ux, uy
    mag = math.hypot(dx, dy) or 1.0
    return key_tuple, dx / mag, dy / mag


def pick_patrol_step(
    est_x: float,
    est_y: float,
    base_step_ms: int,
    last_dir_idx: int | None,
    blocked_dirs: set[int] | None = None,
) -> tuple[int, tuple[str, ...], float, float, int]:
    """Pick a smooth tethered 8-way patrol step avoiding blocked directions."""
    blocked = blocked_dirs or set()
    open_dirs = [i for i in range(len(DIRECTIONS_8)) if i not in blocked]
    if not open_dirs:
        open_dirs = list(range(len(DIRECTIONS_8)))

    max_radius = max(700.0, base_step_ms * 3.0)
    dist = math.hypot(est_x, est_y)
    if dist > max_radius:
        angle = math.atan2(-est_y, -est_x) + random.uniform(-0.75, 0.75)
        hx, hy = math.cos(angle), math.sin(angle)
        dir_idx = max(open_dirs, key=lambda i: DIRECTIONS_8[i][1] * hx + DIRECTIONS_8[i][2] * hy)
        keys, ux, uy = DIRECTIONS_8[dir_idx]
    else:
        candidates = list(open_dirs)
        if last_dir_idx is not None and len(candidates) > 1:
            opp = (last_dir_idx + 4) % len(DIRECTIONS_8)
            if opp in candidates:
                candidates.remove(opp)
        dir_idx = random.choice(candidates)
        keys, ux, uy = DIRECTIONS_8[dir_idx]

    dur_ms = int(round(base_step_ms * random.uniform(0.75, 1.25)))
    dur_ms = max(120, min(2000, dur_ms))
    return dir_idx, keys, ux, uy, dur_ms
