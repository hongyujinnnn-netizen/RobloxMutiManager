"""Visual navigation, monster motion tracking, obstacle/portal avoidance, and wall-stuck recovery.

Ported cleanly from Switchhit_core/switch_hit_bot.py for Windows PC Roblox Player.
"""

from __future__ import annotations

import math
import random
import time
from collections import deque
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image, ImageDraw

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

LANDMARK_KIND_LABELS: dict[str, str] = {
    "brazier_stairs": "brazier stairs",
    "exchange_station": "exchange station",
    "portal_arch": "portal arch",
    "brazier": "fire brazier",
}

_GRID_W = 160
_GRID_H = 90
_HUD_MASK = np.zeros((_GRID_H, _GRID_W), dtype=bool)
for _hx1, _hy1, _hx2, _hy2 in HUD_MASK_RECTS:
    _HUD_MASK[_hy1:_hy2, _hx1:_hx2] = True


def _build_sector_lut() -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Precompute 8-sector ring masks and weights for vectorized ObstacleMap scoring."""
    gw, gh = _GRID_W, _GRID_H
    x_min, x_max = int(gw * 0.14), int(gw * 0.86)
    y_min, y_max = int(gh * 0.16), int(gh * 0.82)
    ys, xs = np.mgrid[0:gh, 0:gw]
    dx = xs - (gw * 0.50)
    dy = ys - (gh * 0.50)
    dist = np.hypot(dx, dy)
    roi = np.zeros((gh, gw), dtype=bool)
    roi[y_min:y_max, x_min:x_max] = True
    ring = roi & (dist >= 6.5) & (dist <= 28.0)
    ang = np.arctan2(dy, dx)
    sector_idx = np.mod(np.round((ang + math.pi / 2.0) / (math.pi / 4.0)).astype(np.int32), 8)
    w_close = np.where(dist <= 18.0, 1.6, 1.0).astype(np.float32)
    sector_tot = np.array([max(1, int(np.count_nonzero(ring & (sector_idx == k)))) for k in range(8)], dtype=np.float32)
    return ring, sector_idx, w_close, sector_tot


_SECTOR_RING, _SECTOR_IDX, _SECTOR_W_CLOSE, _SECTOR_TOT = _build_sector_lut()


@dataclass(frozen=True)
class Landmark:
    """Detected world no-go landmark on the 160x90 visual navigation grid."""

    kind: str  # "brazier_stairs" | "exchange_station" | "portal_arch" | "brazier"
    bbox: tuple[int, int, int, int]
    keepout: tuple[int, int, int, int]
    gx: float
    gy: float
    dist_edge: float
    ux: float
    uy: float
    confidence: float


def _clamp_bbox(x1: int, y1: int, x2: int, y2: int) -> tuple[int, int, int, int]:
    cx1 = max(0, min(_GRID_W - 1, int(x1)))
    cy1 = max(0, min(_GRID_H - 1, int(y1)))
    cx2 = max(cx1, min(_GRID_W - 1, int(x2)))
    cy2 = max(cy1, min(_GRID_H - 1, int(y2)))
    return cx1, cy1, cx2, cy2


def _make_landmark(
    kind: str,
    bbox: tuple[int, int, int, int],
    keepout: tuple[int, int, int, int],
    confidence: float,
) -> Landmark:
    cx_g, cy_g = _GRID_W * 0.50, _GRID_H * 0.50
    bx1, by1, bx2, by2 = _clamp_bbox(*bbox)
    kx1, ky1, kx2, ky2 = _clamp_bbox(*keepout)
    gx = (kx1 + kx2) * 0.5
    gy = (ky1 + ky2) * 0.5
    clx = min(max(cx_g, kx1), kx2)
    cly = min(max(cy_g, ky1), ky2)
    dist_edge = math.hypot(clx - cx_g, cly - cy_g)
    dx, dy = gx - cx_g, gy - cy_g
    mag = math.hypot(dx, dy)
    if mag > 1e-6:
        ux, uy = dx / mag, dy / mag
    else:
        ux, uy = 0.0, -1.0
    return Landmark(
        kind=kind,
        bbox=(bx1, by1, bx2, by2),
        keepout=(kx1, ky1, kx2, ky2),
        gx=gx,
        gy=gy,
        dist_edge=dist_edge,
        ux=ux,
        uy=uy,
        confidence=max(0.0, min(1.0, float(confidence))),
    )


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


class LandmarkDetector:
    """Pure-image detector for no-go world landmarks on the 160x90 visual grid.

    Sub-detectors:
      A. Fire braziers (orange/yellow flame + stone/brick pedestal below)
      B. Brazier stairway / gate (brazier pairs or parallel slate step edges)
      C. Snowflake Exchange station (bright cyan-ice hexagon on slate base + cues)
      D. Portal arches (cyan glow portals + glow-less beige tusk + stone pillars)
    """

    GRID_W = _GRID_W
    GRID_H = _GRID_H

    @classmethod
    def _detect_braziers(
        cls,
        r: np.ndarray,
        g: np.ndarray,
        b: np.ndarray,
        valid: np.ndarray,
    ) -> list[Landmark]:
        fire = valid & (
            ((r >= 195) & (g >= 95) & (b <= 115) & ((r - b) >= 95))
            | ((r >= 230) & (g >= 150) & (b <= 150))
        )
        n, _lbl, stats, _ = cv2.connectedComponentsWithStats(fire.astype(np.uint8), connectivity=8)
        out: list[Landmark] = []
        for i in range(1, n):
            area = int(stats[i, cv2.CC_STAT_AREA])
            if area < 4:
                continue
            x = int(stats[i, cv2.CC_STAT_LEFT])
            y = int(stats[i, cv2.CC_STAT_TOP])
            bw = int(stats[i, cv2.CC_STAT_WIDTH])
            bh = int(stats[i, cv2.CC_STAT_HEIGHT])
            x2, y2 = x + bw - 1, y + bh - 1

            # Pedestal check: 1..8 cells below flame must contain >= 30% brick/stone
            py1 = min(cls.GRID_H - 1, y2 + 1)
            py2 = min(cls.GRID_H, y2 + 1 + max(4, min(8, bh + 2)))
            px1 = max(0, x - 2)
            px2 = min(cls.GRID_W, x2 + 3)
            if py2 <= py1 or px2 <= px1:
                continue
            sr = r[py1:py2, px1:px2]
            sg = g[py1:py2, px1:px2]
            sb = b[py1:py2, px1:px2]
            sv = valid[py1:py2, px1:px2]
            v_cnt = int(np.count_nonzero(sv))
            if v_cnt < 3:
                continue
            mx = np.maximum(np.maximum(sr, sg), sb)
            mn = np.minimum(np.minimum(sr, sg), sb)
            brick = sv & (sr <= 185) & (sg <= 165) & (sb <= 185) & ((mx - mn) <= 65) & ((sr + sg + sb) <= 500)
            if (np.count_nonzero(brick) / float(v_cnt)) < 0.30:
                continue

            pad = max(3, int(round(0.6 * bw)))
            keep = _clamp_bbox(x - pad, y - pad, x2 + pad, y2 + pad)
            out.append(_make_landmark("brazier", (x, y, x2, y2), keep, 0.75))
        return out

    @classmethod
    def _detect_portal_arches(
        cls,
        r: np.ndarray,
        g: np.ndarray,
        b: np.ndarray,
        valid: np.ndarray,
        braziers: list[Landmark],
        portals: list[PortalInfo] | None = None,
    ) -> list[Landmark]:
        # Glow-less path: beige/tan tall curved tusks seated on stone brick pillars
        tusk_mask = (
            valid
            & (r >= 115)
            & (r <= 238)
            & (g >= 105)
            & (g <= 228)
            & (b >= 75)
            & (b <= 185)
            & ((r - b) >= 18)
            & (np.abs(r - g) <= 28)
        )
        stone_mask = (
            valid
            & (r <= 122)
            & (g <= 134)
            & (b <= 185)
            & ((r + g + b) <= 425)
            & (g >= r - 8)
        )
        cyan_glow_mask = (
            valid
            & (b >= 236)
            & (g >= 218)
            & ((g - r) >= 22)
            & ((b - r) >= 26)
            & ((b - g) <= 28)
        )

        n, _lbl, stats, _ = cv2.connectedComponentsWithStats(tusk_mask.astype(np.uint8), connectivity=8)
        tusk_pillars: list[tuple[tuple[int, int, int, int], tuple[int, int, int, int]]] = []
        for i in range(1, n):
            area = int(stats[i, cv2.CC_STAT_AREA])
            x = int(stats[i, cv2.CC_STAT_LEFT])
            y = int(stats[i, cv2.CC_STAT_TOP])
            bw = int(stats[i, cv2.CC_STAT_WIDTH])
            bh = int(stats[i, cv2.CC_STAT_HEIGHT])
            if area < 15 or bh < 6 or bh < 1.35 * bw:
                continue
            x2, y2 = x + bw - 1, y + bh - 1

            # Stone pillar box below/beside tusk
            px1 = max(0, x - 4)
            px2 = min(cls.GRID_W, x2 + 5)
            py1 = max(0, y2 - 2)
            py2 = min(cls.GRID_H, y2 + max(8, bh // 2))
            if py2 <= py1 or px2 <= px1:
                continue
            sv = valid[py1:py2, px1:px2]
            v_cnt = int(np.count_nonzero(sv))
            if v_cnt < 10:
                continue
            st_ratio = np.count_nonzero(stone_mask[py1:py2, px1:px2]) / float(v_cnt)
            if st_ratio < 0.35:
                continue
            pillar_bbox = _clamp_bbox(x - 3, y, x2 + 3, min(cls.GRID_H - 1, y2 + max(8, int(round(bh * 0.65)))))
            tusk_pillars.append(((x, y, x2, y2), pillar_bbox))

        out: list[Landmark] = []
        used = [False] * len(tusk_pillars)

        # Pair adjacent tusk+pillar columns into one complete portal arch
        for i in range(len(tusk_pillars)):
            if used[i]:
                continue
            tb1, pb1 = tusk_pillars[i]
            cx1, cy1 = (tb1[0] + tb1[2]) * 0.5, (tb1[1] + tb1[3]) * 0.5
            best_j = -1
            best_dx = 999.0
            for j in range(i + 1, len(tusk_pillars)):
                if used[j]:
                    continue
                tb2, _pb2 = tusk_pillars[j]
                cx2, cy2 = (tb2[0] + tb2[2]) * 0.5, (tb2[1] + tb2[3]) * 0.5
                dx = abs(cx2 - cx1)
                dy = abs(cy2 - cy1)
                if 6.0 <= dx <= 52.0 and dy <= 14.0 and dx < best_dx:
                    best_dx = dx
                    best_j = j

            if best_j >= 0:
                used[i] = True
                used[best_j] = True
                tb2, pb2 = tusk_pillars[best_j]
                raw_bb = _bbox_union(tb1, tb2)
                arch_bb = _bbox_union(pb1, pb2)
                keep = _clamp_bbox(arch_bb[0] - 5, arch_bb[1] - 3, arch_bb[2] + 5, arch_bb[3] + 6)
            else:
                used[i] = True
                raw_bb = tb1
                keep = _clamp_bbox(pb1[0] - 6, pb1[1] - 3, pb1[2] + 6, pb1[3] + 5)

            # Check supporting brazier (<= 15 cells) or cyan glow (<= 12 cells)
            has_brazier = any(_bbox_gap(keep, bz.bbox) <= 15.0 for bz in braziers)
            cy1_s = max(0, keep[1] - 12)
            cy2_s = min(cls.GRID_H, keep[3] + 13)
            cx1_s = max(0, keep[0] - 12)
            cx2_s = min(cls.GRID_W, keep[2] + 13)
            has_cyan = int(np.count_nonzero(cyan_glow_mask[cy1_s:cy2_s, cx1_s:cx2_s])) >= 6
            conf = 0.90 if (has_brazier or has_cyan) else 0.72
            out.append(_make_landmark("portal_arch", raw_bb, keep, conf))

        # Include detected glowing cyan portals as portal_arch landmarks too
        if portals:
            for p in portals:
                if p.dist_edge <= LANDMARK_NO_APPROACH_DIST or p.cells >= 48:
                    out.append(_make_landmark("portal_arch", p.bbox, p.arch_bbox, 0.85))
        return out

    @classmethod
    def _detect_exchange_stations(
        cls,
        r: np.ndarray,
        g: np.ndarray,
        b: np.ndarray,
        valid: np.ndarray,
        braziers: list[Landmark],
    ) -> list[Landmark]:
        # Cue 1: Bright glowing cyan-ice hexagonal platform seated on dark-slate base
        ice = (
            valid
            & (b >= 235)
            & (g >= 205)
            & (r >= 95)
            & ((b - r) >= 38)
            & ((g - r) >= 16)
        )
        # Open(3x3) severs narrow bridges to snow/ice patches; Close(5x5) fills hex grid lines
        ice_o = cv2.morphologyEx(ice.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        ice_c = cv2.morphologyEx(ice_o, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
        ice_c[_HUD_MASK] = 0

        contours, _ = cv2.findContours(ice_c, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return []

        slate_all = (
            valid
            & (r >= 70)
            & (r <= 175)
            & (g >= 75)
            & (g <= 185)
            & (b >= 95)
            & (b <= 215)
            & ((b - r) >= 8)
            & ((b - r) <= 55)
        )
        white_rim_all = valid & (r >= 210) & (g >= 228) & (b >= 242)
        socket_grey_all = (
            valid
            & (r >= 145)
            & (r <= 220)
            & (g >= 155)
            & (g <= 230)
            & (b >= 180)
            & (b <= 245)
            & ((b - r) <= 40)
            & (~((r >= 225) & (g >= 235)))
        )

        out: list[Landmark] = []
        for cnt in contours:
            x, y, bw, bh = cv2.boundingRect(cnt)
            x2, y2 = x + bw - 1, y + bh - 1
            if bw < 18 or bh < 10 or bw < bh * 0.95:
                continue
            if x <= 2 or x2 >= cls.GRID_W - 3 or y2 >= 78:
                continue

            # Fill interior so bright white-cyan center of hexagon counts toward area/solidity
            filled = np.zeros((cls.GRID_H, cls.GRID_W), dtype=np.uint8)
            cv2.drawContours(filled, [cnt], -1, 1, thickness=cv2.FILLED)
            filled_area = int(np.count_nonzero(filled))
            if filled_area < 140 or filled_area > 2400:
                continue
            hull = cv2.convexHull(cnt)
            hull_area = float(cv2.contourArea(hull))
            solidity = filled_area / max(1.0, hull_area)
            if solidity < 0.72:
                continue

            # Verify glowing rim + dark-slate platform base (separates exchange station from snow/ice rivers)
            dil_rim = cv2.dilate(filled, np.ones((9, 9), np.uint8))
            rim_mask = (dil_rim > 0) & (filled == 0) & valid
            rim_ratio = np.count_nonzero(rim_mask & white_rim_all) / float(max(1, np.count_nonzero(rim_mask)))

            dil_outer = cv2.dilate(filled, np.ones((25, 25), np.uint8))
            outer_mask = (dil_outer > 0) & (dil_rim == 0) & valid
            outer_slate = np.count_nonzero(outer_mask & slate_all) / float(max(1, np.count_nonzero(outer_mask)))

            by1_s, by2_s = min(cls.GRID_H - 1, y2 + 3), min(cls.GRID_H, y2 + 16)
            bx1_s, bx2_s = max(0, x - 6), min(cls.GRID_W, x2 + 7)
            bot_outer = outer_mask[by1_s:by2_s, bx1_s:bx2_s]
            bot_slate = np.count_nonzero(bot_outer & slate_all[by1_s:by2_s, bx1_s:bx2_s]) / float(
                max(1, np.count_nonzero(bot_outer))
            )
            if rim_ratio < 0.20 or outer_slate < 0.16 or bot_slate < 0.18:
                continue

            cues = 1  # Cue 1: bright cyan-ice hexagon on slate base

            # Cue 2: floating dark-blue billboard above OR >= 3 light-grey heart sockets around border
            bb_y1, bb_y2 = max(0, y - 13), min(cls.GRID_H, y + 2)
            bb_x1, bb_x2 = max(0, x - 4), min(cls.GRID_W, x2 + 5)
            br_s, bg_s, bb_s = r[bb_y1:bb_y2, bb_x1:bb_x2], g[bb_y1:bb_y2, bb_x1:bb_x2], b[bb_y1:bb_y2, bb_x1:bb_x2]
            bv_s = valid[bb_y1:bb_y2, bb_x1:bb_x2]
            billboard_px = int(
                np.count_nonzero(bv_s & (br_s <= 70) & (bg_s <= 125) & (bb_s >= 100) & ((bb_s - br_s) >= 45))
            )
            ring_sockets = (dil_outer > 0) & (filled == 0) & socket_grey_all
            ns, _ls, st_s, _ = cv2.connectedComponentsWithStats(ring_sockets.astype(np.uint8), connectivity=8)
            socket_blobs = sum(1 for k in range(1, ns) if 6 <= int(st_s[k, cv2.CC_STAT_AREA]) <= 160)
            if billboard_px >= 10 or socket_blobs >= 3:
                cues += 1

            # Cue 3: adjacent fire brazier within 24 cells of hexagon core
            adj_braziers = [bz for bz in braziers if _bbox_gap((x, y, x2, y2), bz.bbox) <= 24.0]
            if adj_braziers:
                cues += 1

            if cues < 2:
                continue

            # Pad hexagon core to cover glowing rim, 5 heart sockets, and surrounding octagonal steps
            pad_x = max(12, int(round(bw * 0.45)))
            pad_y = max(10, int(round(bh * 0.55)))
            keep = _clamp_bbox(x - pad_x, y - pad_y, x2 + pad_x, y2 + pad_y)
            for bz in adj_braziers:
                keep = _bbox_union(keep, bz.keepout)
            conf = min(0.95, 0.50 + 0.20 * cues)
            out.append(_make_landmark("exchange_station", (x, y, x2, y2), keep, conf))
        return out

    @classmethod
    def _detect_brazier_stairs(
        cls,
        arr: np.ndarray,
        r: np.ndarray,
        g: np.ndarray,
        b: np.ndarray,
        valid: np.ndarray,
        braziers: list[Landmark],
        existing_structures: list[Landmark],
    ) -> list[Landmark]:
        out: list[Landmark] = []

        # Only use braziers that do not already belong to a portal arch or exchange station
        free_braziers = [
            bz
            for bz in braziers
            if not any(_bbox_gap(st.keepout, bz.bbox) <= 8.0 for st in existing_structures)
        ]

        # Rule 1: Brazier pair gate (front view — two braziers flanking the stairway)
        for i in range(len(free_braziers)):
            b1 = free_braziers[i]
            for j in range(i + 1, len(free_braziers)):
                b2 = free_braziers[j]
                if abs(b1.gy - b2.gy) <= 12.0 and 12.0 <= abs(b1.gx - b2.gx) <= 110.0:
                    mid_x = (b1.gx + b2.gx) * 0.5
                    mid_y = (b1.gy + b2.gy) * 0.5
                    # Skip pairs belonging to a portal arch or exchange station
                    if any(
                        st.keepout[0] <= mid_x <= st.keepout[2] and st.keepout[1] <= mid_y <= st.keepout[3]
                        for st in existing_structures
                    ):
                        continue
                    x1 = min(b1.bbox[0], b2.bbox[0])
                    x2 = max(b1.bbox[2], b2.bbox[2])
                    y1 = min(b1.bbox[1], b2.bbox[1])
                    y2 = max(b1.bbox[3], b2.bbox[3])
                    pad = 5
                    keep = _clamp_bbox(x1 - pad, y1 - 8, x2 + pad, y2 + 12)
                    out.append(_make_landmark("brazier_stairs", (x1, y1, x2, y2), keep, 0.80))

        # Rule 2: Step-edge parallel slate lines (side/diagonal/front views)
        red_annot = (r >= 170) & (g <= 75) & (b <= 75)
        slate = (
            valid
            & (r >= 65)
            & (r <= 175)
            & (g >= 70)
            & (g <= 185)
            & (b >= 90)
            & (b <= 220)
            & ((b - r) >= 12)
            & ((b - r) <= 65)
        )
        pine_green = (g >= r + 8) & (g >= b - 4) & (r <= 85) & (g <= 115) & (b <= 95)

        gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
        edges = cv2.Canny(gray, 28, 85)
        strong_edges = cv2.Canny(gray, 45, 125)
        edges[_HUD_MASK] = 0
        strong_edges[_HUD_MASK] = 0
        if np.any(red_annot):
            red_dil = cv2.dilate(red_annot.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
            edges[red_dil] = 0
            strong_edges[red_dil] = 0
        if np.any(pine_green):
            edges[cv2.dilate(pine_green.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0] = 0
        slate_dil = cv2.dilate(slate.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
        edges[~slate_dil] = 0

        lines = cv2.HoughLinesP(edges, 1, math.pi / 180.0, threshold=12, minLineLength=15, maxLineGap=4)
        if lines is None:
            return out

        segs: list[tuple[float, float, int, int, int, int]] = []
        for x1, y1, x2, y2 in lines.reshape(-1, 4):
            ix1, iy1, ix2, iy2 = int(x1), int(y1), int(x2), int(y2)
            length = math.hypot(ix2 - ix1, iy2 - iy1)
            if length < 15.0:
                continue
            ang = math.degrees(math.atan2(iy2 - iy1, ix2 - ix1)) % 180.0
            segs.append((ang, length, ix1, iy1, ix2, iy2))

        if len(segs) < 2:
            return out

        best_cand: tuple[int, float, tuple[int, int, int, int], list[Landmark]] | None = None
        for s in segs:
            ang0 = s[0]
            rad0 = math.radians(ang0)
            nx0, ny0 = -math.sin(rad0), math.cos(rad0)
            tx0, ty0 = math.cos(rad0), math.sin(rad0)
            a_min = min(s[2] * tx0 + s[3] * ty0, s[4] * tx0 + s[5] * ty0)
            a_max = max(s[2] * tx0 + s[3] * ty0, s[4] * tx0 + s[5] * ty0)

            grp: list[tuple[float, tuple[float, float, int, int, int, int]]] = []
            for t in segs:
                da = abs(t[0] - ang0)
                if min(da, 180.0 - da) > 9.0:
                    continue
                b_min = min(t[2] * tx0 + t[3] * ty0, t[4] * tx0 + t[5] * ty0)
                b_max = max(t[2] * tx0 + t[3] * ty0, t[4] * tx0 + t[5] * ty0)
                # Must overlap or sit closely along the shared step direction
                if min(a_max, b_max) - max(a_min, b_min) < 5.0:
                    continue
                p_val = ((t[2] + t[4]) * 0.5) * nx0 + ((t[3] + t[5]) * 0.5) * ny0
                grp.append((p_val, t))

            grp.sort(key=lambda item: item[0])
            distinct: list[tuple[float, tuple[float, float, int, int, int, int]]] = []
            for p_val, t in grp:
                if not distinct or (p_val - distinct[-1][0]) >= 1.2:
                    distinct.append((p_val, t))

            # Split into consecutive clusters with perp spacing <= 13 cells
            clusters: list[list[tuple[float, tuple[float, float, int, int, int, int]]]] = []
            cur: list[tuple[float, tuple[float, float, int, int, int, int]]] = []
            for item in distinct:
                if not cur or (item[0] - cur[-1][0]) <= 13.0:
                    cur.append(item)
                else:
                    clusters.append(cur)
                    cur = [item]
            if cur:
                clusters.append(cur)

            for cl in clusters:
                if len(cl) < 2:
                    continue
                xs = [coord for _, seg in cl for coord in (seg[2], seg[4])]
                ys = [coord for _, seg in cl for coord in (seg[3], seg[5])]
                cl_bb = _clamp_bbox(min(xs), min(ys), max(xs), max(ys))
                max_len = max(seg[1] for _, seg in cl)
                max_gap = max((cl[k + 1][0] - cl[k][0] for k in range(len(cl) - 1)), default=0.0)
                perp_span = cl[-1][0] - cl[0][0]

                # Skip clusters overlapping an already detected portal/exchange
                if any(_bbox_iou(cl_bb, st.keepout) > 0.25 for st in existing_structures):
                    continue

                adj_braziers = [bz for bz in free_braziers if _bbox_gap(cl_bb, bz.bbox) <= 25.0]
                if len(cl) >= 3 and adj_braziers:
                    conf = 0.85
                elif len(cl) >= 2 and max_len >= 22.0 and adj_braziers:
                    conf = 0.80
                elif len(cl) >= 3 and max_len >= 18.0 and max_gap <= 5.5 and perp_span <= 16.0:
                    # Brazier-less fallback: require crisp 3D step risers (reject flat floor tiles & pine snow bands)
                    bx1, by1, bx2, by2 = cl_bb
                    strong_mean = float(strong_edges[by1 : by2 + 1, bx1 : bx2 + 1].mean())
                    lum_std = float(gray[by1 : by2 + 1, bx1 : bx2 + 1].std())
                    gy1_c, gy2_c = max(0, by1 - 10), min(cls.GRID_H, by2 + 11)
                    gx1_c, gx2_c = max(0, bx1 - 6), min(cls.GRID_W, bx2 + 7)
                    green_ctx = float(pine_green[gy1_c:gy2_c, gx1_c:gx2_c].mean())
                    if strong_mean < 28.0 or lum_std < 28.0 or green_ctx >= 0.12:
                        continue
                    conf = 0.55
                else:
                    continue

                score_key = (len(cl), conf)
                if best_cand is None or score_key > (best_cand[0], best_cand[1]):
                    best_cand = (len(cl), conf, cl_bb, adj_braziers)

        if best_cand is not None:
            _nlines, conf, cl_bb, adj_braziers = best_cand
            union_bb = cl_bb
            for bz in adj_braziers:
                union_bb = _bbox_union(union_bb, bz.bbox)
            keep = _clamp_bbox(union_bb[0] - 4, union_bb[1] - 4, union_bb[2] + 4, union_bb[3] + 4)
            out.append(_make_landmark("brazier_stairs", cl_bb, keep, conf))

        return out

    @staticmethod
    def _merge_landmarks(landmarks: list[Landmark]) -> list[Landmark]:
        if len(landmarks) <= 1:
            return sorted(landmarks, key=lambda lm: lm.dist_edge)

        # Prefer composite landmarks over generic single braziers when overlapping
        priority = {"portal_arch": 3, "exchange_station": 3, "brazier_stairs": 2, "brazier": 1}
        ordered = sorted(
            landmarks,
            key=lambda lm: (priority.get(lm.kind, 0), lm.confidence, -lm.dist_edge),
            reverse=True,
        )
        merged: list[Landmark] = []
        for lm in ordered:
            did_merge = False
            for idx, existing in enumerate(merged):
                iou = _bbox_iou(existing.keepout, lm.keepout)
                # Absorb generic braziers that belong to a composite landmark
                brazier_inside = (
                    lm.kind == "brazier"
                    and existing.kind != "brazier"
                    and _bbox_gap(existing.keepout, lm.bbox) <= 4.0
                )
                same_kind_close = (
                    lm.kind == existing.kind and iou > 0.15
                )
                if iou > 0.30 or brazier_inside or same_kind_close:
                    new_keep = _bbox_union(existing.keepout, lm.keepout)
                    new_bbox = _bbox_union(existing.bbox, lm.bbox)
                    new_conf = max(existing.confidence, lm.confidence)
                    merged[idx] = _make_landmark(existing.kind, new_bbox, new_keep, new_conf)
                    did_merge = True
                    break
            if not did_merge:
                merged.append(lm)

        merged.sort(key=lambda lm: lm.dist_edge)
        return merged

    @classmethod
    def detect_from_array(
        cls,
        arr: np.ndarray,
        portals: list[PortalInfo] | None = None,
    ) -> list[Landmark]:
        """Run all landmark sub-detectors on an already downsampled (90, 160, 3) uint8 RGB array."""
        r = arr[:, :, 0].astype(np.int16)
        g = arr[:, :, 1].astype(np.int16)
        b = arr[:, :, 2].astype(np.int16)
        red_annot = (r >= 170) & (g <= 75) & (b <= 75)
        valid = (~_HUD_MASK) & (~red_annot)

        braziers = cls._detect_braziers(r, g, b, valid)
        portal_lms = cls._detect_portal_arches(r, g, b, valid, braziers, portals=portals)
        exchange_lms = cls._detect_exchange_stations(r, g, b, valid, braziers)
        stairs_lms = cls._detect_brazier_stairs(
            arr, r, g, b, valid, braziers, existing_structures=portal_lms + exchange_lms
        )
        return cls._merge_landmarks(portal_lms + exchange_lms + stairs_lms + braziers)

    @classmethod
    def detect(cls, img: Image.Image) -> list[Landmark]:
        rgb = img.convert("RGB") if img.mode != "RGB" else img
        nearest = getattr(Image, "Resampling", Image).NEAREST
        small = rgb.resize((cls.GRID_W, cls.GRID_H), nearest)
        arr = np.asarray(small, dtype=np.uint8)
        portals = ObstacleMap._detect_portals_from_array(arr)
        return cls.detect_from_array(arr, portals=portals)


@dataclass
class _MemoryEntry:
    kind: str
    bearing_rad: float
    dist_edge: float
    seen_at: float


class NoGoMemory:
    """Short-term spatial memory of no-go landmarks across camera rotations and steps."""

    def __init__(self, ttl_sec: float = MEMORY_TTL_SEC) -> None:
        self.ttl_sec = max(0.5, float(ttl_sec))
        self._entries: list[_MemoryEntry] = []

    @staticmethod
    def _wrap_angle(rad: float) -> float:
        return math.atan2(math.sin(rad), math.cos(rad))

    @staticmethod
    def _angle_diff(a: float, b: float) -> float:
        return abs(math.atan2(math.sin(a - b), math.cos(a - b)))

    def clear(self) -> None:
        self._entries.clear()

    def active(self, now: float | None = None) -> list[_MemoryEntry]:
        t = time.monotonic() if now is None else float(now)
        self._entries = [e for e in self._entries if (t - e.seen_at) <= self.ttl_sec]
        return list(self._entries)

    def update(self, landmarks: list[Landmark], now: float | None = None) -> None:
        t = time.monotonic() if now is None else float(now)
        self.active(now=t)

        matched_existing: set[int] = set()
        for lm in landmarks:
            bearing = math.atan2(lm.uy, lm.ux)
            best_idx = -1
            best_da = 0.65  # ~37 degrees
            for idx, entry in enumerate(self._entries):
                da = self._angle_diff(entry.bearing_rad, bearing)
                if entry.kind == lm.kind and da < best_da:
                    best_da = da
                    best_idx = idx
            if best_idx >= 0:
                self._entries[best_idx] = _MemoryEntry(
                    kind=lm.kind,
                    bearing_rad=bearing,
                    dist_edge=lm.dist_edge,
                    seen_at=t,
                )
                matched_existing.add(best_idx)
            else:
                self._entries.append(
                    _MemoryEntry(
                        kind=lm.kind,
                        bearing_rad=bearing,
                        dist_edge=lm.dist_edge,
                        seen_at=t,
                    )
                )
                matched_existing.add(len(self._entries) - 1)

        # Drop entries squarely in the forward center view that were re-observed as absent
        kept: list[_MemoryEntry] = []
        for idx, entry in enumerate(self._entries):
            if idx not in matched_existing:
                forward_da = self._angle_diff(entry.bearing_rad, -math.pi * 0.5)
                if forward_da <= 0.55 and entry.dist_edge <= 24.0 and (t - entry.seen_at) >= 1.2:
                    continue
            kept.append(entry)
        self._entries = kept

    def on_camera_rotate(self, direction: str, duration_ms: int) -> None:
        """Shift stored landmark bearings opposite to camera yaw rotation."""
        if not self._entries or duration_ms <= 0:
            return
        yaw_rad = math.radians(YAW_DEG_PER_MS * float(duration_ms))
        # Rotating camera right shifts world landmarks left (more negative angle from -pi/2 -> -pi)
        delta = -yaw_rad if str(direction).lower() == "right" else yaw_rad
        for entry in self._entries:
            entry.bearing_rad = self._wrap_angle(entry.bearing_rad + delta)

    def on_move(self, ux: float, uy: float, dur_ms: int) -> None:
        """Approximate dead-reckoning update of distance to remembered landmarks."""
        if not self._entries or dur_ms <= 0:
            return
        step_cells = float(dur_ms) * CELLS_PER_MS
        for entry in self._entries:
            ex = math.cos(entry.bearing_rad)
            ey = math.sin(entry.bearing_rad)
            proj = ux * ex + uy * ey
            entry.dist_edge = max(0.0, entry.dist_edge - proj * step_cells)

    def blocked_dirs(
        self,
        now: float | None = None,
        safe_distance: float = LANDMARK_NO_APPROACH_DIST,
    ) -> set[int]:
        entries = self.active(now=now)
        if not entries:
            return set()
        blocked: set[int] = set()
        for entry in entries:
            max_dist = min(safe_distance, 26.0) if entry.kind == "brazier" else safe_distance
            if entry.dist_edge > max_dist:
                continue
            ex = math.cos(entry.bearing_rad)
            ey = math.sin(entry.bearing_rad)
            retreat_d = BRAZIER_MIN_DIST if entry.kind == "brazier" else LANDMARK_RETREAT_DIST
            dot_thr = 0.08 if entry.dist_edge <= retreat_d else 0.22
            for k, (_, ux, uy) in enumerate(DIRECTIONS_8):
                if (ux * ex + uy * ey) > dot_thr:
                    blocked.add(k)
        return blocked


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


class ObstacleMap:
    """8-sector visual obstacle map around the player on a 160x90 grid.

    Detects arena perimeter, stuck hazards, teleport portals, and no-go world
    landmarks (brazier stairs, Snowflake Exchange station, portal arches) so
    Auto Monster and Random Move stay on open walkable floor.
    """

    GRID_W = _GRID_W
    GRID_H = _GRID_H
    X_MIN_RATIO = 0.14
    X_MAX_RATIO = 0.86
    Y_MIN_RATIO = 0.16
    Y_MAX_RATIO = 0.82
    PORTAL_Y_MIN = 4
    PORTAL_Y_MAX = 76
    PORTAL_RETREAT_DIST = 22.0
    PORTAL_NO_APPROACH_DIST = 42.0
    BLOCK_THRESHOLD = 0.32
    TOO_CLOSE_THRESHOLD = 0.55

    TYPE_NAMES = {
        1: "wooden fence",
        2: "pine tree",
        3: "ice crystal/wall",
        4: "brick wall",
        5: "fire brazier",
        6: "portal",
        7: "no-go landmark",
    }

    def __init__(
        self,
        grid: np.ndarray | list[list[int]],
        scores: list[float],
        sector_types: list[set[str]],
        portals: list[PortalInfo] | None = None,
        landmarks: list[Landmark] | None = None,
        landmark_no_approach_dist: float = LANDMARK_NO_APPROACH_DIST,
    ) -> None:
        self.grid = grid
        self.scores = scores
        self.sector_types = sector_types
        self.portals: list[PortalInfo] = list(portals) if portals else []
        self.portal: PortalInfo | None = self.portals[0] if self.portals else None
        self.landmarks: list[Landmark] = list(landmarks) if landmarks else []
        self.landmark: Landmark | None = self.landmarks[0] if self.landmarks else None
        self.landmark_no_approach_dist: float = max(15.0, min(70.0, float(landmark_no_approach_dist)))
        self.portal_too_close: bool = (
            self.portal is not None and self.portal.dist_edge <= self.PORTAL_RETREAT_DIST
        )
        self.landmark_too_close: bool = any(
            lm.dist_edge <= (BRAZIER_MIN_DIST if lm.kind == "brazier" else LANDMARK_RETREAT_DIST)
            for lm in self.landmarks
        )
        self.max_score = max(scores) if scores else 0.0
        self.too_close = (
            self.max_score >= self.TOO_CLOSE_THRESHOLD
            or self.portal_too_close
            or self.landmark_too_close
        )

    @classmethod
    def _detect_portals_from_array(cls, arr: np.ndarray) -> list[PortalInfo]:
        gw, gh = cls.GRID_W, cls.GRID_H
        x_min = int(gw * cls.X_MIN_RATIO)
        x_max = int(gw * cls.X_MAX_RATIO)
        y_min = cls.PORTAL_Y_MIN
        y_max = cls.PORTAL_Y_MAX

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

    @classmethod
    def _detect_portals_from_bytes(cls, data: bytes) -> list[PortalInfo]:
        arr = np.frombuffer(data, dtype=np.uint8).reshape((cls.GRID_H, cls.GRID_W, 3))
        return cls._detect_portals_from_array(arr)

    @classmethod
    def detect_portals(cls, img: Image.Image) -> list[PortalInfo]:
        rgb = img.convert("RGB") if img.mode != "RGB" else img
        nearest = getattr(Image, "Resampling", Image).NEAREST
        arr = np.asarray(rgb.resize((cls.GRID_W, cls.GRID_H), nearest), dtype=np.uint8)
        return cls._detect_portals_from_array(arr)

    @classmethod
    def build(
        cls,
        img: Image.Image,
        *,
        avoid_landmarks: bool = True,
        landmark_safe_distance: float | None = None,
    ) -> ObstacleMap:
        gw, gh = cls.GRID_W, cls.GRID_H
        rgb = img.convert("RGB") if img.mode != "RGB" else img
        nearest = getattr(Image, "Resampling", Image).NEAREST
        arr = np.asarray(rgb.resize((gw, gh), nearest), dtype=np.uint8)

        x_min, x_max = int(gw * cls.X_MIN_RATIO), int(gw * cls.X_MAX_RATIO)
        y_min, y_max = int(gh * cls.Y_MIN_RATIO), int(gh * cls.Y_MAX_RATIO)

        r = arr[:, :, 0].astype(np.int16)
        g = arr[:, :, 1].astype(np.int16)
        b = arr[:, :, 2].astype(np.int16)

        obs = np.zeros((gh, gw), dtype=np.uint8)
        roi = np.zeros((gh, gw), dtype=bool)
        roi[y_min:y_max, x_min:x_max] = True
        red_annot = (r >= 170) & (g <= 75) & (b <= 75)
        valid = roi & (~_HUD_MASK) & (~red_annot)

        m5 = valid & (r >= 195) & (g >= 95) & (b <= 115) & ((r - b) >= 95)
        rem = valid & (~m5)
        m2 = rem & (g >= r + 8) & (g >= b - 4) & (r <= 85) & (g <= 115) & (b <= 95)
        rem = rem & (~m2)
        m1 = rem & (r >= g + 6) & (r >= b + 8) & (r >= 55) & (r <= 175) & (g <= 145) & (b <= 120)
        rem = rem & (~m1)
        m3 = rem & (
            ((b >= 195) & (r <= 128) & ((b - r) >= 110) & (g <= 215))
            | ((b >= 242) & (g >= 232) & ((g - r) >= 34) & ((b - r) >= 40))
        )
        rem = rem & (~m3)
        m4 = rem & (r <= 102) & (g <= 120) & ((r + g + b) <= 395) & (b <= 185)

        obs[m1] = 1
        obs[m2] = 2
        obs[m3] = 3
        obs[m4] = 4
        obs[m5] = 5

        # Filter small type-4 clusters (< 24 cells, 4-connected)
        if np.any(m4):
            n4, lbl4, stats4, _ = cv2.connectedComponentsWithStats(m4.astype(np.uint8), connectivity=4)
            if n4 > 1:
                small_ids = np.where(stats4[1:, cv2.CC_STAT_AREA] < 24)[0] + 1
                if small_ids.size > 0:
                    obs[np.isin(lbl4, small_ids)] = 0

        portals = cls._detect_portals_from_array(arr)
        landmarks: list[Landmark] = []
        if avoid_landmarks:
            landmarks = LandmarkDetector.detect_from_array(arr, portals=portals)
            # Convert glow-less portal arches into PortalInfo too so existing portal helpers work
            for lm in landmarks:
                if lm.kind != "portal_arch":
                    continue
                if any(_bbox_iou(p.arch_bbox, lm.keepout) > 0.20 for p in portals):
                    continue
                bx1, by1, bx2, by2 = lm.bbox
                portals.append(
                    PortalInfo(
                        gx=lm.gx,
                        gy=lm.gy,
                        bbox=lm.bbox,
                        arch_bbox=lm.keepout,
                        dist_edge=lm.dist_edge,
                        ux=lm.ux,
                        uy=lm.uy,
                        cells=max(20, (bx2 - bx1 + 1) * (by2 - by1 + 1)),
                    )
                )
            portals.sort(key=lambda item: item.dist_edge)

        for p in portals:
            ax1, ay1, ax2, ay2 = p.arch_bbox
            obs[max(0, ay1) : min(gh, ay2 + 1), max(0, ax1) : min(gw, ax2 + 1)] = 6

        for lm in landmarks:
            kx1, ky1, kx2, ky2 = lm.keepout
            sub = obs[max(0, ky1) : min(gh, ky2 + 1), max(0, kx1) : min(gw, kx2 + 1)]
            sub[sub != 6] = 7

        # Vectorized 8-sector scoring
        w_table = np.array([0.0, 2.8, 1.0, 1.0, 1.0, 2.8, 3.5, 3.5], dtype=np.float32)
        cell_weights = w_table[obs] * _SECTOR_W_CLOSE
        ring_obs = obs[_SECTOR_RING]
        ring_sec = _SECTOR_IDX[_SECTOR_RING]
        ring_w = cell_weights[_SECTOR_RING]

        sector_val = np.bincount(ring_sec, weights=ring_w, minlength=8)
        scores = [float(sector_val[k] / _SECTOR_TOT[k]) for k in range(8)]
        sector_types: list[set[str]] = [set() for _ in range(8)]
        nz = ring_obs > 0
        if np.any(nz):
            nz_sec = ring_sec[nz]
            nz_t = ring_obs[nz]
            for k in range(8):
                ts = np.unique(nz_t[nz_sec == k])
                if ts.size > 0:
                    sector_types[k].update(cls.TYPE_NAMES[int(t)] for t in ts)

        safe_dist = (
            LANDMARK_NO_APPROACH_DIST
            if landmark_safe_distance is None
            else max(15.0, min(70.0, float(landmark_safe_distance)))
        )

        for p in portals:
            if p.dist_edge > cls.PORTAL_NO_APPROACH_DIST:
                continue
            is_close = p.dist_edge <= cls.PORTAL_RETREAT_DIST
            dot_thr = 0.08 if is_close else 0.22
            min_score = 1.25 if is_close else 0.75
            for k, (_, ux, uy) in enumerate(DIRECTIONS_8):
                if (ux * p.ux + uy * p.uy) > dot_thr:
                    if scores[k] < min_score:
                        scores[k] = min_score
                    sector_types[k].add("portal")

        for lm in landmarks:
            max_dist = min(safe_dist, 26.0) if lm.kind == "brazier" else safe_dist
            if lm.dist_edge > max_dist:
                continue
            retreat_d = BRAZIER_MIN_DIST if lm.kind == "brazier" else LANDMARK_RETREAT_DIST
            is_close = lm.dist_edge <= retreat_d
            dot_thr = 0.08 if is_close else 0.22
            min_score = 1.25 if is_close else 0.75
            lbl = LANDMARK_KIND_LABELS.get(lm.kind, lm.kind)
            for k, (_, ux, uy) in enumerate(DIRECTIONS_8):
                if (ux * lm.ux + uy * lm.uy) > dot_thr:
                    if scores[k] < min_score:
                        scores[k] = min_score
                    sector_types[k].add(lbl)

        return cls(
            obs,
            scores,
            sector_types,
            portals=portals,
            landmarks=landmarks,
            landmark_no_approach_dist=safe_dist,
        )

    @staticmethod
    def direction_index(dx: float, dy: float) -> int:
        ang = math.atan2(dy, dx)
        return int(round((ang + math.pi / 2.0) / (math.pi / 4.0))) % 8

    def moves_toward_nogo(self, dx: float, dy: float) -> bool:
        if not self.portals and not self.landmarks:
            return False
        mag = math.hypot(dx, dy)
        if mag < 1e-6:
            return False
        ux, uy = dx / mag, dy / mag
        for p in self.portals:
            if p.dist_edge > self.PORTAL_NO_APPROACH_DIST:
                continue
            dot = ux * p.ux + uy * p.uy
            thr = 0.08 if p.dist_edge <= self.PORTAL_RETREAT_DIST else 0.22
            if dot > thr:
                return True
        for lm in self.landmarks:
            max_dist = min(self.landmark_no_approach_dist, 26.0) if lm.kind == "brazier" else self.landmark_no_approach_dist
            if lm.dist_edge > max_dist:
                continue
            retreat_d = BRAZIER_MIN_DIST if lm.kind == "brazier" else LANDMARK_RETREAT_DIST
            dot = ux * lm.ux + uy * lm.uy
            thr = 0.08 if lm.dist_edge <= retreat_d else 0.22
            if dot > thr:
                return True
        return False

    def moves_toward_portal(self, dx: float, dy: float) -> bool:
        return self.moves_toward_nogo(dx, dy)

    def nogo_reason_for_dir(self, dx: float, dy: float) -> str | None:
        mag = math.hypot(dx, dy)
        if mag < 1e-6:
            return None
        ux, uy = dx / mag, dy / mag
        best_dist = 1e9
        best_lbl: str | None = None
        for lm in self.landmarks:
            max_dist = min(self.landmark_no_approach_dist, 26.0) if lm.kind == "brazier" else self.landmark_no_approach_dist
            if lm.dist_edge > max_dist:
                continue
            retreat_d = BRAZIER_MIN_DIST if lm.kind == "brazier" else LANDMARK_RETREAT_DIST
            thr = 0.08 if lm.dist_edge <= retreat_d else 0.22
            if (ux * lm.ux + uy * lm.uy) > thr and lm.dist_edge < best_dist:
                best_dist = lm.dist_edge
                best_lbl = LANDMARK_KIND_LABELS.get(lm.kind, lm.kind)
        for p in self.portals:
            if p.dist_edge > self.PORTAL_NO_APPROACH_DIST:
                continue
            thr = 0.08 if p.dist_edge <= self.PORTAL_RETREAT_DIST else 0.22
            if (ux * p.ux + uy * p.uy) > thr and p.dist_edge < best_dist:
                best_dist = p.dist_edge
                best_lbl = "portal"
        return best_lbl

    def has_closer_landmark_on_vector(self, dx: float, dy: float, target_dist_grid: float) -> bool:
        """True if a no-go landmark sits along (dx, dy) closer than target_dist_grid."""
        if not self.landmarks:
            return False
        mag = math.hypot(dx, dy)
        if mag < 1e-6:
            return False
        ux, uy = dx / mag, dy / mag
        for lm in self.landmarks:
            if lm.dist_edge < target_dist_grid and (ux * lm.ux + uy * lm.uy) > 0.25:
                return True
        return False

    def is_near_portal(self, gx: float, gy: float, pad: float = 10.0) -> bool:
        for p in self.portals:
            ax1, ay1, ax2, ay2 = p.arch_bbox
            if (ax1 - pad) <= gx <= (ax2 + pad) and (ay1 - pad) <= gy <= (ay2 + pad):
                return True
        lm_pad = max(8.0, min(pad, 10.0))
        for lm in self.landmarks:
            kx1, ky1, kx2, ky2 = lm.keepout
            if (kx1 - lm_pad) <= gx <= (kx2 + lm_pad) and (ky1 - lm_pad) <= gy <= (ky2 + lm_pad):
                return True
        return False

    def nogo_blocked_indices(self) -> set[int]:
        if not self.portals and not self.landmarks:
            return set()
        return {
            k for k, (_, ux, uy) in enumerate(DIRECTIONS_8) if self.moves_toward_nogo(ux, uy)
        }

    def portal_blocked_indices(self) -> set[int]:
        return self.nogo_blocked_indices()

    def blocked_indices(self, threshold: float | None = None) -> set[int]:
        thr = self.BLOCK_THRESHOLD if threshold is None else threshold
        blocked = {k for k, sc in enumerate(self.scores) if sc >= thr}
        if self.portals or self.landmarks:
            blocked |= self.nogo_blocked_indices()
        return blocked

    def best_safe_direction(self) -> tuple[int, tuple[str, ...], float, float]:
        def _cost(k: int) -> float:
            cost = self.scores[k] + 0.35 * (self.scores[(k - 1) % 8] + self.scores[(k + 1) % 8])
            _, ux, uy = DIRECTIONS_8[k]
            if self.portals:
                for p in self.portals:
                    if p.dist_edge > self.PORTAL_NO_APPROACH_DIST:
                        continue
                    dot = ux * p.ux + uy * p.uy
                    if dot > 0.0:
                        cost += 4.0 + 3.0 * dot
                    else:
                        cost += 0.6 * dot
            if self.landmarks:
                for lm in self.landmarks:
                    max_dist = (
                        min(self.landmark_no_approach_dist, 26.0)
                        if lm.kind == "brazier"
                        else self.landmark_no_approach_dist
                    )
                    if lm.dist_edge > max_dist:
                        continue
                    dot = ux * lm.ux + uy * lm.uy
                    if dot > 0.0:
                        cost += 4.0 + 3.0 * dot
                    else:
                        cost += 0.6 * dot
            return cost

        best_k = min(range(8), key=_cost)
        keys, ux, uy = DIRECTIONS_8[best_k]
        return best_k, keys, ux, uy

    def danger_labels(self) -> str:
        if self.landmark_too_close:
            close_lms = [
                LANDMARK_KIND_LABELS.get(lm.kind, lm.kind)
                for lm in self.landmarks
                if lm.dist_edge <= (BRAZIER_MIN_DIST if lm.kind == "brazier" else LANDMARK_RETREAT_DIST)
            ]
            if close_lms:
                return ", ".join(sorted(set(close_lms)))
        if self.portal_too_close:
            return "portal"
        found: set[str] = set()
        for k, sc in enumerate(self.scores):
            if sc >= self.BLOCK_THRESHOLD:
                found |= self.sector_types[k]
        return ", ".join(sorted(found)) if found else "obstacle"

    def is_path_blocked(self, target_gx: float, target_gy: float) -> bool:
        gw, gh = self.GRID_W, self.GRID_H
        cx, cy = gw * 0.50, gh * 0.50
        dx, dy = target_gx - cx, target_gy - cy
        dist = math.hypot(dx, dy)
        if self.is_near_portal(target_gx, target_gy):
            return True
        if dist < 1.0:
            return False
        if self.moves_toward_nogo(dx, dy):
            return True

        ux, uy = dx / dist, dy / dist
        px, py = -uy, ux
        total_hits = 0
        barrier_hits = 0
        steps = max(8, int(round(dist)))
        for s in range(3, steps):
            t = s / float(steps)
            sx = cx + dx * t
            sy = cy + dy * t
            cell_t = 0
            for off in (0.0, -1.0, 1.0):
                gx = int(round(sx + px * off))
                gy = int(round(sy + py * off))
                if 0 <= gx < gw and 0 <= gy < gh and self.grid[gy][gx] > 0:
                    cell_t = int(self.grid[gy][gx])
                    break
            if cell_t in (6, 7):
                return True
            if cell_t > 0:
                total_hits += 1
                if cell_t in (1, 2, 5):
                    barrier_hits += 1
                if barrier_hits >= 2 or total_hits >= 4:
                    return True

        sec = self.direction_index(dx, dy)
        return self.scores[sec] >= 0.65 and dist > 12.0

    def render_debug(
        self,
        img: Image.Image,
        chosen_dir: tuple[float, float] | None = None,
    ) -> Image.Image:
        """Render keep-out boxes (red=landmark, magenta=portal), sector compass, and direction arrow."""
        out = img.convert("RGB").copy()
        w, h = out.size
        sx = w / float(self.GRID_W)
        sy = h / float(self.GRID_H)
        draw = ImageDraw.Draw(out)

        # Portals in magenta
        for p in self.portals:
            ax1, ay1, ax2, ay2 = p.arch_bbox
            draw.rectangle(
                [ax1 * sx, ay1 * sy, (ax2 + 1) * sx, (ay2 + 1) * sy],
                outline=(255, 0, 255),
                width=2,
            )
            draw.text(
                (ax1 * sx + 3, max(2, ay1 * sy - 12)),
                f"portal d={p.dist_edge:.0f}",
                fill=(255, 100, 255),
            )

        # Landmarks: raw bbox in orange, keep-out in red
        for lm in self.landmarks:
            bx1, by1, bx2, by2 = lm.bbox
            kx1, ky1, kx2, ky2 = lm.keepout
            draw.rectangle(
                [bx1 * sx, by1 * sy, (bx2 + 1) * sx, (by2 + 1) * sy],
                outline=(255, 180, 0),
                width=1,
            )
            draw.rectangle(
                [kx1 * sx, ky1 * sy, (kx2 + 1) * sx, (ky2 + 1) * sy],
                outline=(255, 40, 40),
                width=3,
            )
            lbl = f"{lm.kind} ({lm.confidence:.2f}) d={lm.dist_edge:.0f}"
            tx = max(2, int(kx1 * sx) + 3)
            ty = max(2, int(ky1 * sy) + 3)
            draw.rectangle([tx - 2, ty - 1, tx + len(lbl) * 6 + 4, ty + 12], fill=(20, 20, 20))
            draw.text((tx, ty), lbl, fill=(255, 90, 90))

        # 8-sector compass around player center
        cx, cy = w * 0.5, h * 0.5
        radius = min(w, h) * 0.14
        blocked = self.blocked_indices()
        for k, (keys, ux, uy) in enumerate(DIRECTIONS_8):
            ex, ey = cx + ux * radius, cy + uy * radius
            sc = self.scores[k]
            if k in blocked:
                col = (255, 50, 50)
            elif sc >= 0.18:
                col = (255, 200, 40)
            else:
                col = (60, 230, 90)
            draw.line([(cx, cy), (ex, ey)], fill=col, width=2)
            lx, ly = cx + ux * (radius + 14), cy + uy * (radius + 14)
            draw.text((lx - 14, ly - 6), f"{'+'.join(keys)}:{sc:.2f}", fill=col)

        # Chosen safe direction arrow
        if chosen_dir is None:
            _, _, dux, duy = self.best_safe_direction()
        else:
            dux, duy = chosen_dir
        ax, ay = cx + dux * (radius * 1.45), cy + duy * (radius * 1.45)
        draw.line([(cx, cy), (ax, ay)], fill=(0, 255, 255), width=4)
        draw.ellipse([ax - 5, ay - 5, ax + 5, ay + 5], fill=(0, 255, 255))

        return out


def choose_safe_direction(
    omap: ObstacleMap | None,
    ux: float,
    uy: float,
    extra_blocked: set[int] | frozenset[int] = frozenset(),
) -> tuple[tuple[str, ...], float, float, str | None]:
    """Return a safe 8-way direction that does not approach any active or remembered landmark/portal."""
    mag = math.hypot(ux, uy)
    if mag < 1e-6:
        nux, nuy = 0.0, -1.0
    else:
        nux, nuy = ux / mag, uy / mag

    orig_k = ObstacleMap.direction_index(nux, nuy)
    orig_keys, oux, ouy = DIRECTIONS_8[orig_k]

    mem_blocked = orig_k in extra_blocked
    nogo_hit = omap is not None and (
        omap.moves_toward_nogo(nux, nuy)
        or omap.moves_toward_nogo(oux, ouy)
        or orig_k in omap.nogo_blocked_indices()
    )
    if not mem_blocked and not nogo_hit:
        return orig_keys, oux, ouy, None

    reason: str | None = None
    if omap is not None:
        reason = omap.nogo_reason_for_dir(nux, nuy) or omap.nogo_reason_for_dir(oux, ouy)
    if reason is None:
        reason = "remembered landmark" if mem_blocked else "no-go landmark"

    forbidden = set(extra_blocked)
    if omap is not None:
        forbidden |= omap.nogo_blocked_indices()
        forbidden |= omap.blocked_indices()

    # Pick closest-angle safe direction among non-forbidden ones that does not advance toward (nux, nuy)
    candidates: list[tuple[float, float, int]] = []
    for k, (_keys, cux, cuy) in enumerate(DIRECTIONS_8):
        if k in forbidden:
            continue
        if omap is not None and omap.moves_toward_nogo(cux, cuy):
            continue
        dot_orig = cux * nux + cuy * nuy
        if dot_orig > 0.1 + 1e-6:
            continue
        score = omap.scores[k] if omap is not None else 0.0
        # Prefer closest angle to original (highest dot_orig <= 0.1, e.g. ±90° before 180°), tie-break by score
        candidates.append((-dot_orig, score, k))

    if candidates:
        candidates.sort()
        best_k = candidates[0][2]
        b_keys, bux, buy = DIRECTIONS_8[best_k]
        return b_keys, bux, buy, reason

    # Relax general obstacle blocks if all 8 were blocked, still refusing nogo/memory-blocked dirs
    hard_forbidden = set(extra_blocked)
    if omap is not None:
        hard_forbidden |= omap.nogo_blocked_indices()
    relaxed: list[tuple[float, float, int]] = []
    for k, (_keys, cux, cuy) in enumerate(DIRECTIONS_8):
        if k in hard_forbidden:
            continue
        dot_orig = cux * nux + cuy * nuy
        if dot_orig > 0.1 + 1e-6:
            continue
        score = omap.scores[k] if omap is not None else 0.0
        relaxed.append((score, -dot_orig, k))
    if relaxed:
        relaxed.sort()
        best_k = relaxed[0][2]
        b_keys, bux, buy = DIRECTIONS_8[best_k]
        return b_keys, bux, buy, reason

    if omap is not None:
        _, b_keys, bux, buy = omap.best_safe_direction()
        return b_keys, bux, buy, reason

    opp_k = (orig_k + 4) % 8
    b_keys, bux, buy = DIRECTIONS_8[opp_k]
    return b_keys, bux, buy, reason


class MonsterDetector:
    """World-agnostic monster locator using stationary 2-frame motion differencing."""

    GRID_W = 160
    GRID_H = 90
    X_MIN_RATIO = 0.15
    X_MAX_RATIO = 0.86
    Y_MIN_RATIO = 0.33
    Y_MIN_BIRDSEYE = 0.22
    Y_MAX_RATIO = 0.81
    PLAYER_EXCLUDE_R = 7.8
    AOE_FLASH_R = 20.0
    PIXEL_DIFF_THRESHOLD = 55
    VIEW_DIFF_THRESHOLD = 36
    MAX_GLOBAL_CHANGE = 0.11

    @classmethod
    def _downsample_bytes(cls, img: Image.Image) -> bytes:
        rgb = img.convert("RGB") if img.mode != "RGB" else img
        resample = getattr(Image, "Resampling", Image).BILINEAR
        return rgb.resize((cls.GRID_W, cls.GRID_H), resample).tobytes()

    @classmethod
    def frame_change_ratio(cls, img_a: Image.Image, img_b: Image.Image) -> float:
        gw, gh = cls.GRID_W, cls.GRID_H
        ab = cls._downsample_bytes(img_a)
        bb = cls._downsample_bytes(img_b)
        x_min, x_max = int(gw * cls.X_MIN_RATIO), int(gw * cls.X_MAX_RATIO)
        y_min, y_max = int(gh * cls.Y_MIN_RATIO), int(gh * cls.Y_MAX_RATIO)
        changed = 0
        total = max(1, (x_max - x_min) * (y_max - y_min))
        thr = cls.PIXEL_DIFF_THRESHOLD
        for y in range(y_min, y_max):
            off = y * gw * 3
            for x in range(x_min, x_max):
                i = off + x * 3
                if (
                    abs(ab[i] - bb[i])
                    + abs(ab[i + 1] - bb[i + 1])
                    + abs(ab[i + 2] - bb[i + 2])
                ) >= thr:
                    changed += 1
        return changed / total

    @classmethod
    def view_change_ratio_bytes(
        cls,
        ab: bytes,
        bb: bytes,
        y_min_ratio: float | None = None,
    ) -> float:
        gw, gh = cls.GRID_W, cls.GRID_H
        x_min, x_max = int(gw * cls.X_MIN_RATIO), int(gw * cls.X_MAX_RATIO)
        y_min_r = cls.Y_MIN_BIRDSEYE if y_min_ratio is None else y_min_ratio
        y_min, y_max = int(gh * y_min_r), int(gh * cls.Y_MAX_RATIO)
        cx_g, cy_g = gw * 0.50, gh * 0.50
        excl_r2 = cls.PLAYER_EXCLUDE_R**2
        thr = cls.VIEW_DIFF_THRESHOLD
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

    @classmethod
    def view_change_ratio(
        cls,
        img_a: Image.Image,
        img_b: Image.Image,
        y_min_ratio: float | None = None,
    ) -> float:
        return cls.view_change_ratio_bytes(
            cls._downsample_bytes(img_a),
            cls._downsample_bytes(img_b),
            y_min_ratio=y_min_ratio,
        )

    @classmethod
    def analyze_view_occlusion(cls, img: Image.Image) -> tuple[bool, str]:
        gw, gh = cls.GRID_W, cls.GRID_H
        data = cls._downsample_bytes(img)
        x_min, x_max = int(gw * cls.X_MIN_RATIO), int(gw * cls.X_MAX_RATIO)
        x_mid = gw // 2
        y_min, y_max = int(gh * 0.24), int(gh * 0.80)
        y_fg = int(gh * 0.62)

        left_dark = left_tot = right_dark = right_tot = fg_dark = fg_tot = 0
        for y in range(y_min, y_max):
            off = y * gw * 3
            is_fg = y >= y_fg
            for x in range(x_min, x_max):
                i = off + x * 3
                r, g, b = data[i], data[i + 1], data[i + 2]
                is_wall_dark = (r + g + b) < 285 and (max(r, g, b) - min(r, g, b)) < 45
                if x < x_mid:
                    left_tot += 1
                    if is_wall_dark:
                        left_dark += 1
                else:
                    right_tot += 1
                    if is_wall_dark:
                        right_dark += 1
                if is_fg:
                    fg_tot += 1
                    if is_wall_dark:
                        fg_dark += 1

        left_r = left_dark / max(1, left_tot)
        right_r = right_dark / max(1, right_tot)
        fg_r = fg_dark / max(1, fg_tot)
        open_dir = "left" if right_r >= left_r else "right"
        blocked = (fg_r >= 0.42) or (max(left_r, right_r) >= 0.48) or ((left_r + right_r) * 0.5 >= 0.40)
        return blocked, open_dir

    @staticmethod
    def has_fire_near(img: Image.Image, bx: int, by: int) -> bool:
        rgb = img.convert("RGB") if img.mode != "RGB" else img
        w, h = rgb.size
        r_px = int(h * 0.14)
        x1 = max(int(w * 0.13), bx - r_px)
        x2 = min(int(w * 0.87), bx + r_px)
        y1 = max(int(h * 0.08), by - r_px)
        y2 = min(int(h * 0.85), by + r_px)
        if x2 <= x1 or y2 <= y1:
            return False
        fire_cnt = 0
        step = max(2, h // 180)
        for y in range(y1, y2, step):
            for x in range(x1, x2, step):
                r, g, b = rgb.getpixel((x, y))
                if r >= 200 and g >= 95 and b <= 115 and (r - b) >= 95:
                    fire_cnt += 1
                    if fire_cnt >= 12:
                        return True
        return False

    @staticmethod
    def has_npc_sign_above(img: Image.Image, bx: int, by: int) -> bool:
        rgb = img.convert("RGB") if img.mode != "RGB" else img
        w, h = rgb.size
        x1_base = max(int(w * 0.15), int(bx - 0.11 * w))
        x2 = min(int(w * 0.85), int(bx + 0.11 * w))
        y1 = max(int(h * 0.01), int(by - 0.28 * h))
        y2 = min(int(h * 0.82), int(by + 0.02 * h))
        if x2 <= x1_base or y2 <= y1:
            return False

        top_hud_y = int(h * 0.12)
        top_hud_x = int(w * 0.24)
        step_y = max(1, h // 450)
        step_x = max(1, w // 960)
        max_gap = max(3, int(w * 0.008))
        text_rows = 0

        for y in range(y1, y2, step_y):
            row_x1 = max(x1_base, top_hud_x) if y < top_hud_y else x1_base
            if x2 <= row_x1:
                continue
            edges = 0
            last_kind = 0
            last_x = -999
            first_edge_x: int | None = None
            last_edge_x: int | None = None
            for x in range(row_x1, x2, step_x):
                r, g, b = rgb.getpixel((x, y))
                if r >= 200 and g >= 210 and b >= 220 and (b - r) < 40:
                    kind = 1
                elif r <= 110 and g <= 125 and b <= 145 and (r - b) < 35:
                    kind = -1
                else:
                    kind = 0
                if kind != 0:
                    if last_kind != 0 and kind != last_kind and (x - last_x) <= max_gap:
                        edges += 1
                        if first_edge_x is None:
                            first_edge_x = x
                        last_edge_x = x
                    last_kind = kind
                    last_x = x
            if first_edge_x is not None and last_edge_x is not None:
                span = (last_edge_x - first_edge_x) / w
                if edges >= 12 and span >= 0.06:
                    text_rows += 1
                    if text_rows >= 3:
                        return True
        return False

    @classmethod
    def classify_non_monster(
        cls,
        img_a: Image.Image,
        img_b: Image.Image,
        bx: int,
        by: int,
    ) -> str | None:
        if cls.has_fire_near(img_b, bx, by) or cls.has_fire_near(img_a, bx, by):
            return "fire brazier"
        if cls.has_npc_sign_above(img_b, bx, by):
            return "NPC/station sign"
        return None

    @classmethod
    def scan_frame(
        cls,
        img_a: Image.Image,
        img_b: Image.Image,
        y_min_ratio: float | None = None,
        *,
        avoid_landmarks: bool = True,
        landmark_safe_distance: float | None = None,
    ) -> tuple[
        tuple[float, float, float, int, tuple[int, int]] | None,
        bool,
        float,
        tuple[float, float, str] | None,
        ObstacleMap | None,
    ]:
        w, h = img_b.size
        gw, gh = cls.GRID_W, cls.GRID_H
        ab = cls._downsample_bytes(img_a)
        bb = cls._downsample_bytes(img_b)

        x_min, x_max = int(gw * cls.X_MIN_RATIO), int(gw * cls.X_MAX_RATIO)
        y_min_r = cls.Y_MIN_RATIO if y_min_ratio is None else y_min_ratio
        y_min, y_max = int(gh * y_min_r), int(gh * cls.Y_MAX_RATIO)
        cx_g, cy_g = gw * 0.50, gh * 0.50
        excl_r2 = cls.PLAYER_EXCLUDE_R**2
        aoe_r2 = cls.AOE_FLASH_R**2
        thr = cls.PIXEL_DIFF_THRESHOLD

        mask = [[False] * gw for _ in range(gh)]
        outer_changed = 0
        outer_total = 0

        for y in range(y_min, y_max):
            off = y * gw * 3
            dy_p = y - cy_g
            dy_p2 = dy_p * dy_p
            for x in range(x_min, x_max):
                i = off + x * 3
                ra, ga, ba = ab[i], ab[i + 1], ab[i + 2]
                rb, gb, bb_v = bb[i], bb[i + 1], bb[i + 2]
                dx_p = x - cx_g
                dist2 = dx_p * dx_p + dy_p2
                is_outer = dist2 >= aoe_r2
                if is_outer:
                    outer_total += 1
                if (abs(ra - rb) + abs(ga - gb) + abs(ba - bb_v)) < thr:
                    continue
                if is_outer and (rb + gb + bb_v) <= 585 and (ra + ga + ba) <= 585:
                    outer_changed += 1
                if dist2 < excl_r2:
                    continue
                if (rb + gb + bb_v) > 555:
                    continue
                if (rb > 165 and (rb - bb_v) > 55) or (ra > 165 and (ra - ba) > 55):
                    continue
                mask[y][x] = True

        global_ratio = outer_changed / max(1, outer_total)
        if global_ratio > cls.MAX_GLOBAL_CHANGE:
            return None, True, global_ratio, None, None

        visited = [[False] * gw for _ in range(gh)]
        blobs: list[tuple[float, float, float, int, tuple[int, int], float, float]] = []
        for y in range(y_min, y_max):
            for x in range(x_min, x_max):
                if not mask[y][x] or visited[y][x]:
                    continue
                stack = [(x, y)]
                visited[y][x] = True
                sum_x = sum_y = cnt = 0
                while stack:
                    px, py = stack.pop()
                    sum_x += px
                    sum_y += py
                    cnt += 1
                    ny1 = max(y_min, py - 2)
                    ny2 = min(y_max, py + 3)
                    nx1 = max(x_min, px - 2)
                    nx2 = min(x_max, px + 3)
                    for ny in range(ny1, ny2):
                        row_m = mask[ny]
                        row_v = visited[ny]
                        for nx in range(nx1, nx2):
                            if row_m[nx] and not row_v[nx]:
                                row_v[nx] = True
                                stack.append((nx, ny))
                if 3 <= cnt <= 220:
                    mx = sum_x / cnt
                    my = sum_y / cnt
                    dx_norm = (mx - cx_g) / gh
                    dy_norm = (my - cy_g) / gh
                    dist_norm = math.hypot(dx_norm, dy_norm)
                    sx = int(round(mx * w / gw))
                    sy = int(round(my * h / gh))
                    blobs.append((dist_norm, dx_norm, dy_norm, cnt, (sx, sy), mx, my))

        # Precompute 160x90 arrays and native RGB once if blobs exist for snow/ghost filtering
        if blobs:
            rgb_a = img_a.convert("RGB") if img_a.mode != "RGB" else img_a
            rgb_b = img_b.convert("RGB") if img_b.mode != "RGB" else img_b
            aa_arr = np.frombuffer(ab, dtype=np.uint8).reshape((gh, gw, 3)).astype(np.int16)
            bb_arr = np.frombuffer(bb, dtype=np.uint8).reshape((gh, gw, 3)).astype(np.int16)
        else:
            rgb_a = img_a
            rgb_b = img_b
            aa_arr = None
            bb_arr = None

        omap = ObstacleMap.build(
            img_b,
            avoid_landmarks=avoid_landmarks,
            landmark_safe_distance=landmark_safe_distance,
        )
        close_hazard: tuple[float, float, str] | None = None
        if blobs:
            blobs.sort(key=lambda item: item[0])
            for dist_norm, dx_norm, dy_norm, cnt, (sx, sy), mx, my in blobs:
                if omap.is_near_portal(mx, my) or omap.moves_toward_portal(dx_norm, dy_norm):
                    continue
                target_dist_grid = math.hypot(mx - cx_g, my - cy_g)
                if omap.has_closer_landmark_on_vector(dx_norm, dy_norm, target_dist_grid):
                    continue
                if aa_arr is not None and bb_arr is not None:
                    rad_g = max(2, int(round(math.sqrt(cnt) * 0.65)))
                    bx_g = max(0, int(round(mx)) - rad_g)
                    by_g = max(0, int(round(my)) - rad_g)
                    bw_g = min(gw - bx_g, max(3, rad_g * 2 + 1))
                    bh_g = min(gh - by_g, max(3, rad_g * 2 + 1))
                    if _is_motion_snow_or_ghost(
                        aa_arr, bb_arr, rgb_b, bx_g, by_g, bw_g, bh_g, w, h
                    ):
                        continue
                reason = cls.classify_non_monster(img_a, img_b, sx, sy)
                if reason is not None:
                    if close_hazard is None and dist_norm < 0.32:
                        close_hazard = (dx_norm, dy_norm, reason)
                    continue
                if omap.is_path_blocked(mx, my):
                    continue
                return (
                    (dx_norm, dy_norm, dist_norm, cnt, (sx, sy)),
                    False,
                    global_ratio,
                    close_hazard,
                    omap,
                )

        if close_hazard is None:
            px_c, py_c = w // 2, int(h * 0.42)
            center_reason = cls.classify_non_monster(img_a, img_b, px_c, py_c)
            if center_reason is not None:
                close_hazard = (0.0, -0.15, center_reason)

        return None, False, global_ratio, close_hazard, omap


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


class WallStuckHelper:
    """Auto Monster wall-stuck recovery helper (tests camera move first before S -> S+A -> S+D -> W)."""

    VIEW_MOVED_THRESHOLD = 0.075
    CAMERA_CHECK_MOVED_THRESHOLD = 0.08
    ESCAPE_MOVED_THRESHOLD = 0.085

    def __init__(
        self,
        timeout_sec: float = 5.0,
        hold_ms: int = 1000,
        now: float | None = None,
    ) -> None:
        self.timeout_sec = max(1.0, float(timeout_sec))
        self.hold_ms = max(600, min(5000, int(hold_ms)))
        t = time.monotonic() if now is None else float(now)
        self.view_stuck_since: float = t
        self.walk_stuck_since: float = t
        self.failed_walk_streak: int = 0
        self.occluded_since: float | None = None
        self.cam_unsettled_since: float | None = None
        self._anchor_bytes: bytes | None = None
        self.consecutive_escapes: int = 0
        self._cam_check_toggle: int = 0

    def observe_frame(
        self,
        img: Image.Image,
        now: float | None = None,
        y_min_ratio: float | None = None,
    ) -> float:
        t = time.monotonic() if now is None else float(now)
        cur_bytes = MonsterDetector._downsample_bytes(img)
        if self._anchor_bytes is None:
            self._anchor_bytes = cur_bytes
            self.view_stuck_since = t
            return 0.0
        return MonsterDetector.view_change_ratio_bytes(
            self._anchor_bytes, cur_bytes, y_min_ratio=y_min_ratio
        )

    def observe_pair(
        self,
        img1: Image.Image,
        img2: Image.Image,
        now: float | None = None,
        y_min_ratio: float | None = None,
    ) -> tuple[float, float]:
        t = time.monotonic() if now is None else float(now)
        b1 = MonsterDetector._downsample_bytes(img1)
        b2 = MonsterDetector._downsample_bytes(img2)
        if self._anchor_bytes is None:
            self._anchor_bytes = b2
            self.view_stuck_since = t
            return 0.0, 0.0
        c1 = MonsterDetector.view_change_ratio_bytes(self._anchor_bytes, b1, y_min_ratio=y_min_ratio)
        c2 = MonsterDetector.view_change_ratio_bytes(self._anchor_bytes, b2, y_min_ratio=y_min_ratio)
        if min(c1, c2) >= self.VIEW_MOVED_THRESHOLD:
            self._anchor_bytes = b2
            self.view_stuck_since = t
        return c1, c2

    def observe_occlusion(self, is_occluded: bool, now: float | None = None) -> None:
        t = time.monotonic() if now is None else float(now)
        if is_occluded:
            if self.occluded_since is None:
                self.occluded_since = t
        else:
            self.occluded_since = None

    def observe_camera_settled(self, settled: bool, now: float | None = None) -> None:
        t = time.monotonic() if now is None else float(now)
        if settled:
            self.cam_unsettled_since = None
        elif self.cam_unsettled_since is None:
            self.cam_unsettled_since = t

    def record_walk_result(self, moved: bool, now: float | None = None) -> None:
        t = time.monotonic() if now is None else float(now)
        if moved:
            self.failed_walk_streak = 0
            self.walk_stuck_since = t
        else:
            self.failed_walk_streak += 1

    def mark_chase_succeeded(self, now: float | None = None) -> None:
        t = time.monotonic() if now is None else float(now)
        self.failed_walk_streak = 0
        self.walk_stuck_since = t
        self.occluded_since = None
        self.cam_unsettled_since = None
        self.consecutive_escapes = 0

    def check_trigger(
        self,
        now: float | None = None,
        current_view_change: float | None = None,
    ) -> str | None:
        t = time.monotonic() if now is None else float(now)
        view_stuck_elapsed = max(0.0, t - self.view_stuck_since)
        walk_stuck_elapsed = max(0.0, t - self.walk_stuck_since)
        occ_elapsed = max(0.0, t - self.occluded_since) if self.occluded_since is not None else 0.0
        unsettled_elapsed = max(0.0, t - self.cam_unsettled_since) if self.cam_unsettled_since is not None else 0.0

        camera_stuck_due = (view_stuck_elapsed >= self.timeout_sec) and (
            current_view_change is None or current_view_change < self.VIEW_MOVED_THRESHOLD
        )
        walk_blocked_due = self.failed_walk_streak >= 2 and walk_stuck_elapsed >= self.timeout_sec
        occluded_due = occ_elapsed >= self.timeout_sec
        unsettled_due = unsettled_elapsed >= self.timeout_sec

        reasons: list[str] = []
        if camera_stuck_due:
            reasons.append(f"camera stuck {view_stuck_elapsed:.1f}s")
        if walk_blocked_due:
            reasons.append(f"movement blocked {self.failed_walk_streak}x ({walk_stuck_elapsed:.1f}s)")
        if occluded_due:
            reasons.append(f"view occluded {occ_elapsed:.1f}s")
        if unsettled_due:
            reasons.append(f"camera unsettled {unsettled_elapsed:.1f}s")
        return " & ".join(reasons) if reasons else None

    def next_camera_check_direction(self, preferred: str | None = None) -> str:
        self._cam_check_toggle += 1
        if preferred in ("left", "right"):
            return preferred
        return "left" if (self._cam_check_toggle % 2 == 1) else "right"

    def build_escape_plan(self) -> list[tuple[tuple[str, ...], float, float, int]]:
        """Ordered recovery plan: S -> S+A -> S+D -> W."""
        return [
            (DIRECTIONS_8[4][0], DIRECTIONS_8[4][1], DIRECTIONS_8[4][2], self.hold_ms),
            (DIRECTIONS_8[5][0], DIRECTIONS_8[5][1], DIRECTIONS_8[5][2], self.hold_ms),
            (DIRECTIONS_8[3][0], DIRECTIONS_8[3][1], DIRECTIONS_8[3][2], self.hold_ms),
            (DIRECTIONS_8[0][0], DIRECTIONS_8[0][1], DIRECTIONS_8[0][2], self.hold_ms),
        ]

    def mark_camera_free(self, post_img: Image.Image | None = None, now: float | None = None) -> None:
        t = time.monotonic() if now is None else float(now)
        self.view_stuck_since = t
        self.occluded_since = None
        self.cam_unsettled_since = None
        self._anchor_bytes = MonsterDetector._downsample_bytes(post_img) if post_img is not None else None

    def finish_escape(self, post_img: Image.Image | None = None, now: float | None = None) -> None:
        t = time.monotonic() if now is None else float(now)
        self.view_stuck_since = t
        self.walk_stuck_since = t
        self.failed_walk_streak = 0
        self.occluded_since = None
        self.cam_unsettled_since = None
        self._anchor_bytes = MonsterDetector._downsample_bytes(post_img) if post_img is not None else None
        self.consecutive_escapes += 1


# ==============================================================================
# Auto Monster Smart Hunt: Appearance Detection, Target Tracking, Kill Confirm
# ==============================================================================

_HUNT_W = 320
_HUNT_H = 180
_HUNT_PLAYER_X = 0.50
_HUNT_PLAYER_Y = 0.49
_HUNT_K3 = np.ones((3, 3), np.uint8)
_HUNT_K7 = np.ones((7, 7), np.uint8)


def _build_hunt_masks() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Precompute 320x180 HUD mask (scaled 2x from HUD_MASK_RECTS), player mask, and base valid mask."""
    hud = np.zeros((_HUNT_H, _HUNT_W), dtype=bool)
    for hx1, hy1, hx2, hy2 in HUD_MASK_RECTS:
        # Refine bottom strip so open bottom-right snow beside hotbar remains visible
        if hy1 >= 80:
            continue
        hud[hy1 * 2 : hy2 * 2, hx1 * 2 : hx2 * 2] = True
    # Bottom HUD regions: snowflake counter/speed/money, hotbar, night timer
    hud[136:_HUNT_H, 0:48] = True        # bottom-left snowflake counter + speed + money
    hud[160:_HUNT_H, 84:236] = True      # bottom-center hotbar
    hud[166:_HUNT_H, 268:_HUNT_W] = True # bottom-right night timer
    # Top sky/cliff horizon strip and extreme outer side borders
    hud[0:18, :] = True
    hud[:, 0:8] = True
    hud[:, _HUNT_W - 8 : _HUNT_W] = True

    ys, xs = np.mgrid[0:_HUNT_H, 0:_HUNT_W]
    px = _HUNT_PLAYER_X * _HUNT_W
    py = _HUNT_PLAYER_Y * _HUNT_H
    rx = 0.027 * _HUNT_W  # ~8.6 px (tight to player body; red cape mask covers torso)
    ry = 0.060 * _HUNT_H  # ~10.8 px (covers head + feet shadow without erasing adjacent small golems)
    player = (((xs - px) / rx) ** 2 + ((ys - py) / ry) ** 2) <= 1.0
    base_valid = (~hud) & (~player)
    return hud, player, base_valid


