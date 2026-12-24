"""Shared vision grid constants, geometry helpers, and frame-diff utilities."""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image

# 8-way compass directions (keys, unit_dx, unit_dy in screen coordinates where +y is down)
DIRECTIONS_8: tuple[tuple[tuple[str, ...], float, float], ...] = (
    (("W",), 0.0, -1.0),
    (("W", "D"), 0.7071, -0.7071),
    (("D",), 1.0, 0.0),
    (("S", "D"), 0.7071, 0.7071),
    (("S",), 0.0, 1.0),
    (("S", "A"), -0.7071, 0.7071),
    (("A",), -1.0, 0.0),
    (("W", "A"), -0.7071, -0.7071),
)

# No-Go Landmark avoidance constants (160x90 visual grid, player at (80, 45))
LANDMARK_NO_APPROACH_DIST: float = 40.0
LANDMARK_RETREAT_DIST: float = 18.0
BRAZIER_MIN_DIST: float = 10.0
MEMORY_TTL_SEC: float = 6.0
YAW_DEG_PER_MS: float = 0.25
CELLS_PER_MS: float = 0.02

# Grid rects (x1, y1, x2, y2) covering Roblox / game HUD ignored by all detectors
HUD_MASK_RECTS: tuple[tuple[int, int, int, int], ...] = (
    (0, 0, 42, 11),      # top-left Roblox buttons
    (125, 0, 160, 22),   # top-right leaderboard panel
    (0, 36, 22, 64),     # left Shop / Index / Slow Mode buttons
    (150, 26, 160, 66),  # right egg / paw / chip buttons
    (0, 80, 160, 90),    # bottom hotbar + money
)

# Populated dynamically by registered landmark packs (see vision.landmarks).
LANDMARK_KIND_LABELS: dict[str, str] = {}

_GRID_W = 160
_GRID_H = 90
_HUD_MASK = np.zeros((_GRID_H, _GRID_W), dtype=bool)
for _hx1, _hy1, _hx2, _hy2 in HUD_MASK_RECTS:
    _HUD_MASK[_hy1:_hy2, _hx1:_hx2] = True

_PORTAL_X_MIN_RATIO = 0.14
_PORTAL_X_MAX_RATIO = 0.86
_PORTAL_Y_MIN = 4
_PORTAL_Y_MAX = 76

_VIEW_X_MIN_RATIO = 0.15
_VIEW_X_MAX_RATIO = 0.86
_VIEW_Y_MIN_BIRDSEYE = 0.22
_VIEW_Y_MAX_RATIO = 0.81
_VIEW_PLAYER_EXCLUDE_R = 7.8
_VIEW_DIFF_THRESHOLD = 36


def _clamp_bbox(x1: int, y1: int, x2: int, y2: int) -> tuple[int, int, int, int]:
    cx1 = max(0, min(_GRID_W - 1, int(x1)))
    cy1 = max(0, min(_GRID_H - 1, int(y1)))
    cx2 = max(cx1, min(_GRID_W - 1, int(x2)))
    cy2 = max(cy1, min(_GRID_H - 1, int(y2)))
    return cx1, cy1, cx2, cy2


