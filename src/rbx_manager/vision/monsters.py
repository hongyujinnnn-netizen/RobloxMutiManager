"""Monster motion/appearance detection, tracking, and kill confirmation."""

from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image

from ._common import (
    CELLS_PER_MS,
    HUD_MASK_RECTS,
    YAW_DEG_PER_MS,
    _HUD_MASK,
    downsample_grid_bytes,
    view_change_ratio_bytes,
)
from .obstacles import ObstacleMap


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
        return downsample_grid_bytes(img, grid_w=cls.GRID_W, grid_h=cls.GRID_H)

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
        return view_change_ratio_bytes(
            ab,
            bb,
            y_min_ratio=y_min_ratio,
            grid_w=cls.GRID_W,
            grid_h=cls.GRID_H,
            x_min_ratio=cls.X_MIN_RATIO,
            x_max_ratio=cls.X_MAX_RATIO,
            y_max_ratio=cls.Y_MAX_RATIO,
            player_exclude_r=cls.PLAYER_EXCLUDE_R,
            threshold=cls.VIEW_DIFF_THRESHOLD,
        )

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