_HUNT_HUD_MASK, _HUNT_PLAYER_MASK, _HUNT_BASE_VALID = _build_hunt_masks()


def border_red_tint_score(arr_rgb: np.ndarray) -> float:
    """Return mean (R - B) along the frame border (positive >= 15..25 during red damage flash)."""
    h, w = arr_rgb.shape[:2]
    bh = max(2, int(h * 0.06))
    bw = max(2, int(w * 0.05))
    top = arr_rgb[:bh, :]
    bot = arr_rgb[h - bh :, :]
    left = arr_rgb[:, :bw]
    right = arr_rgb[:, w - bw :]
    vals = (
        float(top[:, :, 0].mean() - top[:, :, 2].mean()),
        float(bot[:, :, 0].mean() - bot[:, :, 2].mean()),
        float(left[:, :, 0].mean() - left[:, :, 2].mean()),
        float(right[:, :, 0].mean() - right[:, :, 2].mean()),
    )
    return sum(vals) * 0.25


def is_red_damage_tint(img: Image.Image, threshold: float = 25.0) -> bool:
    """True when the frame border shows the red player-taking-damage screen tint."""
    rgb = img.convert("RGB") if img.mode != "RGB" else img
    nearest = getattr(Image, "Resampling", Image).NEAREST
    arr = np.asarray(rgb.resize((160, 90), nearest), dtype=np.uint8)
    return border_red_tint_score(arr) >= threshold


