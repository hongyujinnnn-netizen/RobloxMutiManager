"""8-sector visual obstacle map, safe-direction redirection, and wall-stuck recovery."""

from __future__ import annotations

import math
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw

from ._common import (
    BRAZIER_MIN_DIST,
    DIRECTIONS_8,
    LANDMARK_KIND_LABELS,
    LANDMARK_NO_APPROACH_DIST,
    LANDMARK_RETREAT_DIST,
    PortalInfo,
    _GRID_H,
    _GRID_W,
    _HUD_MASK,
    _bbox_iou,
    detect_portals_from_array,
    downsample_grid_bytes,
    view_change_ratio_bytes,
)
from .landmarks import Landmark, LandmarkDetector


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
        return detect_portals_from_array(arr)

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
        cur_bytes = downsample_grid_bytes(img)
        if self._anchor_bytes is None:
            self._anchor_bytes = cur_bytes
            self.view_stuck_since = t
            return 0.0
        return view_change_ratio_bytes(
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
        b1 = downsample_grid_bytes(img1)
        b2 = downsample_grid_bytes(img2)
        if self._anchor_bytes is None:
            self._anchor_bytes = b2
            self.view_stuck_since = t
            return 0.0, 0.0
        c1 = view_change_ratio_bytes(self._anchor_bytes, b1, y_min_ratio=y_min_ratio)
        c2 = view_change_ratio_bytes(self._anchor_bytes, b2, y_min_ratio=y_min_ratio)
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
        self._anchor_bytes = downsample_grid_bytes(post_img) if post_img is not None else None

    def finish_escape(self, post_img: Image.Image | None = None, now: float | None = None) -> None:
        t = time.monotonic() if now is None else float(now)
        self.view_stuck_since = t
        self.walk_stuck_since = t
        self.failed_walk_streak = 0
        self.occluded_since = None
        self.cam_unsettled_since = None
        self._anchor_bytes = downsample_grid_bytes(post_img) if post_img is not None else None
        self.consecutive_escapes += 1
