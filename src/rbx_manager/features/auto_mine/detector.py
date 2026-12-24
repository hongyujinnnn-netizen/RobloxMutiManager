"""Pure offline-testable Auto Mine ore detector.

No window, screen capture, or input controller calls belong in this module.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image


@dataclass(frozen=True)
class OreCandidate:
    """Detected highlighted ore mound in normalized frame coordinates."""

    cx: float
    cy: float
    bbox: tuple[float, float, float, float]  # (x1, y1, x2, y2) normalized 0..1
    area: float  # normalized area fraction
    dist_norm: float
    dx_norm: float
    dy_norm: float
    confidence: float


class OreDetector:
    """Single-frame detector for highlighted Roblox ore mounds.

    Exploits the crisp bright Highlight contour enclosing a darker rock dome,
    making it invariant to ore mineral color (stone, silver, gold, emerald,
    etc.) and resolution (800x450 to 4K) while rejecting cave walls, cyan floor
    cracks, warm lanterns, HUD overlays, and snow biomes.
    """

    PLAYER_X_RATIO: float = 0.50
    PLAYER_Y_RATIO: float = 0.50
    WORK_MAX_WIDTH: int = 960

    _K2 = np.ones((2, 2), dtype=np.uint8)
    _K3_RECT = np.ones((3, 3), dtype=np.uint8)
    _K3_ELL = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    _K5_ELL = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    _K11_ELL = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))

    @staticmethod
    def _build_hud_mask(gh: int, gw: int) -> np.ndarray:
        """Mask out Roblox top bar, leaderboard, hotbar, side buttons, and drop popup."""
        hud = np.zeros((gh, gw), dtype=bool)
        hud[: int(gh * 0.13), :] = True  # top Roblox bar + ELEVATOR IN timer
        hud[int(gh * 0.90) :, :] = True  # bottom hotbar + cycle timer
        hud[int(gh * 0.39) : int(gh * 0.62), : int(gw * 0.112)] = True  # Shop / Index / Slow Mode
        hud[int(gh * 0.78) :, : int(gw * 0.165)] = True  # bottom-left currencies
        hud[: int(gh * 0.28), int(gw * 0.82) :] = True  # top-right leaderboard
        hud[int(gh * 0.35) : int(gh * 0.70), int(gw * 0.925) :] = True  # right egg/pet/gift icons
        hud[int(gh * 0.11) : int(gh * 0.20), int(gw * 0.40) : int(gw * 0.60)] = True  # drop banner
        return hud

    @classmethod
    def detect(
        cls,
        img: Image.Image,
        *,
        y_min_ratio: float | None = None,
    ) -> list[OreCandidate]:
        """Return ore candidates sorted nearest-first by `dist_norm`."""
        ow, oh = img.size
        if ow <= 0 or oh <= 0:
            return []

        rgb = img.convert("RGB") if img.mode != "RGB" else img
        raw = np.asarray(rgb, dtype=np.uint8)
        lum_full = cv2.cvtColor(raw, cv2.COLOR_RGB2GRAY)

        if ow > cls.WORK_MAX_WIDTH:
            gw = cls.WORK_MAX_WIDTH
            gh = max(180, int(round(oh * gw / float(ow))))
            lum_max = cv2.resize(
                cv2.dilate(lum_full, cls._K3_RECT),
                (gw, gh),
                interpolation=cv2.INTER_NEAREST,
            ).astype(np.float32)
            arr_small = cv2.resize(raw, (gw, gh), interpolation=cv2.INTER_AREA)
            arr_max = cv2.resize(
                cv2.dilate(raw, cls._K3_RECT),
                (gw, gh),
                interpolation=cv2.INTER_NEAREST,
            )
        else:
            gw, gh = ow, oh
            lum_max = cv2.dilate(lum_full, cls._K2).astype(np.float32)
            arr_small = raw
            arr_max = cv2.dilate(raw, cls._K2)

        lum_mean = cv2.cvtColor(arr_small, cv2.COLOR_RGB2GRAY).astype(np.float32)
        bk = max(11, int(round(gw * 0.016)) | 1)
        local_mean = cv2.blur(lum_mean, (bk, bk))

        r_s = arr_small[:, :, 0].astype(np.int16)
        g_s = arr_small[:, :, 1].astype(np.int16)
        b_s = arr_small[:, :, 2].astype(np.int16)

        rm = arr_max[:, :, 0].astype(np.int16)
        gm = arr_max[:, :, 1].astype(np.int16)
        bm = arr_max[:, :, 2].astype(np.int16)

        # Exclude bright red player cape / annotation strokes
        red_px = (r_s > 135) & ((r_s - g_s) > 45) & ((r_s - b_s) > 45)

        lum_thr = 135.0 if ow < 900 else 145.0
        diff_thr = 18.0 if ow < 900 else 20.0

        # Highlight outline: bright local ridge with white / pale-cyan / pale-yellow tint
        # (rejects warm pinkish snow & orange lantern rims where G lags behind R)
        bright_ridge = (
            (lum_max >= lum_thr)
            & ((lum_max - local_mean) >= diff_thr)
            & (bm >= rm - 55)
            & (gm >= rm - 10)
            & (~red_px)
        )

        hud = cls._build_hud_mask(gh, gw)
        if y_min_ratio is not None:
            y_cut = max(0, min(gh, int(round(y_min_ratio * gh))))
            hud[:y_cut, :] = True

        mask = (bright_ridge & (~hud)).astype(np.uint8) * 255
        mask_closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, cls._K3_ELL)

        contours, hierarchy = cv2.findContours(mask_closed, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
        if hierarchy is None or not contours:
            return []

        img_area = float(gw * gh)
        min_single_hole = max(8.0, img_area * 0.000022)
        min_ore_area = max(30.0, img_area * 0.000075)
        max_ore_area = img_area * 0.025

        # Group child holes by their enclosing parent highlight contour so internal
        # bright ore veins splitting one rock into sub-holes merge into a single ore.
        parent_holes: dict[int, list[np.ndarray]] = {}
        hier = hierarchy[0]
        for idx, cnt in enumerate(contours):
            parent_idx = int(hier[idx][3])
            if parent_idx == -1:
                continue
            area = cv2.contourArea(cnt)
            if area < min_single_hole or area > max_ore_area:
                continue
            parent_holes.setdefault(parent_idx, []).append(cnt)

        aspect = ow / float(max(1, oh))
        raw_cands: list[OreCandidate] = []

        for p_idx, holes in parent_holes.items():
            all_pts = np.vstack(holes)
            x, y, bw, bh = cv2.boundingRect(all_pts)
            if bw < 6 or bh < 4:
                continue

            hull = cv2.convexHull(all_pts)
            hull_area = float(cv2.contourArea(hull))
            holes_area = float(sum(cv2.contourArea(h) for h in holes))
            if hull_area < min_ore_area or hull_area > max_ore_area:
                continue

            p_area = float(cv2.contourArea(contours[p_idx]))
            if p_area > max_ore_area * 2.5:
                continue

            asp = bw / float(max(1, bh))
            if not (0.55 <= asp <= 3.0):
                continue

            fill_hull = holes_area / float(max(1.0, hull_area))
            if fill_hull < 0.42:
                continue

            pad = 12
            x1 = max(0, x - pad)
            y1 = max(0, y - pad)
            x2 = min(gw, x + bw + pad)
            y2 = min(gh, y + bh + pad)
            sh, sw = y2 - y1, x2 - x1

            offset = np.array([[[x1, y1]]], dtype=np.int32)
            hull_m = np.zeros((sh, sw), dtype=np.uint8)
            cv2.drawContours(hull_m, [hull - offset], -1, 255, thickness=-1)
            hole_m = np.zeros((sh, sw), dtype=np.uint8)
            for h_cnt in holes:
                cv2.drawContours(hole_m, [h_cnt - offset], -1, 255, thickness=-1)

            in_bool = hole_m > 0
            body_bool = hull_m > 0
            if int(in_bool.sum()) < 10:
                continue

            # Inner highlight rim vs outer floor band (verifies a thin bright outline ridge)
            dil_rim = cv2.dilate(hull_m, cls._K5_ELL)
            rim_bool = (dil_rim > 0) & (~body_bool)
            dil_gap = cv2.dilate(dil_rim, cls._K5_ELL)
            dil_out = cv2.dilate(dil_gap, cls._K11_ELL)
            out_bool = (dil_out > 0) & (~(dil_gap > 0))

            sub_lmax = lum_max[y1:y2, x1:x2]
            sub_lmean = lum_mean[y1:y2, x1:x2]
            sub_mask = mask_closed[y1:y2, x1:x2] > 0

            rim_cov = float(sub_mask[rim_bool].mean()) if rim_bool.any() else 0.0
            rim_lum = float(np.percentile(sub_lmax[rim_bool], 75)) if rim_bool.any() else 0.0
            in_lum_med = float(np.median(sub_lmean[in_bool]))
            in_lum_p25 = float(np.percentile(sub_lmean[in_bool], 25))
            out_lum_med = float(np.median(sub_lmean[out_bool])) if out_bool.any() else 255.0

            contrast_in = rim_lum - in_lum_med
            contrast_out = rim_lum - out_lum_med
            if rim_cov < 0.50 or contrast_in < 55.0 or contrast_out < 32.0:
                continue
            if in_lum_med > 135.0 or in_lum_p25 > 115.0:
                continue

            sub_rgb = arr_small[y1:y2, x1:x2]
            ir = sub_rgb[:, :, 0][in_bool].astype(np.int16)
            ib = sub_rgb[:, :, 2][in_bool].astype(np.int16)
            # Reject solid red cape / red UI shapes
            if float(((ir > 135) & ((ir - ib) > 45)).mean()) > 0.30:
                continue

            # Reject warm amber/orange hanging lanterns
            box_r = sub_rgb[:, :, 0].astype(np.int16)
            box_g = sub_rgb[:, :, 1].astype(np.int16)
            box_b = sub_rgb[:, :, 2].astype(np.int16)
            warm_bulb = (box_r >= 200) & (box_g >= 145) & ((box_r - box_b) >= 65) & (dil_rim > 0)
            if float(warm_bulb.mean()) > 0.03:
                continue

            moments = cv2.moments(hull)
            if moments["m00"] > 0:
                cx_n = float(moments["m10"] / moments["m00"]) / float(gw)
                cy_n = float(moments["m01"] / moments["m00"]) / float(gh)
            else:
                cx_n = (x + bw * 0.5) / float(gw)
                cy_n = (y + bh * 0.5) / float(gh)

            dx_n = (cx_n - cls.PLAYER_X_RATIO) * aspect
            dy_n = cy_n - cls.PLAYER_Y_RATIO
            dist_n = math.hypot(dx_n, dy_n)

            conf = min(
                1.0,
                0.50
                + min(0.25, (contrast_in - 55.0) / 140.0 * 0.25)
                + min(0.25, (rim_cov - 0.50) / 0.50 * 0.25),
            )

            raw_cands.append(
                OreCandidate(
                    cx=cx_n,
                    cy=cy_n,
                    bbox=(
                        x / float(gw),
                        y / float(gh),
                        (x + bw) / float(gw),
                        (y + bh) / float(gh),
                    ),
                    area=hull_area / img_area,
                    dist_norm=dist_n,
                    dx_norm=dx_n,
                    dy_norm=dy_n,
                    confidence=conf,
                )
            )

        # NMS merge very close sub-detections keeping the larger silhouette
        raw_cands.sort(key=lambda c: -c.area)
        merged: list[OreCandidate] = []
        for cand in raw_cands:
            if any(math.hypot(cand.cx - prev.cx, cand.cy - prev.cy) < 0.032 for prev in merged):
                continue
            merged.append(cand)

        merged.sort(key=lambda c: c.dist_norm)
        return merged