@dataclass(frozen=True)
class MonsterCandidate:
    """Detected monster in normalized screen coordinates."""

    cx: float                              # 0..1 of frame width
    cy: float                              # 0..1 of frame height
    bbox: tuple[float, float, float, float]  # (x1, y1, x2, y2) in 0..1 normalized coords
    area: float                            # normalized area fraction of W*H
    dist_norm: float                       # hypot(dx_norm, dy_norm)
    dx_norm: float                         # (cx_px - player_x) / H
    dy_norm: float                         # (cy_px - player_y) / H
    confidence: float                      # 0..1
    hp_fill: float | None = None           # 0..1 filled HP bar ratio, or None if not found
    source: str = "appearance"             # "appearance" | "motion" | "both"


def is_snowflake_or_bright_particle(
    crop_rgb: np.ndarray,
    *,
    ring_lum: float | None = None,
) -> bool:
    """Return True when a native-res crop looks like a falling snowflake, snow corner, or cyan drop.

    Falling/spinning snowflakes and bright snow-ledge corners have an inverted brightness profile
    compared to real 3D icy-rock golems: their inner core is bright glowing white/ice-white
    (brighter than their outer rim or background) and lacks dark rocky shadow crevices.
    Collectible snowflake drops have vivid turquoise/cyan pixels (high G-R, low B-G).
    """
    if crop_rgb.size == 0 or crop_rgb.ndim != 3:
        return False
    ch, cw = crop_rgb.shape[:2]
    if ch < 3 or cw < 3:
        return False

    nr = crop_rgb[:, :, 0].astype(np.int16)
    ng = crop_rgb[:, :, 1].astype(np.int16)
    nb = crop_rgb[:, :, 2].astype(np.int16)

    # 1. Vivid turquoise / cyan collectible snowflake drop
    turq = (nb >= 175) & (ng >= 165) & ((ng - nr) >= 55) & ((nb - ng) <= 28)
    if float(turq.mean()) >= 0.18:
        return True

    nlum = 0.299 * nr + 0.587 * ng + 0.114 * nb
    dark_frac = float((nlum <= 135.0).mean())

    y1, y2 = ch // 4, max(ch // 4 + 1, (3 * ch) // 4)
    x1, x2 = cw // 4, max(cw // 4 + 1, (3 * cw) // 4)
    core_lum = nlum[y1:y2, x1:x2]
    rim_mask = np.ones((ch, cw), dtype=bool)
    rim_mask[y1:y2, x1:x2] = False
    rim_lum = nlum[rim_mask] if np.any(rim_mask) else nlum

    c_mean = float(core_lum.mean())
    r_mean = float(rim_lum.mean())
    b_mean = float(nlum.mean())
    # Exact threshold equivalents of 95th percentile (>= 5% of core pixels) without np.percentile overhead
    c_has_bright225 = float((core_lum >= 225.0).mean()) >= 0.05
    c_has_bright238 = float((core_lum >= 238.0).mean()) >= 0.05
    c_minrgb = np.minimum(np.minimum(nr[y1:y2, x1:x2], ng[y1:y2, x1:x2]), nb[y1:y2, x1:x2])
    c_has_white205 = float((c_minrgb >= 205).mean()) >= 0.05

    # 2. Glowing white star center brighter than its outer rim (falling/spinning snowflake or bright snow bevel)
    if (c_mean > r_mean + 5.5) and (c_has_bright225 or c_has_white205 or dark_frac < 0.25):
        return True
    if (c_mean > b_mean + 6.0) and dark_frac < 0.25:
        return True

    # 3. Bright white peak hotter than / equal to surrounding background without dark rock shading
    if ring_lum is not None and c_has_bright238 and c_mean >= ring_lum - 10.0 and dark_frac < 0.18:
        return True

    return False


