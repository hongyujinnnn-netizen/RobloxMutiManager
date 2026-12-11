"""Fast detector for Roblox 'Tap Fast! (000)' / 'Click Fast! (000)' fishing minigame bar.

Ported cleanly from Fishing_core/fishing_bot.py and accelerated with NumPy.
"""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw


class ClickFastDetector:
    """Detects the 'Click Fast!' / 'Tap Fast!' fishing minigame bar on both PC and landscape layouts.

    Regions (normalized 0..1):
      1. Lime-Green Progress Bar Fill: x in [0.200, 0.560], y in [0.790, 0.930]
      2. Red 'STOP' Octagon Badge:     x in [0.690, 0.800], y in [0.800, 0.940]
      3. White 'Tap/Click Fast!' Text: x in [0.360, 0.590], y in [0.745, 0.870]
    """

    BAR_BOX = (0.200, 0.790, 0.560, 0.930)
    FULL_BAR_BOX = (0.200, 0.785, 0.800, 0.940)
    STOP_BOX = (0.690, 0.800, 0.800, 0.940)
    TEXT_BOX = (0.360, 0.745, 0.590, 0.870)

    @staticmethod
    def _crop_rgb_array(rgb_arr: np.ndarray, box: tuple[float, float, float, float]) -> np.ndarray:
        h, w = rgb_arr.shape[:2]
        x1, y1 = max(0, int(w * box[0])), max(0, int(h * box[1]))
        x2, y2 = min(w, int(w * box[2])), min(h, int(h * box[3]))
        sub = rgb_arr[y1:y2, x1:x2]
        if sub.shape[0] > 4 and sub.shape[1] > 4:
            sub = sub[::2, ::2]
        return sub

    @classmethod
    def detect(
        cls,
        img: Image.Image,
        annotate: bool = False,
    ) -> tuple[bool, str, Image.Image]:
        """Return (detected, metrics_text, image_or_annotated)."""
        w, h = img.size
        if w < 100 or h < 100:
            return False, "Invalid image size", img

        rgb_img = img.convert("RGB") if img.mode != "RGB" else img
        arr = np.asarray(rgb_img, dtype=np.uint8)

        # 1. Lime-Green Progress Bar region
        bar = cls._crop_rgb_array(arr, cls.BAR_BOX)
        bar_total = max(1, bar.shape[0] * bar.shape[1])
        br, bg, bb = bar[:, :, 0].astype(np.int16), bar[:, :, 1].astype(np.int16), bar[:, :, 2].astype(np.int16)
        green_count = int(np.count_nonzero((bg >= 175) & (br >= 50) & (br <= 195) & (bb <= 95) & ((bg - bb) >= 95)))
        green_ratio = green_count / bar_total

        # 2. Red 'STOP' badge region
        stop = cls._crop_rgb_array(arr, cls.STOP_BOX)
        stop_total = max(1, stop.shape[0] * stop.shape[1])
        sr, sg, sb = stop[:, :, 0].astype(np.int16), stop[:, :, 1].astype(np.int16), stop[:, :, 2].astype(np.int16)
        red_count = int(np.count_nonzero((sr >= 170) & (sg <= 90) & (sb <= 90) & ((sr - sg) >= 90)))
        red_ratio = red_count / stop_total

        # 3. White 'Tap Fast!' / 'Click Fast!' text region
        text = cls._crop_rgb_array(arr, cls.TEXT_BOX)
        text_total = max(1, text.shape[0] * text.shape[1])
        white_count = int(np.count_nonzero((text[:, :, 0] >= 220) & (text[:, :, 1] >= 220) & (text[:, :, 2] >= 220)))
        white_ratio = white_count / text_total

        detected = (
            (green_ratio >= 0.018 and red_ratio >= 0.025)
            or (green_ratio >= 0.018 and white_ratio >= 0.030)
            or (red_ratio >= 0.025 and white_ratio >= 0.030)
        )

        metrics = (
            f"ClickFast={'YES' if detected else 'NO'} "
            f"(GreenBar:{green_ratio * 100:.1f}%, RedSTOP:{red_ratio * 100:.1f}%, Text:{white_ratio * 100:.1f}%)"
        )

        if not annotate:
            return detected, metrics, img

        annotated = rgb_img.copy()
        draw = ImageDraw.Draw(annotated)
        fx1, fy1, fx2, fy2 = (
            int(w * cls.FULL_BAR_BOX[0]),
            int(h * cls.FULL_BAR_BOX[1]),
            int(w * cls.FULL_BAR_BOX[2]),
            int(h * cls.FULL_BAR_BOX[3]),
        )
        sx1, sy1, sx2, sy2 = (
            int(w * cls.STOP_BOX[0]),
            int(h * cls.STOP_BOX[1]),
            int(w * cls.STOP_BOX[2]),
            int(h * cls.STOP_BOX[3]),
        )
        tx1, ty1, tx2, ty2 = (
            int(w * cls.TEXT_BOX[0]),
            int(h * cls.TEXT_BOX[1]),
            int(w * cls.TEXT_BOX[2]),
            int(h * cls.TEXT_BOX[3]),
        )
        main_color = "#00FF66" if detected else "#88C0D0"
        draw.rectangle([fx1, fy1, fx2, fy2], outline=main_color, width=4)
        draw.rectangle([sx1, sy1, sx2, sy2], outline="#FF4444", width=3)
        draw.rectangle([tx1, ty1, tx2, ty2], outline="#FFEB3B", width=2)
        return detected, metrics, annotated
