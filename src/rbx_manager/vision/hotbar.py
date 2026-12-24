"""Hotbar geometry calculation and slot-digit auto-detection for Roblox bottom slot bar (1..0)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PIL import Image

from rbx_manager.models import HOTBAR_KEYS, Rect

# Reference 1600x900 hotbar defaults matching Roblox 10-slot bottom bar
DEFAULT_REF_WIDTH = 1600
DEFAULT_REF_HEIGHT = 900
DEFAULT_SLOT1_X = 362
DEFAULT_SLOT0_X = 1238
DEFAULT_HOTBAR_Y = 848


@dataclass
class HotbarGeometry:
    slot1_x: int
    slot0_x: int
    hotbar_y: int
    ref_width: int
    ref_height: int
    slot_count: int = 10
    centers: list[tuple[int, int]] | None = None
    source: str = "scaled"  # "detected" | "scaled" | "manual"


class HotbarDetector:
    """Detects Roblox's centered bottom hotbar slot count (1..10) and exact centers.

    Ported from Switchhit_core: checks Roblox's centered N visible slots at
    y ~= 0.942 * height, uniform pitch ~= 0.1081 * height, verifying both crisp
    white slot digit pixels AND dark-gray slot backdrop in each slot's top-left corner.
    """

    PITCH_RATIO = 0.1081
    CENTER_Y_RATIO = 0.942

    @classmethod
    def detect(cls, img: Image.Image) -> tuple[int, list[tuple[int, int]]] | None:
        """Return (slot_count, [(x, y), ...]) in image coordinates if visible, else None."""
        w, h = img.size
        if w < 200 or h < 200:
            return None

        rgb = img.convert("RGB") if img.mode != "RGB" else img
        arr = np.asarray(rgb, dtype=np.uint8)
        pitch = cls.PITCH_RATIO * h
        cy = int(round(cls.CENTER_Y_RATIO * h))
        min_white = max(4, int(0.000018 * h * h))

        def _has_slot_digit(cx: float) -> bool:
            x1 = max(0, int(cx - 0.044 * h))
            x2 = min(w, int(cx - 0.022 * h))
            y1 = max(0, int(cy - 0.044 * h))
            y2 = min(h, int(cy - 0.022 * h))
            if x2 <= x1 or y2 <= y1:
                return False
            patch = arr[y1:y2, x1:x2]
            white = int(np.count_nonzero((patch[:, :, 0] > 220) & (patch[:, :, 1] > 220) & (patch[:, :, 2] > 220)))
            dark = int(np.count_nonzero(np.max(patch, axis=2) < 130))
            return white >= min_white and dark >= min_white

        best_n = 0
        best_score = 0.0
        for n in range(1, 11):
            cxs = [w / 2.0 + (k - (n - 1) / 2.0) * pitch for k in range(n)]
            if cxs[0] < 0.08 * w or cxs[-1] > 0.92 * w:
                continue
            score = 0.0
            for cx in cxs:
                score += 2.0 if _has_slot_digit(cx) else -2.5
            for ghost_x in (cxs[0] - pitch, cxs[-1] + pitch):
                if 0.08 * w <= ghost_x <= 0.92 * w and _has_slot_digit(ghost_x):
                    score -= 3.0
            if score > best_score:
                best_score = score
                best_n = n

        if best_n <= 0 or best_score < 2.0:
            return None

        centers = [
            (int(round(w / 2.0 + (k - (best_n - 1) / 2.0) * pitch)), cy)
            for k in range(best_n)
        ]
        return best_n, centers


def compute_scaled_hotbar(rect: Rect) -> HotbarGeometry:
    """Estimate Roblox 10-slot hotbar coordinates for any window/screen resolution."""
    w = max(320, int(rect.width))
    h = max(240, int(rect.height))

    span_ratio = (DEFAULT_SLOT0_X - DEFAULT_SLOT1_X) / float(DEFAULT_REF_WIDTH)
    span = int(round(w * span_ratio))
    cx = w // 2
    slot1_x = rect.x + max(20, cx - span // 2)
    slot0_x = rect.x + min(w - 20, cx + span // 2)

    bottom_offset = max(28, int(round(h * ((DEFAULT_REF_HEIGHT - DEFAULT_HOTBAR_Y) / float(DEFAULT_REF_HEIGHT)))))
    hotbar_y = rect.y + max(20, h - bottom_offset)

    return HotbarGeometry(
        slot1_x=slot1_x,
        slot0_x=slot0_x,
        hotbar_y=hotbar_y,
        ref_width=w,
        ref_height=h,
        slot_count=10,
        source="scaled",
    )


def detect_hotbar_from_frame(frame_bgr: np.ndarray | None, frame_origin: tuple[int, int]) -> HotbarGeometry | None:
    """Detect Roblox's bottom hotbar slot centers in absolute screen coordinates."""
    if frame_bgr is None or frame_bgr.size == 0:
        return None
    fh, fw = frame_bgr.shape[:2]
    rgb_pil = Image.fromarray(frame_bgr[:, :, ::-1])
    detected = HotbarDetector.detect(rgb_pil)
    if detected is None:
        return None
    n_slots, rel_centers = detected
    abs_centers = [(frame_origin[0] + x, frame_origin[1] + y) for x, y in rel_centers]
    return HotbarGeometry(
        slot1_x=abs_centers[0][0],
        slot0_x=abs_centers[-1][0],
        hotbar_y=abs_centers[0][1],
        ref_width=fw,
        ref_height=fh,
        slot_count=n_slots,
        centers=abs_centers,
        source="detected",
    )


def get_slot_screen_point(
    slot_key: str,
    slot1_x: int,
    slot0_x: int,
    hotbar_y: int,
    detected_centers: list[tuple[int, int]] | None = None,
) -> tuple[int, int] | None:
    """Compute exact (x, y) center coordinate for hotbar key '1'..'0'."""
    if slot_key not in HOTBAR_KEYS:
        return None
    idx = HOTBAR_KEYS.index(slot_key)
    if detected_centers and idx < len(detected_centers):
        return detected_centers[idx]
    x = int(round(slot1_x + (slot0_x - slot1_x) * (idx / 9.0)))
    return (x, int(hotbar_y))