def _is_motion_snow_or_ghost(
    aa_160: np.ndarray,
    bb_160: np.ndarray,
    rgb_b: Image.Image,
    bx: int,
    by: int,
    bw: int,
    bh: int,
    ow: int,
    oh: int,
) -> bool:
    """Reject falling snowflakes, cyan drops, and vacated-trail ghosts in 160x90 motion blobs."""
    gh, gw = bb_160.shape[:2]
    x1, y1 = max(0, bx), max(0, by)
    x2, y2 = min(gw, bx + max(1, bw)), min(gh, by + max(1, bh))
    if x2 <= x1 or y2 <= y1:
        return True

    pad_x = max(2, (x2 - x1) // 2 + 1)
    pad_y = max(2, (y2 - y1) // 2 + 1)
    rx1, ry1 = max(0, x1 - pad_x), max(0, y1 - pad_y)
    rx2, ry2 = min(gw, x2 + pad_x), min(gh, y2 + pad_y)
    rm = np.ones((ry2 - ry1, rx2 - rx1), dtype=bool)
    rm[y1 - ry1 : y2 - ry1, x1 - rx1 : x2 - rx1] = False

    a_sub = aa_160[ry1:ry2, rx1:rx2]
    b_sub = bb_160[ry1:ry2, rx1:rx2]
    a_lum = 0.299 * a_sub[:, :, 0] + 0.587 * a_sub[:, :, 1] + 0.114 * a_sub[:, :, 2]
    b_lum = 0.299 * b_sub[:, :, 0] + 0.587 * b_sub[:, :, 1] + 0.114 * b_sub[:, :, 2]

    a_blob = a_lum[y1 - ry1 : y2 - ry1, x1 - rx1 : x2 - rx1]
    b_blob = b_lum[y1 - ry1 : y2 - ry1, x1 - rx1 : x2 - rx1]
    a_ring = a_lum[rm] if np.any(rm) else a_blob
    b_ring = b_lum[rm] if np.any(rm) else b_blob

    prev_blob_lum = float(a_blob.mean())
    prev_ring_lum = float(a_ring.mean())
    prev_max_lum = float(a_blob.max())
    cur_blob_lum = float(b_blob.mean())
    cur_ring_lum = float(b_ring.mean())
    cur_blob_std = float(b_blob.std())

    # 1. Bright snowflake / sparkle just vacated a darker floor/slate patch in prev frame
    if prev_blob_lum > prev_ring_lum + 14.0 and prev_max_lum >= 210.0:
        return True

    # 2. Nothing distinct remains at this spot in cur frame (vacated particle trail on flat floor)
    if abs(cur_blob_lum - cur_ring_lum) < 9.0 and cur_blob_std < 9.0:
        return True

    # 3. Arriving falling snowflake or turquoise snowflake drop in cur frame (native-res crop)
    nx1 = max(0, int(x1 * ow / gw) - 2)
    ny1 = max(0, int(y1 * oh / gh) - 2)
    nx2 = min(ow, max(nx1 + 4, int(x2 * ow / gw) + 2))
    ny2 = min(oh, max(ny1 + 4, int(y2 * oh / gh) + 2))
    crop = np.asarray(rgb_b.crop((nx1, ny1, nx2, ny2)), dtype=np.uint8)
    if is_snowflake_or_bright_particle(crop, ring_lum=cur_ring_lum):
        return True

    return False


class MonsterAppearanceDetector:
    """Single-frame appearance detector for standing icy-rock golems (320x180 numpy/cv2).

    Optionally merges secondary motion candidates from a previous frame and filters
    through ObstacleMap to avoid portals and no-go landmarks.
    """

    GRID_W = _HUNT_W
    GRID_H = _HUNT_H
    MIN_AREA_RATIO = 6e-5
    MAX_AREA_RATIO = 0.012
    PLAYER_X_RATIO = _HUNT_PLAYER_X
    PLAYER_Y_RATIO = _HUNT_PLAYER_Y

    @classmethod
    def _check_hp_bar_native(
        cls,
        rgb: Image.Image,
        ow: int,
        oh: int,
        x: int,
        y: int,
        bw: int,
        bh: int,
    ) -> float | None:
        """Look in a narrow native-resolution strip above a candidate for a thin HP bar."""
        ox1 = int(x * ow / cls.GRID_W)
        oy1 = int(y * oh / cls.GRID_H)
        ox2 = int((x + bw) * ow / cls.GRID_W)
        oy2 = int((y + bh) * oh / cls.GRID_H)
        obw = max(1, ox2 - ox1)
        obh = max(1, oy2 - oy1)

        hy1 = max(0, oy1 - int(max(12, obh * 0.75)))
        hy2 = max(hy1 + 1, oy1 + int(obh * 0.15))
        hx1 = max(0, ox1 - int(obw * 0.35))
        hx2 = min(ow, ox2 + int(obw * 0.35))
        if hy2 <= hy1 + 1 or hx2 <= hx1 + 4:
            return None

        strip = np.asarray(rgb.crop((hx1, hy1, hx2, hy2)), dtype=np.uint8)
        sr = strip[:, :, 0].astype(np.int16)
        sg = strip[:, :, 1].astype(np.int16)
        sb = strip[:, :, 2].astype(np.int16)
        slum = 0.299 * sr + 0.587 * sg + 0.114 * sb

        # Real Roblox monster HP bars always have a crisp dark horizontal top/background border
        # floating against lighter ground above it, with bright cyan-blue or green fill on/below it.
        dark_bar = (sr + sg + sb) <= 215
        if not np.any(dark_bar):
            return None

        row_runs = dark_bar.sum(axis=1)
        best_row = int(np.argmax(row_runs))
        # Must float inside the strip (not pinned to the top edge of a cliff/tree or bottom touching blob)
        if best_row < 2 or best_row > strip.shape[0] - 2:
            return None

        r_lo = max(0, best_row - 1)
        r_hi = min(strip.shape[0], best_row + 2)
        col_dark = dark_bar[r_lo:r_hi].any(axis=0)
        xs_bar = np.where(col_dark)[0]
        min_span = max(8, int(obw * 0.35))
        if xs_bar.size < min_span:
            return None

        span = int(xs_bar[-1] - xs_bar[0] + 1)
        if not (0.35 * obw <= span <= 2.2 * obw):
            return None
        dens = float(col_dark[xs_bar[0] : xs_bar[-1] + 1].mean())
        if dens < 0.65:
            return None
        band_h = int((dark_bar[:, xs_bar[0] : xs_bar[-1] + 1].mean(axis=1) >= 0.45).sum())
        max_h = max(4, int(round(oh * 0.010)))
        if not (1 <= band_h <= max_h):
            return None

        # Verify lighter background immediately above the dark border (rejects dark trees / cliff walls)
        ab_y1 = max(0, r_lo - 3)
        ab_y2 = r_lo
        if ab_y2 <= ab_y1:
            return None
        above_lum = float(slum[ab_y1:ab_y2, xs_bar[0] : xs_bar[-1] + 1].mean())
        dark_lum = float(slum[best_row, xs_bar[0] : xs_bar[-1] + 1].mean())
        if above_lum < dark_lum + 50.0 or above_lum < 135.0:
            return None

        blue_fill = (sb >= 160) & ((sb - sr) >= 55) & (sr <= 145)
        green_fill = (sg >= 150) & ((sg - sr) >= 45) & (sr <= 130)
        fill_px = blue_fill | green_fill
        f_hi = min(strip.shape[0], best_row + 4)
        fill_cols = fill_px[best_row:f_hi, xs_bar[0] : xs_bar[-1] + 1].any(axis=0)
        return float(fill_cols.mean())

    @classmethod
    def _detect_motion_candidates(
        cls,
        prev_img: Image.Image,
        cur_img: Image.Image,
        y_min_ratio: float | None = None,
    ) -> tuple[list[MonsterCandidate], bool]:
        """Fast vectorized 160x90 motion-diff secondary candidate extractor."""
        gw, gh = MonsterDetector.GRID_W, MonsterDetector.GRID_H
        ow, oh = cur_img.size
        aspect = ow / float(max(1, oh))
        nearest = getattr(Image, "Resampling", Image).NEAREST
        rgb_a = prev_img.convert("RGB") if prev_img.mode != "RGB" else prev_img
        rgb_b = cur_img.convert("RGB") if cur_img.mode != "RGB" else cur_img
        aa = np.asarray(rgb_a.resize((gw, gh), nearest), dtype=np.int16)
        bb = np.asarray(rgb_b.resize((gw, gh), nearest), dtype=np.int16)

        x_min, x_max = int(gw * MonsterDetector.X_MIN_RATIO), int(gw * MonsterDetector.X_MAX_RATIO)
        y_min_r = MonsterDetector.Y_MIN_BIRDSEYE if y_min_ratio is None else y_min_ratio
        y_min, y_max = int(gh * y_min_r), int(gh * MonsterDetector.Y_MAX_RATIO)

        diff = np.abs(aa[:, :, 0] - bb[:, :, 0]) + np.abs(aa[:, :, 1] - bb[:, :, 1]) + np.abs(aa[:, :, 2] - bb[:, :, 2])
        roi = np.zeros((gh, gw), dtype=bool)
        roi[y_min:y_max, x_min:x_max] = True
        roi &= ~_HUD_MASK

        ys, xs = np.mgrid[0:gh, 0:gw]
        cx_g, cy_g = gw * cls.PLAYER_X_RATIO, gh * cls.PLAYER_Y_RATIO
        dist2 = (xs - cx_g) ** 2 + (ys - cy_g) ** 2
        is_outer = roi & (dist2 >= MonsterDetector.AOE_FLASH_R**2)
        sum_a = aa[:, :, 0] + aa[:, :, 1] + aa[:, :, 2]
        sum_b = bb[:, :, 0] + bb[:, :, 1] + bb[:, :, 2]
        outer_total = max(1, int(np.count_nonzero(is_outer)))
        outer_changed = int(
            np.count_nonzero(
                is_outer
                & (diff >= MonsterDetector.PIXEL_DIFF_THRESHOLD)
                & (sum_a <= 585)
                & (sum_b <= 585)
            )
        )
        global_ratio = outer_changed / float(outer_total)
        if global_ratio > MonsterDetector.MAX_GLOBAL_CHANGE:
            return [], True

        # Exclude player, bright flashes, warm fire/cape pixels, and purple kill orbs
        red_warm = ((bb[:, :, 0] > 165) & ((bb[:, :, 0] - bb[:, :, 2]) > 55)) | (
            (aa[:, :, 0] > 165) & ((aa[:, :, 0] - aa[:, :, 2]) > 55)
        )
        purple = (bb[:, :, 0] >= 90) & (bb[:, :, 0] <= 190) & (bb[:, :, 2] >= 170) & (bb[:, :, 1] <= 115) & ((bb[:, :, 2] - bb[:, :, 1]) >= 70)
        mask = (
            roi
            & (dist2 >= MonsterDetector.PLAYER_EXCLUDE_R**2)
            & (diff >= MonsterDetector.PIXEL_DIFF_THRESHOLD)
            & (sum_b <= 555)
            & (~red_warm)
            & (~purple)
        )
        if not np.any(mask):
            return [], False

        closed = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_CLOSE, _HUNT_K3)
        n, _lbl, stats, cents = cv2.connectedComponentsWithStats(closed, connectivity=8)
        out: list[MonsterCandidate] = []
        for i in range(1, n):
            cnt = int(stats[i, cv2.CC_STAT_AREA])
            if not (4 <= cnt <= 200):
                continue
            bx = int(stats[i, cv2.CC_STAT_LEFT])
            by = int(stats[i, cv2.CC_STAT_TOP])
            bw = int(stats[i, cv2.CC_STAT_WIDTH])
            bh = int(stats[i, cv2.CC_STAT_HEIGHT])
            mx, my = float(cents[i][0]), float(cents[i][1])
            sx = int(round(mx * ow / gw))
            sy = int(round(my * oh / gh))
            if _is_motion_snow_or_ghost(aa, bb, rgb_b, bx, by, bw, bh, ow, oh):
                continue
            if MonsterDetector.classify_non_monster(rgb_a, rgb_b, sx, sy) is not None:
                continue
            cx_n = mx / float(gw)
            cy_n = my / float(gh)
            dx_n = (cx_n - cls.PLAYER_X_RATIO) * aspect
            dy_n = cy_n - cls.PLAYER_Y_RATIO
            dist_n = math.hypot(dx_n, dy_n)
            out.append(
                MonsterCandidate(
                    cx=cx_n,
                    cy=cy_n,
                    bbox=(bx / float(gw), by / float(gh), (bx + bw) / float(gw), (by + bh) / float(gh)),
                    area=cnt / float(gw * gh),
                    dist_norm=dist_n,
                    dx_norm=dx_n,
                    dy_norm=dy_n,
                    confidence=0.40,
                    hp_fill=None,
                    source="motion",
                )
            )
        return out, False

    @classmethod
    def detect(
        cls,
        img: Image.Image,
        *,
        prev_img: Image.Image | None = None,
        omap: ObstacleMap | None = None,
        y_min_ratio: float | None = None,
        include_motion: bool = True,
    ) -> list[MonsterCandidate]:
        """Detect standing (and optionally moving) monsters in one frame."""
        ow, oh = img.size
        if ow <= 0 or oh <= 0:
            return []
        aspect = ow / float(oh)
        rgb = img.convert("RGB") if img.mode != "RGB" else img
        nearest = getattr(Image, "Resampling", Image).NEAREST
        arr = np.asarray(rgb.resize((cls.GRID_W, cls.GRID_H), nearest), dtype=np.uint8)

        r = arr[:, :, 0].astype(np.int16)
        g = arr[:, :, 1].astype(np.int16)
        b = arr[:, :, 2].astype(np.int16)

        gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY).astype(np.float32)
        m1 = cv2.blur(gray, (5, 5))
        m2 = cv2.blur(gray * gray, (5, 5))
        lstd_sq = np.maximum(0.0, m2 - m1 * m1)

        valid = _HUNT_BASE_VALID.copy()
        if y_min_ratio is not None:
            y_cut = max(18, int(round(y_min_ratio * cls.GRID_H)))
            valid[:y_cut, :] = False

        # Mask red cape and red annotation circles (+ 3px dilation)
        red_px = (r > 155) & (g < 85) & (b < 85)
        if np.any(red_px):
            valid &= ~(cv2.dilate(red_px.astype(np.uint8), _HUNT_K7) > 0)

        # Reject large bright neon-cyan crystals (> ~0.0005 * area)
        cyan = (b >= 230) & (g >= 205) & ((b - r) >= 55) & ((g - r) >= 35)
        if np.any(cyan):
            nc, lc, sc, _ = cv2.connectedComponentsWithStats(cyan.astype(np.uint8), connectivity=8)
            big_ids = np.where(sc[1:, cv2.CC_STAT_AREA] >= 30)[0] + 1
            if big_ids.size > 0:
                big_lut = np.zeros(nc, dtype=bool)
                big_lut[big_ids] = True
                valid &= ~big_lut[lc]

        br = b - r
        gr = g - r
        bg = b - g
        # Pale icy-rock golem shading:
        # - excludes purplish slate (gr < 21 or gr/br < 0.36)
        # - excludes dark boulders (b < 120 / mean_lum < 132)
        # - excludes bright cyan-ice polygon borders & cliffs (b > 235 or gr > 48 or br > 86)
        # - excludes turquoise snowflake drops (bg < 18)
        # - excludes flat snow / flat ice floor (lstd < 12 -> lstd_sq < 144)
        icy = (
            valid
            & (b >= 120)
            & (b <= 235)
            & (br >= 38)
            & (br <= 86)
            & (gr >= 21)
            & (gr <= 48)
            & (bg >= 18)
            & ((gr * 100) >= (br * 36))
            & (r <= 178)
            & ((r + g + b) <= 605)
            & (lstd_sq >= 144.0)
        )

        # Require >= 3 icy pixels in 3x3 neighborhood so 1-px ice polygon borders don't bridge
        nbrs = cv2.filter2D(icy.astype(np.uint8), -1, _HUNT_K3, borderType=cv2.BORDER_CONSTANT)
        icy_clean = icy & (nbrs >= 3)
        closed = cv2.morphologyEx(icy_clean.astype(np.uint8), cv2.MORPH_CLOSE, _HUNT_K3)
        n, lbl, stats, cents = cv2.connectedComponentsWithStats(closed, connectivity=8)

        tot_area = float(cls.GRID_W * cls.GRID_H)
        min_px = max(5, int(round(cls.MIN_AREA_RATIO * tot_area)))
        max_px = int(round(cls.MAX_AREA_RATIO * tot_area))

        candidates: list[MonsterCandidate] = []
        for i in range(1, n):
            area_px = int(stats[i, cv2.CC_STAT_AREA])
            if area_px < min_px or area_px > max_px:
                continue
            x = int(stats[i, cv2.CC_STAT_LEFT])
            y = int(stats[i, cv2.CC_STAT_TOP])
            bw = int(stats[i, cv2.CC_STAT_WIDTH])
            bh = int(stats[i, cv2.CC_STAT_HEIGHT])
            asp = bw / float(max(1, bh))
            fill = area_px / float(max(1, bw * bh))
            if bh < 3 or not (0.40 <= asp <= 2.15) or fill < 0.28:
                continue

            sub_lbl = lbl[y : y + bh, x : x + bw]
            comp = sub_lbl == i
            sub_r = r[y : y + bh, x : x + bw][comp]
            sub_g = g[y : y + bh, x : x + bw][comp]
            sub_b = b[y : y + bh, x : x + bw][comp]
            sub_gray = gray[y : y + bh, x : x + bw]
            mean_lum = float(sub_gray[comp].mean())
            min_lum = float(sub_gray[comp].min())
            mean_gr = float((sub_g - sub_r).mean())
            mean_br = float((sub_b - sub_r).mean())
            low_lum_frac = float((sub_gray <= 175.0).mean())
            if (
                mean_lum < 132.0
                or min_lum > 160.0
                or mean_gr < 24.0
                or mean_gr > 45.0
                or mean_br > 82.0
                or low_lum_frac < 0.10
            ):
                continue

            # Context ring check (1.5x bbox around blob): golems stand on open snow/ice floor
            pad_x = max(3, int(round(bw * 0.75)))
            pad_y = max(3, int(round(bh * 0.75)))
            rx1 = max(0, x - pad_x)
            ry1 = max(0, y - pad_y)
            rx2 = min(cls.GRID_W, x + bw + pad_x)
            ry2 = min(cls.GRID_H, y + bh + pad_y)
            rm = np.ones((ry2 - ry1, rx2 - rx1), dtype=bool)
            rm[y - ry1 : y + bh - ry1, x - rx1 : x + bw - rx1] = False
            # Exclude player's red cape / red annotation strokes from ring context denominator
            rm &= ~red_px[ry1:ry2, rx1:rx2]
            rm_cnt = max(1, int(np.count_nonzero(rm)))
            rr_s = r[ry1:ry2, rx1:rx2]
            rg_s = g[ry1:ry2, rx1:rx2]
            rb_s = b[ry1:ry2, rx1:rx2]
            walk_s = ((rr_s >= 170) & (rg_s >= 190) & (rb_s >= 210)) | (
                (rb_s >= 190) & (rg_s >= 175) & (rr_s >= 120) & ((rb_s - rr_s) >= 25)
            )
            fence_s = (
                (rr_s >= rg_s + 8)
                & (rr_s >= rb_s + 12)
                & (rr_s >= 55)
                & (rr_s <= 175)
                & (rg_s <= 145)
                & (rb_s <= 120)
            )
            walk_ratio = float(np.count_nonzero(walk_s & rm)) / rm_cnt
            if walk_ratio < 0.22:
                continue
            fence_ratio = float(np.count_nonzero(fence_s & rm)) / rm_cnt
            if fence_ratio >= 0.05:
                continue

            # Dark cliff/wall ratio & opposite-side step-edge asymmetry (rejects snow-ledge corners & rock rims)
            dark_wall_s = (rr_s <= 115) & (rg_s <= 130) & (rb_s <= 185) & ((rr_s + rg_s + rb_s) <= 410)
            dark_wall_r = float(np.count_nonzero(dark_wall_s & rm)) / rm_cnt
            if dark_wall_r >= 0.28:
                continue
            rgray_s = gray[ry1:ry2, rx1:rx2]
            ring_vals = rgray_s[rm]
            ring_lum = float(ring_vals.mean()) if ring_vals.size else 200.0
            top_w = float(walk_s[: max(1, y - ry1), :].mean()) if y > ry1 else 0.0
            bot_w = float(walk_s[y + bh - ry1 :, :].mean()) if (y + bh) < ry2 else 0.0
            lft_w = float(walk_s[:, : max(1, x - rx1)].mean()) if x > rx1 else 0.0
            rgt_w = float(walk_s[:, x + bw - rx1 :].mean()) if (x + bw) < rx2 else 0.0
            min_side_w = min(top_w, bot_w, lft_w, rgt_w)
            top_l = float(rgray_s[: max(1, y - ry1), :].mean()) if y > ry1 else ring_lum
            bot_l = float(rgray_s[y + bh - ry1 :, :].mean()) if (y + bh) < ry2 else ring_lum
            lft_l = float(rgray_s[:, : max(1, x - rx1)].mean()) if x > rx1 else ring_lum
            rgt_l = float(rgray_s[:, x + bw - rx1 :].mean()) if (x + bw) < rx2 else ring_lum
            edge_asym = max(abs(top_l - bot_l), abs(lft_l - rgt_l))

            hp_fill = cls._check_hp_bar_native(rgb, ow, oh, x, y, bw, bh)
            if walk_ratio < 0.45 and hp_fill is None:
                continue
            if dark_wall_r >= 0.22 and hp_fill is None:
                continue
            if hp_fill is None and (
                edge_asym >= 72.0
                or (edge_asym >= 55.0 and dark_wall_r >= 0.12 and min_side_w <= 0.25)
            ):
                continue

            # Native-res snowflake / bright snow-corner rejection (only crops surviving blobs -> fast)
            nx1 = max(0, int(x * ow / cls.GRID_W))
            ny1 = max(0, int(y * oh / cls.GRID_H))
            nx2 = min(ow, max(nx1 + 3, int((x + bw) * ow / cls.GRID_W)))
            ny2 = min(oh, max(ny1 + 3, int((y + bh) * oh / cls.GRID_H)))
            nat_crop = np.asarray(rgb.crop((nx1, ny1, nx2, ny2)), dtype=np.uint8)
            nat_lum = 0.299 * nat_crop[:, :, 0] + 0.587 * nat_crop[:, :, 1] + 0.114 * nat_crop[:, :, 2]
            dark_in = float((nat_lum <= 135.0).mean())
            if hp_fill is None and dark_in < 0.015:
                continue
            if is_snowflake_or_bright_particle(nat_crop, ring_lum=ring_lum):
                if hp_fill is None or dark_in < 0.25:
                    continue

            cx_n = float(cents[i][0]) / float(cls.GRID_W)
            cy_n = float(cents[i][1]) / float(cls.GRID_H)
            dx_n = (cx_n - cls.PLAYER_X_RATIO) * aspect
            dy_n = cy_n - cls.PLAYER_Y_RATIO
            dist_n = math.hypot(dx_n, dy_n)

            # Confidence: base 0.55..0.75 from size + walkable context, +0.30 HP-bar boost
            size_bonus = min(0.15, (area_px / 60.0) * 0.15)
            ctx_bonus = min(0.10, max(0.0, (walk_ratio - 0.35) * 0.20))
            conf = 0.50 + size_bonus + ctx_bonus + (0.30 if hp_fill is not None else 0.0)
            conf = min(1.0, conf)

            candidates.append(
                MonsterCandidate(
                    cx=cx_n,
                    cy=cy_n,
                    bbox=(
                        x / float(cls.GRID_W),
                        y / float(cls.GRID_H),
                        (x + bw) / float(cls.GRID_W),
                        (y + bh) / float(cls.GRID_H),
                    ),
                    area=area_px / tot_area,
                    dist_norm=dist_n,
                    dx_norm=dx_n,
                    dy_norm=dy_n,
                    confidence=conf,
                    hp_fill=hp_fill,
                    source="appearance",
                )
            )

        # Merge secondary motion candidates if prev_img provided
        if include_motion and prev_img is not None:
            motion_cands, cam_moved = cls._detect_motion_candidates(prev_img, rgb, y_min_ratio=y_min_ratio)
            if not cam_moved and motion_cands:
                for mc in motion_cands:
                    dup = False
                    for idx, ac in enumerate(candidates):
                        if math.hypot(mc.dx_norm - ac.dx_norm, mc.dy_norm - ac.dy_norm) <= 0.065:
                            candidates[idx] = MonsterCandidate(
                                cx=ac.cx,
                                cy=ac.cy,
                                bbox=ac.bbox,
                                area=ac.area,
                                dist_norm=ac.dist_norm,
                                dx_norm=ac.dx_norm,
                                dy_norm=ac.dy_norm,
                                confidence=min(1.0, ac.confidence + 0.08),
                                hp_fill=ac.hp_fill,
                                source="both",
                            )
                            dup = True
                            break
                    if not dup:
                        candidates.append(mc)

        # Filter through ObstacleMap (portals, closer landmarks, blocked paths)
        if omap is not None:
            filtered: list[MonsterCandidate] = []
            cx_g = ObstacleMap.GRID_W * 0.50
            cy_g = ObstacleMap.GRID_H * 0.50
            for c in candidates:
                gx = c.cx * ObstacleMap.GRID_W
                gy = c.cy * ObstacleMap.GRID_H
                if omap.is_near_portal(gx, gy):
                    continue
                target_dist_grid = math.hypot(gx - cx_g, gy - cy_g)
                if omap.has_closer_landmark_on_vector(c.dx_norm, c.dy_norm, target_dist_grid):
                    continue
                if omap.is_path_blocked(gx, gy):
                    continue
                filtered.append(c)
            candidates = filtered

        candidates.sort(key=lambda c: c.dist_norm)
        return candidates


