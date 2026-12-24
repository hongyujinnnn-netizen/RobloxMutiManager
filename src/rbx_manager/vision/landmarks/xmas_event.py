"""Seasonal Christmas-event landmark detectors (braziers, stairs, exchange station, portal arches)."""

from __future__ import annotations

import math

import cv2
import numpy as np

from .._common import (
    LANDMARK_NO_APPROACH_DIST,
    PortalInfo,
    _GRID_H,
    _GRID_W,
    _HUD_MASK,
    _bbox_gap,
    _bbox_iou,
    _bbox_union,
    _clamp_bbox,
)
from .base import Landmark, LandmarkDetector, _make_landmark

XMAS_KIND_LABELS: dict[str, str] = {
    "brazier_stairs": "brazier stairs",
    "exchange_station": "exchange station",
    "portal_arch": "portal arch",
    "brazier": "fire brazier",
}

XMAS_KIND_PRIORITIES: dict[str, int] = {
    "portal_arch": 3,
    "exchange_station": 3,
    "brazier_stairs": 2,
    "brazier": 1,
}


def detect_braziers(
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
        py1 = min(_GRID_H - 1, y2 + 1)
        py2 = min(_GRID_H, y2 + 1 + max(4, min(8, bh + 2)))
        px1 = max(0, x - 2)
        px2 = min(_GRID_W, x2 + 3)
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


def detect_portal_arches(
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
        px2 = min(_GRID_W, x2 + 5)
        py1 = max(0, y2 - 2)
        py2 = min(_GRID_H, y2 + max(8, bh // 2))
        if py2 <= py1 or px2 <= px1:
            continue
        sv = valid[py1:py2, px1:px2]
        v_cnt = int(np.count_nonzero(sv))
        if v_cnt < 10:
            continue
        st_ratio = np.count_nonzero(stone_mask[py1:py2, px1:px2]) / float(v_cnt)
        if st_ratio < 0.35:
            continue
        pillar_bbox = _clamp_bbox(x - 3, y, x2 + 3, min(_GRID_H - 1, y2 + max(8, int(round(bh * 0.65)))))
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
        cy2_s = min(_GRID_H, keep[3] + 13)
        cx1_s = max(0, keep[0] - 12)
        cx2_s = min(_GRID_W, keep[2] + 13)
        has_cyan = int(np.count_nonzero(cyan_glow_mask[cy1_s:cy2_s, cx1_s:cx2_s])) >= 6
        conf = 0.90 if (has_brazier or has_cyan) else 0.72
        out.append(_make_landmark("portal_arch", raw_bb, keep, conf))

    # Include detected glowing cyan portals as portal_arch landmarks too
    if portals:
        for p in portals:
            if p.dist_edge <= LANDMARK_NO_APPROACH_DIST or p.cells >= 48:
                out.append(_make_landmark("portal_arch", p.bbox, p.arch_bbox, 0.85))
    return out


def detect_exchange_stations(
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
        if x <= 2 or x2 >= _GRID_W - 3 or y2 >= 78:
            continue

        # Fill interior so bright white-cyan center of hexagon counts toward area/solidity
        filled = np.zeros((_GRID_H, _GRID_W), dtype=np.uint8)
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

        by1_s, by2_s = min(_GRID_H - 1, y2 + 3), min(_GRID_H, y2 + 16)
        bx1_s, bx2_s = max(0, x - 6), min(_GRID_W, x2 + 7)
        bot_outer = outer_mask[by1_s:by2_s, bx1_s:bx2_s]
        bot_slate = np.count_nonzero(bot_outer & slate_all[by1_s:by2_s, bx1_s:bx2_s]) / float(
            max(1, np.count_nonzero(bot_outer))
        )
        if rim_ratio < 0.20 or outer_slate < 0.16 or bot_slate < 0.18:
            continue

        cues = 1  # Cue 1: bright cyan-ice hexagon on slate base

        # Cue 2: floating dark-blue billboard above OR >= 3 light-grey heart sockets around border
        bb_y1, bb_y2 = max(0, y - 13), min(_GRID_H, y + 2)
        bb_x1, bb_x2 = max(0, x - 4), min(_GRID_W, x2 + 5)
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


def detect_brazier_stairs(
    arr: np.ndarray,
    r: np.ndarray,
    g: np.ndarray,
    b: np.ndarray,
    valid: np.ndarray,
    braziers: list[Landmark],
    existing_structures: list[Landmark] | None = None,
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
                gy1_c, gy2_c = max(0, by1 - 10), min(_GRID_H, by2 + 11)
                gx1_c, gx2_c = max(0, bx1 - 6), min(_GRID_W, bx2 + 7)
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


def detect_xmas_landmarks(
    arr: np.ndarray,
    r: np.ndarray,
    g: np.ndarray,
    b: np.ndarray,
    valid: np.ndarray,
    portals: list[PortalInfo] | None = None,
) -> list[Landmark]:
    """Run all Christmas-event landmark sub-detectors on the 160x90 grid."""
    braziers = detect_braziers(r, g, b, valid)
    portal_lms = detect_portal_arches(r, g, b, valid, braziers, portals=portals)
    exchange_lms = detect_exchange_stations(r, g, b, valid, braziers)
    stairs_lms = detect_brazier_stairs(
        arr, r, g, b, valid, braziers, existing_structures=portal_lms + exchange_lms
    )
    return portal_lms + exchange_lms + stairs_lms + braziers


def register(detector_cls: type[LandmarkDetector] = LandmarkDetector) -> None:
    """Register the Christmas-event landmark pack into LandmarkDetector."""
    detector_cls.register_pack(
        "xmas_event",
        detect_xmas_landmarks,
        labels=XMAS_KIND_LABELS,
        priorities=XMAS_KIND_PRIORITIES,
    )