def _bbox_iou(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    if ix2 < ix1 or iy2 < iy1:
        return 0.0
    inter = float((ix2 - ix1 + 1) * (iy2 - iy1 + 1))
    area_a = float(max(1, (ax2 - ax1 + 1) * (ay2 - ay1 + 1)))
    area_b = float(max(1, (bx2 - bx1 + 1) * (by2 - by1 + 1)))
    return inter / max(1.0, area_a + area_b - inter)


def _bbox_gap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    dx = max(0, ax1 - bx2, bx1 - ax2)
    dy = max(0, ay1 - by2, by1 - ay2)
    return math.hypot(dx, dy)


def _bbox_union(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


@dataclass(frozen=True)
class PortalInfo:
    """Detected glowing teleport portal / gate on the 160x90 visual obstacle grid."""

    gx: float
    gy: float
    bbox: tuple[int, int, int, int]
    arch_bbox: tuple[int, int, int, int]
    dist_edge: float
    ux: float
    uy: float
    cells: int


def detect_portals_from_array(arr: np.ndarray) -> list[PortalInfo]:
    gw, gh = _GRID_W, _GRID_H
    x_min = int(gw * _PORTAL_X_MIN_RATIO)
    x_max = int(gw * _PORTAL_X_MAX_RATIO)
    y_min = _PORTAL_Y_MIN
    y_max = _PORTAL_Y_MAX

    r = arr[:, :, 0].astype(np.int16)
    g = arr[:, :, 1].astype(np.int16)
    b = arr[:, :, 2].astype(np.int16)

    roi = np.zeros((gh, gw), dtype=bool)
    roi[y_min:y_max, x_min:x_max] = True
    roi[:11, :42] = False

    cyan_mask = (
        roi
        & (b >= 236)
        & (g >= 218)
        & ((g - r) >= 22)
        & ((b - r) >= 26)
        & ((b - g) <= 28)
    )
    if not np.any(cyan_mask):
        return []
    core_mask = cyan_mask & (b >= 245) & (g >= 232)

    red_annot = (r >= 170) & (g <= 80) & (b <= 80)
    valid_frame = (~cyan_mask) & (~red_annot)
    stone_mask = (
        valid_frame
        & (r <= 122)
        & (g <= 134)
        & (b <= 185)
        & ((r + g + b) <= 425)
        & (g >= r - 8)
    )
    tusk_mask = (
        valid_frame
        & (r >= 115)
        & (r <= 238)
        & (g >= 105)
        & (g <= 228)
        & (b >= 75)
        & (b <= 185)
        & ((r - b) >= 18)
        & (np.abs(r - g) <= 28)
    )
    fire_mask = valid_frame & (r >= 185) & (g >= 85) & (b <= 125) & ((r - b) >= 70)
    frame_mask = stone_mask | tusk_mask

    n, lbl, stats, cents = cv2.connectedComponentsWithStats(cyan_mask.astype(np.uint8), connectivity=8)
    found: list[PortalInfo] = []
    cx_g, cy_g = gw * 0.50, gh * 0.50

    for idx in range(1, n):
        cnt = int(stats[idx, cv2.CC_STAT_AREA])
        if cnt < 14:
            continue
        x1 = int(stats[idx, cv2.CC_STAT_LEFT])
        y1 = int(stats[idx, cv2.CC_STAT_TOP])
        bw = int(stats[idx, cv2.CC_STAT_WIDTH])
        bh = int(stats[idx, cv2.CC_STAT_HEIGHT])
        x2 = x1 + bw - 1
        y2 = y1 + bh - 1
        fill = cnt / float(bw * bh)
        core_cnt = int(np.count_nonzero((lbl[y1 : y2 + 1, x1 : x2 + 1] == idx) & core_mask[y1 : y2 + 1, x1 : x2 + 1]))
        core_ratio = core_cnt / float(cnt)

        if bh < 6 or fill < 0.46 or core_ratio < 0.72 or bh < bw * 0.68:
            continue

        pad_side = max(4, min(8, bw + 1))
        pad_top = max(3, min(6, max(3, bh // 2)))

        sy1 = max(y_min, y1 - pad_top)
        sy2 = min(y_max, y2 + 5)
        sx1 = max(x_min, x1 - pad_side - 4)
        sx2 = min(x_max, x2 + pad_side + 5)

        fire_cnt = int(np.count_nonzero(fire_mask[sy1:sy2, sx1:sx2]))
        tusk_cnt = int(np.count_nonzero(tusk_mask[sy1:sy2, sx1:sx2]))

        # Left, right, top framing bands
        ly1, ly2 = max(y_min, y1), min(y_max, y2 + 1)
        lx1, lx2 = max(x_min, x1 - pad_side), max(x_min, x1)
        rx1, rx2 = min(x_max, x2 + 1), min(x_max, x2 + pad_side + 1)
        ty1, ty2 = max(y_min, y1 - pad_top), max(y_min, y1)
        tx1, tx2 = max(x_min, x1 - 2), min(x_max, x2 + 3)

        l_tot = int(np.count_nonzero(valid_frame[ly1:ly2, lx1:lx2]))
        l_arch = int(np.count_nonzero(frame_mask[ly1:ly2, lx1:lx2]))
        l_stone = int(np.count_nonzero(stone_mask[ly1:ly2, lx1:lx2]))

        r_tot = int(np.count_nonzero(valid_frame[ly1:ly2, rx1:rx2]))
        r_arch = int(np.count_nonzero(frame_mask[ly1:ly2, rx1:rx2]))
        r_stone = int(np.count_nonzero(stone_mask[ly1:ly2, rx1:rx2]))

        t_tot = int(np.count_nonzero(valid_frame[ty1:ty2, tx1:tx2]))
        t_arch = int(np.count_nonzero(frame_mask[ty1:ty2, tx1:tx2]))
        t_stone = int(np.count_nonzero(stone_mask[ty1:ty2, tx1:tx2]))

        l_r = l_arch / max(1, l_tot)
        r_r = r_arch / max(1, r_tot)
        t_r = t_arch / max(1, t_tot)
        ring_tot = max(1, l_tot + r_tot + t_tot)
        ring_r = (l_arch + r_arch + t_arch) / ring_tot
        stone_r = (l_stone + r_stone + t_stone) / ring_tot
        framed_sides = int(l_r >= 0.30) + int(r_r >= 0.30) + int(t_r >= 0.30)

        is_portal = (
            framed_sides >= 2
            and ring_r >= 0.42
            and stone_r >= 0.28
            and (bh >= bw * 0.90 or fire_cnt >= 1 or tusk_cnt >= 8)
        ) or (
            cnt >= 55
            and bh >= 11
            and bh >= bw * 0.85
            and stone_r >= 0.30
            and framed_sides >= 1
        )
        if not is_portal:
            continue

        mx = float(cents[idx][0])
        my = float(cents[idx][1])
        arch_pad_x = max(5, int(round(bw * 0.75)))
        arch_pad_top = max(4, int(round(bh * 0.30)))
        arch_pad_bot = max(3, int(round(bh * 0.20)))
        ax1 = max(x_min, x1 - arch_pad_x)
        ax2 = min(x_max - 1, x2 + arch_pad_x)
        ay1 = max(y_min, y1 - arch_pad_top)
        ay2 = min(y_max - 1, y2 + arch_pad_bot)

        clx = min(max(cx_g, ax1), ax2)
        cly = min(max(cy_g, ay1), ay2)
        dist_edge = math.hypot(clx - cx_g, cly - cy_g)

        pdx = mx - cx_g
        pdy = my - cy_g
        pmag = math.hypot(pdx, pdy)
        if pmag > 1e-6:
            pux, puy = pdx / pmag, pdy / pmag
        else:
            pux, puy = 0.0, -1.0

        found.append(
            PortalInfo(
                gx=mx,
                gy=my,
                bbox=(x1, y1, x2, y2),
                arch_bbox=(ax1, ay1, ax2, ay2),
                dist_edge=dist_edge,
                ux=pux,
                uy=puy,
                cells=cnt,
            )
        )

    found.sort(key=lambda item: item.dist_edge)
    return found


def downsample_grid_bytes(
    img: Image.Image,
    grid_w: int = _GRID_W,
    grid_h: int = _GRID_H,
) -> bytes:
    rgb = img.convert("RGB") if img.mode != "RGB" else img
    resample = getattr(Image, "Resampling", Image).BILINEAR
    return rgb.resize((grid_w, grid_h), resample).tobytes()


def view_change_ratio_bytes(
    ab: bytes,
    bb: bytes,
    y_min_ratio: float | None = None,
    *,
    grid_w: int = _GRID_W,
    grid_h: int = _GRID_H,
    x_min_ratio: float = _VIEW_X_MIN_RATIO,
    x_max_ratio: float = _VIEW_X_MAX_RATIO,
    y_max_ratio: float = _VIEW_Y_MAX_RATIO,
    player_exclude_r: float = _VIEW_PLAYER_EXCLUDE_R,
    threshold: int = _VIEW_DIFF_THRESHOLD,
) -> float:
    gw, gh = grid_w, grid_h
    x_min, x_max = int(gw * x_min_ratio), int(gw * x_max_ratio)
    y_min_r = _VIEW_Y_MIN_BIRDSEYE if y_min_ratio is None else y_min_ratio
    y_min, y_max = int(gh * y_min_r), int(gh * y_max_ratio)
    cx_g, cy_g = gw * 0.50, gh * 0.50
    excl_r2 = player_exclude_r**2
    thr = threshold
    changed = 0
    total = 0
    for y in range(y_min, y_max):
        off = y * gw * 3
        dy = y - cy_g
        dy2 = dy * dy
        for x in range(x_min, x_max):
            dx = x - cx_g
            if (dx * dx + dy2) < excl_r2:
                continue
            total += 1
            i = off + x * 3
            if (
                abs(ab[i] - bb[i])
                + abs(ab[i + 1] - bb[i + 1])
                + abs(ab[i + 2] - bb[i + 2])
            ) >= thr:
                changed += 1
    return changed / max(1, total)