class TargetTracker:
    """Single-target lock with association stickiness, camera/move dead-reckoning, and blacklist."""

    def __init__(
        self,
        *,
        lost_grace: int = 3,
        blacklist_sec: float = 20.0,
    ) -> None:
        self.lost_grace: int = max(1, int(lost_grace))
        self.blacklist_sec: float = max(1.0, float(blacklist_sec))
        self.locked: MonsterCandidate | None = None
        self.track_id: int = 0
        self.first_seen: float = 0.0
        self.last_seen: float = 0.0
        self.lost_frames: int = 0
        self.hp_history: deque[tuple[float, float | None]] = deque(maxlen=64)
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
        self.hp_history.clear()
        self.blacklist.clear()
        self._pred_dx = 0.0
        self._pred_dy = 0.0

    def unlock(self) -> None:
        self.locked = None
        self.lost_frames = 0
        self.hp_history.clear()
        self._pred_dx = 0.0
        self._pred_dy = 0.0

    def _purge_blacklist(self, now: float) -> None:
        self.blacklist = [item for item in self.blacklist if item[2] > now]

    def _is_blacklisted(self, cand: MonsterCandidate) -> bool:
        if not self.blacklist:
            return False
        bearing = math.atan2(cand.dy_norm, cand.dx_norm)
        for b_rad, b_dist, _until in self.blacklist:
            if self._angle_diff(bearing, b_rad) <= 0.45 and abs(cand.dist_norm - b_dist) <= max(0.10, 0.45 * b_dist):
                return True
        return False

    def blacklist_locked(self, now: float) -> None:
        if self.locked is not None:
            bearing = math.atan2(self.locked.dy_norm, self.locked.dx_norm)
            self.blacklist.append((bearing, self.locked.dist_norm, now + self.blacklist_sec))
        self.unlock()

    def suppress_spot(self, dx_norm: float, dy_norm: float, now: float, duration_sec: float = 1.5) -> None:
        """Briefly suppress a killed monster's screen position so fading death VFX isn't re-locked."""
        bearing = math.atan2(dy_norm, dx_norm)
        dist = math.hypot(dx_norm, dy_norm)
        self.blacklist.append((bearing, dist, now + max(0.2, float(duration_sec))))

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

    def _acquire(self, cand: MonsterCandidate, now: float) -> MonsterCandidate:
        self.track_id += 1
        self.locked = cand
        self.first_seen = now
        self.last_seen = now
        self.lost_frames = 0
        self.hp_history.clear()
        self.hp_history.append((now, cand.hp_fill))
        self._pred_dx = cand.dx_norm
        self._pred_dy = cand.dy_norm
        return cand

    def select(
        self,
        candidates: list[MonsterCandidate],
        now: float,
        *,
        omap: ObstacleMap | None = None,
        engaged: bool = False,
        freeze_loss: bool = False,
    ) -> MonsterCandidate | None:
        """Associate locked target or pick the best reachable unlocked candidate."""
        self._purge_blacklist(now)

        if self.locked is not None:
            assoc_radius = max(0.06, 0.50 * self.locked.dist_norm) + 0.025 * min(self.lost_frames, 2)
            best: MonsterCandidate | None = None
            best_d = assoc_radius
            for c in candidates:
                d = math.hypot(c.dx_norm - self._pred_dx, c.dy_norm - self._pred_dy)
                if d <= best_d:
                    best_d = d
                    best = c

            if best is not None:
                # Stickiness: only switch away if NOT engaged and another non-blacklisted candidate is >= 40% closer
                if not engaged:
                    valid_others = [
                        c
                        for c in candidates
                        if c is not best
                        and not self._is_blacklisted(c)
                        and c.confidence >= 0.50
                        and c.dist_norm <= best.dist_norm * 0.60
                    ]
                    if valid_others:
                        closer = min(valid_others, key=lambda c: c.dist_norm)
                        return self._acquire(closer, now)

                self.locked = best
                self._pred_dx = best.dx_norm
                self._pred_dy = best.dy_norm
                self.last_seen = now
                self.lost_frames = 0
                self.hp_history.append((now, best.hp_fill))
                return self.locked

            if freeze_loss:
                return self.locked

            # Even if old lock wasn't associated this frame, allow a >=40% closer non-blacklisted target when not engaged
            if not engaged:
                much_closer = [
                    c
                    for c in candidates
                    if not self._is_blacklisted(c)
                    and c.confidence >= 0.50
                    and c.dist_norm <= self.locked.dist_norm * 0.60
                ]
                if much_closer:
                    return self._acquire(min(much_closer, key=lambda c: c.dist_norm), now)

            self.lost_frames += 1
            if self.lost_frames >= self.lost_grace:
                self.unlock()
                return None
            return self.locked

        # Unlocked: score reachable non-blacklisted candidates
        eligible = [c for c in candidates if not self._is_blacklisted(c)]
        if not eligible:
            return None

        def _cost(cand: MonsterCandidate) -> float:
            c = cand.dist_norm * (1.25 if cand.dy_norm < 0 else 1.0)
            c += 0.15 * (1.0 - max(0.0, min(1.0, cand.confidence)))
            if omap is not None:
                sec = ObstacleMap.direction_index(cand.dx_norm, cand.dy_norm)
                if omap.scores[sec] > ObstacleMap.BLOCK_THRESHOLD:
                    c += 0.40
            return c

        chosen = min(eligible, key=_cost)
        return self._acquire(chosen, now)

    def hp_dropped_recently(self, window_sec: float, now: float) -> tuple[bool, bool]:
        """Return (has_hp_bar, dropped) over the last window_sec for the locked target."""
        recent = [(t, hp) for t, hp in self.hp_history if (now - t) <= window_sec and hp is not None]
        if not recent:
            return False, False
        vals = [hp for _, hp in recent if hp is not None]
        if len(vals) < 2:
            return True, True
        return True, (max(vals) - vals[-1]) >= 0.05


