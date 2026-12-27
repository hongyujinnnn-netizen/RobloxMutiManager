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
    ore_color: str = "unknown"


class OreDetector:
    """Single-frame detector for highlighted Roblox ore mounds.

    Combines pixel-true highlight outline detection (white, pale-cyan, and
    pale-cream/yellow highlight rims) with full-resolution rock-body and
    glowing mineral-vein color analysis (gold, red, green, cyan, purple,
    silver/stone). Resolution-independent (800x450 to 4K) while rejecting
    cave walls, cyan floor cracks, warm lanterns, [E] interact prompts,
    hidden ladder light beams, HUD overlays, and snow biomes.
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
        hud[int(gh * 0.12) : int(gh * 0.185), int(gw * 0.41) : int(gw * 0.59)] = True  # drop banner
        return hud

    @classmethod
    def _classify_ore_interior(
        cls,
        raw: np.ndarray,
        lum_full: np.ndarray,
        hull: np.ndarray,
        x: int,
        y: int,
        bw: int,
        bh: int,
        sx: float,
        sy: float,
        ow: int,
        oh: int,
        in_lum_med: float,
    ) -> tuple[bool, str, float]:
        """Inspect full-res interior rock body and glowing mineral vein colors.

        Returns `(accepted, ore_color, vein_strength)`.
        """
        fx1 = max(0, int(math.floor(x * sx)))
        fy1 = max(0, int(math.floor(y * sy)))
        fx2 = min(ow, int(math.ceil((x + bw) * sx)))
        fy2 = min(oh, int(math.ceil((y + bh) * sy)))
        fw = max(1, fx2 - fx1)
        fh = max(1, fy2 - fy1)

        hull_full = np.round(
            hull.astype(np.float32) * np.array([[[sx, sy]]], dtype=np.float32)
        ).astype(np.int32)
        hull_full -= np.array([[[fx1, fy1]]], dtype=np.int32)

        inner_full = np.zeros((fh, fw), dtype=np.uint8)
        cv2.drawContours(inner_full, [hull_full], -1, 255, thickness=-1)
        # Slightly erode larger contours so outer cream highlight pixels do not leak into veins
        if min(fw, fh) >= 14:
            inner_mask = cv2.erode(inner_full, cls._K3_ELL) > 0
            if int(inner_mask.sum()) < 8:
                inner_mask = inner_full > 0
        else:
            inner_mask = inner_full > 0
        if not inner_mask.any():
            return False, "unknown", 0.0

        fsub = raw[fy1:fy2, fx1:fx2]
        fr = fsub[:, :, 0][inner_mask].astype(np.int16)
        fg = fsub[:, :, 1][inner_mask].astype(np.int16)
        fb = fsub[:, :, 2][inner_mask].astype(np.int16)
        fl = lum_full[fy1:fy2, fx1:fx2][inner_mask]

        # 1. Dark cool blue-slate rock body (shared by all cave/depths ore mounds)
        blue_rock_frac = float((((fb - fr) >= 12) & (fb >= fg - 8) & (fl < 145)).mean())
        if blue_rock_frac < 0.35:
            return False, "unknown", 0.0

        # Reject solid red cape / red UI while allowing red-veined magma/ruby ores
        red_body_frac = float(((fr > 135) & ((fr - fg) > 45) & ((fr - fb) > 45)).mean())
        if red_body_frac > 0.38 or (red_body_frac > 0.28 and blue_rock_frac < 0.45):
            return False, "unknown", 0.0

        # Reject solid warm amber lantern bulbs while allowing gold-veined ores
        warm_solid_frac = float(((fr >= 200) & (fg >= 145) & ((fr - fb) >= 65)).mean())
        if warm_solid_frac > 0.38 and blue_rock_frac < 0.50:
            return False, "unknown", 0.0

        # 2. Glowing mineral vein fractions calibrated from in-game ores:
        #    - Gold/Yellow: R=235..255, G=151..235, B=66..113
        #    - Red/Crimson: R=197..255, G=56..112, B=59..120
        #    - Green/Mint:  R=78..193,  G=209..255, B=140..198
        #    - Cyan/Ice:    R=35..230,  G=155..255, B=213..255
        #    - Purple/Opal: bright magenta/violet veins
        gold_frac = float(
            ((fr >= 185) & (fg >= 120) & (fb <= 145) & ((fr - fb) >= 65) & ((fg - fb) >= 28)).mean()
        )
        red_frac = float(
            ((fr >= 180) & (fg <= 125) & (fb <= 130) & ((fr - fg) >= 65) & ((fr - fb) >= 60)).mean()
        )
        green_frac = float(((fg >= 175) & ((fg - fr) >= 28) & ((fg - fb) >= 15)).mean())
        cyan_frac = float(
            ((fb >= 200) & (fg >= 185) & ((fb - fr) >= 45) & ((fg - fr) >= 32)).mean()
        )
        purple_frac = float(
            ((fr >= 145) & (fb >= 175) & ((fr - fg) >= 35) & ((fb - fg) >= 35)).mean()
        )
        silver_frac = float(
            ((fl >= max(160.0, in_lum_med + 60.0)) & (np.abs(fr - fb) <= 40)).mean()
        )

        color_scores = {
            "gold": gold_frac,
            "red": red_frac,
            "green": green_frac,
            "cyan": cyan_frac,
            "purple": purple_frac,
        }
        best_color, best_vfrac = max(color_scores.items(), key=lambda kv: kv[1])
        total_colored_vein = gold_frac + red_frac + green_frac + cyan_frac + purple_frac

        if best_vfrac >= 0.012:
            ore_color = best_color
        elif silver_frac >= 0.015:
            ore_color = "silver"
        else:
            ore_color = "stone"

        # Reject [E] interact prompt squares and veinless boxy pet/avatar outlines
        neut_dark_frac = float(
            ((np.abs(fb - fr) <= 14) & (np.abs(fg - fr) <= 14) & (fl < 145)).mean()
        )
        hull_area = float(cv2.contourArea(hull))
        extent = hull_area / float(max(1, bw * bh))
        if total_colored_vein < 0.008:
            if neut_dark_frac >= 0.12 or (bw <= 20 and bh <= 20 and extent >= 0.72):
                return False, "unknown", 0.0
            if hull_area >= 180.0 and silver_frac < 0.012:
                return False, "unknown", 0.0

        return True, ore_color, max(best_vfrac, silver_frac)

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
            arr_small = cv2.resize(raw, (gw, gh), interpolation=cv2.INTER_AREA)
            lum_mean_u8 = cv2.cvtColor(arr_small, cv2.COLOR_RGB2GRAY)
            bk = max(11, int(round(gw * 0.016)) | 1)
            local_mean_u8 = cv2.blur(lum_mean_u8, (bk, bk))
            local_mean_full_u8 = cv2.resize(
                local_mean_u8, (ow, oh), interpolation=cv2.INTER_LINEAR
            )
            lum_max = cv2.resize(
                cv2.dilate(lum_full, cls._K3_RECT),
                (gw, gh),
                interpolation=cv2.INTER_NEAREST,
            ).astype(np.float32)
        else:
            gw, gh = ow, oh
            lum_mean_u8 = lum_full
            bk = max(11, int(round(gw * 0.016)) | 1)
            local_mean_u8 = cv2.blur(lum_mean_u8, (bk, bk))
            local_mean_full_u8 = local_mean_u8
            lum_max = cv2.dilate(lum_full, cls._K2).astype(np.float32)

        lum_mean = lum_mean_u8.astype(np.float32)

        # Evaluate highlight outline directly on true full-res RGB (pure uint8 SIMD)
        # so neighboring red/gold/green/cyan ore veins never bleed across channels.
        r_u8 = raw[:, :, 0]
        g_u8 = raw[:, :, 1]
        b_u8 = raw[:, :, 2]

        lum_thr = 132 if ow < 900 else 138
        diff_thr = 18 if ow < 900 else 20

        # Highlight outline: bright local ridge with white / pale-cyan / pale-cream tint.
        # Allows warm pale-cream ore outlines (R≈235, G≈227, B≈182) while rejecting
        # red/pink rims, saturated orange lantern bulbs/gold veins, and vivid green veins.
        outline_bool = (
            (lum_full >= lum_thr)
            & (cv2.subtract(lum_full, local_mean_full_u8) >= diff_thr)
            & (cv2.subtract(r_u8, g_u8) <= 22)
            & (cv2.subtract(r_u8, b_u8) <= 75)
            & ((cv2.subtract(g_u8, r_u8) <= 70) | (cv2.subtract(g_u8, b_u8) <= 35))
        )
        outline_full = outline_bool.view(np.uint8) * 255

        if ow > cls.WORK_MAX_WIDTH:
            outline_work = cv2.resize(
                cv2.dilate(outline_full, cls._K3_RECT),
                (gw, gh),
                interpolation=cv2.INTER_NEAREST,
            )
        else:
            outline_work = cv2.dilate(outline_full, cls._K2)

        hud = cls._build_hud_mask(gh, gw)
        if y_min_ratio is not None:
            y_cut = max(0, min(gh, int(round(y_min_ratio * gh))))
            hud[:y_cut, :] = True

        outline_work[hud] = 0
        mask_closed = cv2.morphologyEx(outline_work, cv2.MORPH_CLOSE, cls._K3_ELL)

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

        sx = ow / float(gw)
        sy = oh / float(gh)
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

            # Inner highlight rim vs outer floor band (also checks actual contour ring for bumpy boulders)
            p_m = np.zeros((sh, sw), dtype=np.uint8)
            cv2.drawContours(p_m, [contours[p_idx] - offset], -1, 255, thickness=-1)
            dil_rim = cv2.dilate(hull_m, cls._K5_ELL)
            rim_bool = (dil_rim > 0) & (~body_bool)
            p_ring = (cv2.dilate(p_m, cls._K3_ELL) > 0) & (~(cv2.erode(p_m, cls._K5_ELL) > 0))
            dil_gap = cv2.dilate(dil_rim, cls._K5_ELL)
            dil_out = cv2.dilate(dil_gap, cls._K11_ELL)
            out_bool = (dil_out > 0) & (~(dil_gap > 0))

            sub_lmax = lum_max[y1:y2, x1:x2]
            sub_lmean = lum_mean[y1:y2, x1:x2]
            sub_mask = mask_closed[y1:y2, x1:x2] > 0

            rim_cov_hull = float(sub_mask[rim_bool].mean()) if rim_bool.any() else 0.0
            rim_cov_ring = float(sub_mask[p_ring].mean()) if p_ring.any() else 0.0
            rim_cov = max(rim_cov_hull, rim_cov_ring)
            rim_lum = float(np.percentile(sub_lmax[rim_bool], 75)) if rim_bool.any() else 0.0
            in_lum_med = float(np.median(sub_lmean[in_bool]))
            in_lum_p25 = float(np.percentile(sub_lmean[in_bool], 25))
            out_lum_med = float(np.median(sub_lmean[out_bool])) if out_bool.any() else 255.0

            contrast_in = rim_lum - in_lum_med
            contrast_out = rim_lum - out_lum_med
            if rim_cov < 0.48 or contrast_in < 55.0 or contrast_out < 32.0:
                continue
            if in_lum_med > 135.0 or in_lum_p25 > 115.0:
                continue

            # Reject hidden Depths ladder wells that have a bright vertical light beam rising above
            top_y1 = max(0, y - max(8, bh))
            top_x1 = max(0, x + bw // 4)
            top_x2 = min(gw, x + (3 * bw) // 4)
            if y > top_y1 and top_x2 > top_x1:
                if float((lum_mean[top_y1:y, top_x1:top_x2] >= 165.0).mean()) >= 0.55:
                    continue

            accepted, ore_color, vein_strength = cls._classify_ore_interior(
                raw, lum_full, hull, x, y, bw, bh, sx, sy, ow, oh, in_lum_med
            )
            if not accepted:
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

            vein_bonus = min(0.12, vein_strength * 1.5)
            conf = min(
                1.0,
                0.48
                + min(0.22, (contrast_in - 55.0) / 140.0 * 0.22)
                + min(0.18, (rim_cov - 0.48) / 0.52 * 0.18)
                + vein_bonus,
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
                    ore_color=ore_color,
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