@dataclass(frozen=True)
class KillEvent:
    """Emitted when KillConfirmer confirms the locked target died."""

    t: float
    cues: tuple[str, ...]
    track_id: int
    ttk: float


class KillConfirmer:
    """Multi-cue kill confirmation (snowflake counter, radial flash, purple orb, vanish, HP empty)."""

    def __init__(
        self,
        *,
        window_sec: float = 1.2,
        cooldown_sec: float = 0.8,
        flash_orb_link_sec: float = 1.5,
    ) -> None:
        self.window_sec: float = float(window_sec)
        self.cooldown_sec: float = float(cooldown_sec)
        self.flash_orb_link_sec: float = float(flash_orb_link_sec)

        self.kills: int = 0
        self.last_kill_t: float = -1e9
        self.ttk_history: deque[float] = deque(maxlen=50)
        self.ttk_sum_sec: float = 0.0
        self.ttk_count: int = 0
        self.recent_cues: list[tuple[float, str, bool]] = []  # (t, cue_name, is_strong)
        self._last_flash_t: float = -1e9

        # Snowflake counter persistent state (updated every frame)
        self._sf_initialized: bool = False
        self._sf_visible: bool = False
        self._sf_absent_frames: int = 0
        self._sf_digit_mask: np.ndarray | None = None
        self._sf_stable_frames: int = 0
        self._sf_prev_cyan_cnt: int = 0
        self._sf_prev_dig_px: int = 0
        self._sf_pending_change: bool = False
        self._last_red_tint_t: float = -1e9

        # Per-target tracking helpers
        self._active_track_id: int = -1
        self._target_first_engaged_t: float = 0.0
        self._last_hp_seen_t: float = -1e9
        self._hp_seen_frames: int = 0
        self._hp_missing_frames: int = 0
        self._last_hp_val: float = 1.0
        self._prev_white_fracs: deque[float] = deque(maxlen=4)

    @property
    def avg_ttk(self) -> float:
        if self.ttk_count > 0:
            return self.ttk_sum_sec / float(self.ttk_count)
        if not self.ttk_history:
            return 0.0
        return sum(self.ttk_history) / float(len(self.ttk_history))

    def record_ttk(self, ttk: float) -> None:
        val = max(0.0, float(ttk))
        self.ttk_history.append(val)
        self.ttk_sum_sec += val
        self.ttk_count += 1

    def hydrate_stats(self, kills: int, ttk_sum_sec: float = 0.0, ttk_count: int = 0) -> None:
        self.kills = max(0, int(kills))
        self.ttk_sum_sec = max(0.0, float(ttk_sum_sec))
        self.ttk_count = max(0, int(ttk_count))
        self.ttk_history.clear()

    def reset_target(self, track_id: int = -1, now: float = 0.0) -> None:
        self._active_track_id = track_id
        self._target_first_engaged_t = now
        self._last_hp_seen_t = -1e9
        self._hp_seen_frames = 0
        self._hp_missing_frames = 0
        self._last_hp_val = 1.0
        self._prev_white_fracs.clear()
        self.recent_cues.clear()
        self._last_flash_t = -1e9

    def reset_all(self) -> None:
        self.kills = 0
        self.last_kill_t = -1e9
        self.ttk_history.clear()
        self.ttk_sum_sec = 0.0
        self.ttk_count = 0
        self._sf_initialized = False
        self._sf_visible = False
        self._sf_absent_frames = 0
        self._sf_digit_mask = None
        self._sf_stable_frames = 0
        self._sf_prev_cyan_cnt = 0
        self._sf_prev_dig_px = 0
        self._sf_pending_change = False
        self._last_red_tint_t = -1e9
        self.reset_target()

    def _update_snowflake_counter(self, rgb: Image.Image, ow: int, oh: int, now: float, red_tint: bool) -> str | None:
        """Detect bottom-left snowflake counter appearance or digit change without OCR."""
        if red_tint:
            self._last_red_tint_t = now
            return None
        if (now - self._last_red_tint_t) < 0.75:
            return None

        y1 = int(oh * 0.775)
        y2 = int(oh * 0.855)
        x2 = int(ow * 0.13)
        ix = max(4, int(ow * 0.044))
        if y2 <= y1 + 4 or x2 <= ix + 4:
            return None

        roi = np.asarray(rgb.crop((0, y1, x2, y2)), dtype=np.uint8)
        rr = roi[:, :, 0].astype(np.int16)
        gg = roi[:, :, 1].astype(np.int16)
        bb = roi[:, :, 2].astype(np.int16)

        icon_cyan = (
            (bb[:, :ix] >= 180)
            & (gg[:, :ix] >= 165)
            & (rr[:, :ix] <= 145)
            & ((bb[:, :ix] - rr[:, :ix]) >= 55)
        )
        cyan_cnt = int(np.count_nonzero(icon_cyan))
        min_icon_px = max(20, int(round(0.00010 * ow * oh)))
        vis = cyan_cnt >= min_icon_px

        # White-with-dark-outline digits in [ix : x2]
        dr, dg, db = rr[:, ix:], gg[:, ix:], bb[:, ix:]
        dark = ((dr <= 65) & (dg <= 65) & (db <= 65)).astype(np.uint8)
        k_sz = max(3, int(round(oh * 0.007)) | 1)
        dark_dil = cv2.dilate(dark, np.ones((k_sz, k_sz), np.uint8)) > 0
        white_outlined = (dr >= 195) & (dg >= 195) & (db >= 195) & dark_dil
        dig_px = int(np.count_nonzero(white_outlined))
        min_dig_px = max(12, int(round(0.00008 * ow * oh)))
        dmask = cv2.resize(white_outlined.astype(np.uint8), (48, 24), interpolation=cv2.INTER_AREA) > 0

        if not self._sf_initialized:
            self._sf_initialized = True
            self._sf_visible = vis
            self._sf_absent_frames = 0 if vis else 2
            self._sf_digit_mask = dmask if (vis and dig_px >= min_dig_px) else None
            self._sf_stable_frames = 1 if (vis and dig_px >= min_dig_px) else 0
            self._sf_prev_cyan_cnt = cyan_cnt
            self._sf_prev_dig_px = dig_px
            self._sf_pending_change = False
            return None

        cue: str | None = None
        if vis:
            # Confirm a deferred digit change only if the counter stayed visible and did not shrink (auto-hide)
            if self._sf_pending_change:
                self._sf_pending_change = False
                not_shrinking = (
                    cyan_cnt >= int(self._sf_prev_cyan_cnt * 0.88)
                    and dig_px >= int(self._sf_prev_dig_px * 0.85)
                )
                if not_shrinking:
                    cue = "counter_change"
                    self._sf_stable_frames = 0

            if not self._sf_visible and self._sf_absent_frames >= 2:
                cue = "counter_appear"
                self._sf_stable_frames = 0
            elif cue is None and self._sf_visible and self._sf_digit_mask is not None and dig_px >= min_dig_px:
                union = int(np.count_nonzero(dmask | self._sf_digit_mask))
                if union >= 15:
                    xor_ratio = float(np.count_nonzero(dmask ^ self._sf_digit_mask)) / float(union)
                    not_shrinking = (
                        cyan_cnt >= int(self._sf_prev_cyan_cnt * 0.90)
                        and dig_px >= int(self._sf_prev_dig_px * 0.88)
                    )
                    if xor_ratio >= 0.18 and self._sf_stable_frames >= 2 and not_shrinking:
                        self._sf_pending_change = True
                    elif xor_ratio < 0.08:
                        self._sf_stable_frames += 1
            elif dig_px >= min_dig_px:
                self._sf_stable_frames += 1

            self._sf_visible = True
            self._sf_absent_frames = 0
            self._sf_prev_cyan_cnt = cyan_cnt
            self._sf_prev_dig_px = dig_px
            if dig_px >= min_dig_px:
                self._sf_digit_mask = dmask
        else:
            self._sf_pending_change = False
            self._sf_absent_frames += 1
            if self._sf_absent_frames >= 2:
                self._sf_visible = False
                self._sf_digit_mask = None
                self._sf_stable_frames = 0
                self._sf_prev_cyan_cnt = 0
                self._sf_prev_dig_px = 0

        return cue

    def _target_crop_box(
        self,
        target: MonsterCandidate,
        ow: int,
        oh: int,
        scale: float,
        min_half_h_ratio: float,
    ) -> tuple[int, int, int, int]:
        bx1, by1, bx2, by2 = target.bbox
        cx_px = target.cx * ow
        cy_px = target.cy * oh
        half_w = max((bx2 - bx1) * ow * 0.5 * scale, oh * min_half_h_ratio)
        half_h = max((by2 - by1) * oh * 0.5 * scale, oh * min_half_h_ratio)
        x1 = max(0, int(round(cx_px - half_w)))
        y1 = max(0, int(round(cy_px - half_h)))
        x2 = min(ow, int(round(cx_px + half_w)))
        y2 = min(oh, int(round(cy_px + half_h)))
        return x1, y1, max(x1 + 1, x2), max(y1 + 1, y2)

    def active_cues(self, now: float) -> list[tuple[float, str, bool]]:
        self.recent_cues = [item for item in self.recent_cues if (now - item[0]) <= self.window_sec]
        return list(self.recent_cues)

    def has_pending_weak_cue(self, now: float) -> bool:
        return len(self.active_cues(now)) > 0

    def update(
        self,
        frame: Image.Image,
        prev_frame: Image.Image | None,
        target: MonsterCandidate | None,
        *,
        track_id: int = 0,
        lost_frames: int = 0,
        cam_moved: bool = False,
        player_moved: bool = False,
        now: float = 0.0,
        active_combat: bool = True,
    ) -> KillEvent | None:
        """Evaluate kill cues for the current frame; return KillEvent if confirmed."""
        ow, oh = frame.size
        rgb = frame.convert("RGB") if frame.mode != "RGB" else frame
        red_tint = is_red_damage_tint(rgb, threshold=15.0)

        # Always keep snowflake counter state synced even outside combat
        sf_cue = self._update_snowflake_counter(rgb, ow, oh, now, red_tint)

        if not active_combat or target is None:
            self._prev_white_fracs.clear()
            return None

        if track_id != self._active_track_id:
            self.reset_target(track_id=track_id, now=now)

        # Prune old cues outside sliding window
        self.recent_cues = [item for item in self.recent_cues if (now - item[0]) <= self.window_sec]

        def _add_cue(name: str, strong: bool) -> None:
            # Replace older timestamp of same cue name so distinct weak cues are counted cleanly
            self.recent_cues = [c for c in self.recent_cues if c[1] != name]
            self.recent_cues.append((now, name, strong))

        # Cue 1 (strong): Snowflake counter appeared or changed
        if sf_cue is not None:
            _add_cue(sf_cue, True)

        # Cue 2 (weak): White radial flash in 3x target bbox
        fx1, fy1, fx2, fy2 = self._target_crop_box(target, ow, oh, scale=3.0, min_half_h_ratio=0.13)
        cur_f = np.asarray(rgb.crop((fx1, fy1, fx2, fy2)), dtype=np.uint8)
        cur_white = float(np.count_nonzero(np.minimum(np.minimum(cur_f[:, :, 0], cur_f[:, :, 1]), cur_f[:, :, 2]) >= 240)) / float(
            max(1, cur_f.shape[0] * cur_f.shape[1])
        )
        base_white: float | None = None
        if prev_frame is not None:
            prgb = prev_frame.convert("RGB") if prev_frame.mode != "RGB" else prev_frame
            pf = np.asarray(prgb.crop((fx1, fy1, fx2, fy2)), dtype=np.uint8)
            base_white = float(np.count_nonzero(np.minimum(np.minimum(pf[:, :, 0], pf[:, :, 1]), pf[:, :, 2]) >= 240)) / float(
                max(1, pf.shape[0] * pf.shape[1])
            )
        if self._prev_white_fracs:
            hist_min = min(self._prev_white_fracs)
            base_white = hist_min if base_white is None else min(base_white, hist_min)
        if base_white is not None and (cur_white - base_white) >= 0.25 and not cam_moved:
            self._last_flash_t = now
            _add_cue("flash", False)
        self._prev_white_fracs.append(cur_white)

        # Cue 3 (strong-ish: strong if within 1.5s after flash, else weak): Purple orb in 2x target bbox
        ox1, oy1, ox2, oy2 = self._target_crop_box(target, ow, oh, scale=2.0, min_half_h_ratio=0.135)
        orb_crop = np.asarray(rgb.crop((ox1, oy1, ox2, oy2)), dtype=np.uint8)
        or_r = orb_crop[:, :, 0].astype(np.int16)
        or_g = orb_crop[:, :, 1].astype(np.int16)
        or_b = orb_crop[:, :, 2].astype(np.int16)
        purple_mask = (or_r >= 90) & (or_r <= 190) & (or_b >= 170) & (or_g <= 110) & ((or_b - or_g) >= 80)
        # Mask out player's own feet so weapon purple VFX directly on player isn't mistaken for an orb
        pl_x1 = max(0, int(ow * 0.48) - ox1)
        pl_x2 = min(purple_mask.shape[1], int(ow * 0.52) - ox1)
        pl_y1 = max(0, int(oh * 0.46) - oy1)
        pl_y2 = min(purple_mask.shape[0], int(oh * 0.53) - oy1)
        if pl_x2 > pl_x1 and pl_y2 > pl_y1:
            purple_mask[pl_y1:pl_y2, pl_x1:pl_x2] = False
        purple_cnt = int(np.count_nonzero(purple_mask))
        min_orb_px = max(12, int(round(20.0 * (ow * oh) / (1906.0 * 984.0))))
        if purple_cnt >= min_orb_px:
            after_flash = (now - self._last_flash_t) <= self.flash_orb_link_sec
            _add_cue("orb", after_flash)

        # Cue 4 (weak): Target vanished in place while camera & player stationary (and not during/right after red damage tint)
        red_recent = red_tint or (now - self._last_red_tint_t) < 0.75
        if lost_frames >= 3 and not cam_moved and not player_moved and not red_recent:
            _add_cue("vanished", False)

        # Cue 5 (weak): HP bar reached ~0 or cleanly disappeared after being low (independent of occlusion)
        if not red_recent and not cam_moved:
            if lost_frames == 0 and target.hp_fill is not None:
                self._last_hp_seen_t = now
                self._hp_seen_frames += 1
                self._hp_missing_frames = 0
                self._last_hp_val = target.hp_fill
                if target.hp_fill <= 0.08:
                    _add_cue("hp_empty", False)
            elif lost_frames == 0 and self._hp_seen_frames >= 2:
                self._hp_missing_frames += 1
                if self._hp_missing_frames >= 3 and self._last_hp_val <= 0.35 and (now - self._last_hp_seen_t) <= 2.0:
                    _add_cue("hp_gone", False)

        # Confirm kill if cooldown elapsed AND (any strong cue OR >= 2 distinct weak cues)
        if (now - self.last_kill_t) < self.cooldown_sec:
            return None

        strong_cues = [c for c in self.recent_cues if c[2]]
        distinct_cues = [c[1] for c in self.recent_cues]
        if strong_cues or len(distinct_cues) >= 2:
            ttk = max(0.0, now - self._target_first_engaged_t)
            self.kills += 1
            self.last_kill_t = now
            self.record_ttk(ttk)
            ev = KillEvent(
                t=now,
                cues=tuple(distinct_cues),
                track_id=track_id,
                ttk=ttk,
            )
            self.reset_target(track_id=-1, now=now)
            return ev
        return None

