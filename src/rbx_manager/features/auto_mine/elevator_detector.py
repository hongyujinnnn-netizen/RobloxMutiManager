"""Pure offline-testable detectors for Auto Elevator and hidden Depths ladders.

No window, screen capture, or input controller calls belong in this module.
All detectors are resolution-independent (tested 800x450 to 4K) and rely only
on OpenCV, NumPy, and PIL.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import cv2
import numpy as np
from PIL import Image

from .detector import OreDetector

HudMode = Literal["elevator_in", "elevator_open", "depth", "unknown"]
PromptKind = Literal["interact_down", "talk", "return_surface", "unknown"]


@dataclass(frozen=True)
class ElevatorHudState:
    """Parsed top-center Roblox elevator/depth HUD banner."""

    mode: HudMode = "unknown"
    remaining_sec: int | None = None
    depth: int | None = None
    raw_timer: str = ""

    def format_short(self) -> str:
        """Compact label for Live Status UI."""
        if self.mode == "elevator_in":
            return f"In {self.raw_timer}" if self.raw_timer else "Countdown"
        if self.mode == "elevator_open":
            return f"OPEN {self.raw_timer}".strip()
        if self.mode == "depth":
            d_txt = f"Depth {self.depth}" if self.depth is not None else "Depth"
            return f"{d_txt} · {self.raw_timer}" if self.raw_timer else d_txt
        return "—"


@dataclass(frozen=True)
class ElevatorTarget:
    """Detected cave Elevator entrance landmark (or adjacent FLINT beacon)."""

    cx: float  # Sign / billboard center X
    cy: float  # Sign / billboard center Y
    entry_cx: float  # Walk target X
    entry_cy: float  # Walk target Y
    bbox: tuple[float, float, float, float]
    dist_norm: float  # Distance from player center (0.5, 0.5) to walk target
    dx_norm: float
    dy_norm: float
    confidence: float
    source: Literal["elevator_sign", "flint_landmark"] = "elevator_sign"


@dataclass(frozen=True)
class LadderCandidate:
    """Detected hidden Depths ladder well + vertical light beam."""

    cx: float
    cy: float
    bbox: tuple[float, float, float, float]
    dist_norm: float
    dx_norm: float
    dy_norm: float
    confidence: float


@dataclass(frozen=True)
class PromptDetection:
    """Detected Roblox [E] ProximityPrompt and action classification."""

    kind: PromptKind
    cx: float
    cy: float
    score: float
    text_span: float


# ---------------------------------------------------------------------------
# Compact embedded 10x14 binary templates for the Roblox bold-italic HUD digits
# ---------------------------------------------------------------------------

_DIGIT_PATTERNS: dict[str, tuple[str, ...]] = {
    "0": (
        "....####..",
        "..#######.",
        ".#########",
        ".###..####",
        ".###...###",
        "###....###",
        "###....###",
        "###....###",
        "###...####",
        "###...###.",
        "###...###.",
        "########..",
        ".#######..",
        "..####....",
    ),
    "1": (
        "##########",
        "##########",
        "#########.",
        "....#####.",
        "...######.",
        "...#####..",
        "...#####..",
        "..######..",
        "..######..",
        "..#####...",
        "..#####...",
        ".######...",
        ".#####....",
        "######....",
    ),
    "2": (
        "...#####..",
        "..########",
        "..########",
        "..##...###",
        ".......###",
        ".......###",
        "......###.",
        ".....###..",
        "....####..",
        "...###....",
        ".####.....",
        ".########.",
        "#########.",
        "#########.",
    ),
    "3": (
        "..########",
        "..########",
        "..########",
        "......###.",
        ".....###..",
        "....###...",
        "....####..",
        "...######.",
        "......###.",
        "......###.",
        ".#....###.",
        "#########.",
        "########..",
        ".######...",
    ),
    "4": (
        "......###.",
        ".....###..",
        "....###...",
        "....###...",
        "...###....",
        "..###.....",
        "..###.###.",
        ".###..###.",
        "##########",
        "##########",
        "##########",
        ".....###..",
        ".....###..",
        ".....###..",
    ),
    "5": (
        "...#######",
        "...#######",
        "..########",
        "..###.....",
        "..###.....",
        "..#####...",
        "..#######.",
        ".########.",
        "......###.",
        "......###.",
        ".#....###.",
        "#########.",
        "########..",
        ".######...",
    ),
    "6": (
        "....######",
        "...#######",
        "..#######.",
        ".####.....",
        ".###......",
        "########..",
        "#########.",
        "#########.",
        "####..###.",
        "###...###.",
        "####..###.",
        ".########.",
        ".#######..",
        "..#####...",
    ),
    "7": (
        ".#########",
        ".#########",
        ".#########",
        "###...###.",
        "###..####.",
        ".....###..",
        "....####..",
        "....###...",
        "...####...",
        "...###....",
        "..####....",
        "..###.....",
        ".####.....",
        ".###......",
    ),
    "8": (
        "...#####..",
        "..########",
        "..########",
        ".####..###",
        ".###...###",
        "..########",
        "..#######.",
        ".########.",
        "####..###.",
        "###....##.",
        "###...###.",
        "#########.",
        ".########.",
        "..#####...",
    ),
    "9": (
        "...#####..",
        "..#######.",
        ".#########",
        ".###...###",
        ".###...###",
        ".###...###",
        ".#########",
        "..########",
        "...#######",
        "......###.",
        ".....####.",
        ".#######..",
        "#######...",
        "######....",
    ),
}

_DIGIT_TEMPLATES: dict[str, np.ndarray] = {
    k: np.array([[1.0 if ch == "#" else 0.0 for ch in row] for row in rows], dtype=np.float32)
    for k, rows in _DIGIT_PATTERNS.items()
}


# ---------------------------------------------------------------------------
# Roblox [E] ProximityPrompt keycap template (18x19)
# ---------------------------------------------------------------------------

_E_TPL_STR: tuple[str, ...] = (
    "  ..............  ",
    " ................ ",
    "...++++++++++++...",
    "..+#..........++..",
    "..#............+..",
    "..#............+..",
    "..#............+..",
    "..#.....++.....+..",
    "..#.....+......+..",
    "..#.....++.....+..",
    "..#.....+......+..",
    "..#.....++.....+..",
    "..#............+..",
    "..#............#..",
    "..#+..........+#..",
    "..+############+..",
    "...+##########+...",
    " ................ ",
    "  ..............  ",
)
_E_VAL = {" ": 40, ".": 105, "+": 190, "#": 248}
_E_TPL_BASE = np.array([[_E_VAL[c] for c in row] for row in _E_TPL_STR], dtype=np.uint8)
_E_MASK_BASE = np.array([[0 if c == " " else 255 for c in row] for row in _E_TPL_STR], dtype=np.uint8)


def _build_ladder_template(tw: int = 36, th: int = 46) -> np.ndarray:
    """Synthetic grayscale template of the Depths ladder well + vertical light beam."""
    tpl = np.full((th, tw), 75.0, dtype=np.float32)
    cx = tw * 0.5
    for y in range(0, int(th * 0.58)):
        for x in range(tw):
            dx = abs(x - cx) / (tw * 0.22)
            if dx < 1.3:
                boost = 115.0 * math.exp(-0.5 * (dx * dx))
                tpl[y, x] = min(225.0, 75.0 + boost)
    cv2.ellipse(tpl, (int(cx), int(th * 0.76)), (int(tw * 0.37), int(th * 0.16)), 0, 0, 180, 40.0, -1)
    cv2.ellipse(tpl, (int(cx), int(th * 0.67)), (int(tw * 0.36), int(th * 0.15)), 0, 0, 360, 220.0, -1)
    cv2.ellipse(tpl, (int(cx), int(th * 0.67)), (int(tw * 0.21), int(th * 0.085)), 0, 0, 360, 115.0, -1)
    cv2.rectangle(
        tpl,
        (int(cx - tw * 0.14), int(th * 0.45)),
        (int(cx + tw * 0.14), int(th * 0.66)),
        215.0,
        -1,
    )
    return cv2.GaussianBlur(tpl, (3, 3), 0)


_LADDER_TPL_BASE = _build_ladder_template(36, 46)


def _pil_to_rgb(img: Image.Image) -> np.ndarray:
    rgb = img.convert("RGB") if img.mode != "RGB" else img
    return np.asarray(rgb, dtype=np.uint8)


def is_screen_dark(img: Image.Image, *, lum_threshold: float = 28.0) -> bool:
    """Return True during elevator/ladder black screen fade transitions."""
    ow, oh = img.size
    if ow <= 0 or oh <= 0:
        return False
    raw = _pil_to_rgb(img)
    # Check central gameplay area (excludes top Roblox bar and leaderboard)
    roi = raw[int(oh * 0.18) : int(oh * 0.85), int(ow * 0.18) : int(ow * 0.80)]
    if roi.size == 0:
        return False
    gray = cv2.cvtColor(roi, cv2.COLOR_RGB2GRAY)
    return float(np.percentile(gray, 80)) <= lum_threshold


def pick_open_exit_direction(
    img: Image.Image,
    elevator: ElevatorTarget | None = None,
) -> tuple[float, float]:
    """Pick an orientation-aware exit vector (dx, dy) when leaving the Elevator cab.

    Prefers moving directly away from a visible Elevator sign; otherwise compares
    open cave-floor visibility across the four cardinal quadrants and falls back
    to South (0.0, 1.0) when open space is uniform or South is clear.
    """
    if elevator is not None and elevator.source == "elevator_sign" and elevator.dist_norm > 0.04:
        return -elevator.dx_norm, -elevator.dy_norm

    ow, oh = img.size
    if ow < 120 or oh < 80:
        return 0.0, 1.0

    raw = _pil_to_rgb(img)
    gw, gh = (320, max(120, int(round(oh * 320 / float(ow))))) if ow > 320 else (ow, oh)
    small = cv2.resize(raw, (gw, gh), interpolation=cv2.INTER_AREA) if (gw, gh) != (ow, oh) else raw
    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
    r = small[:, :, 0].astype(np.int16)
    b = small[:, :, 2].astype(np.int16)
    open_floor = (gray >= 55) & ((b - r) >= 8)

    quads: dict[str, tuple[tuple[float, float], np.ndarray]] = {
        "N": ((0.0, -1.0), open_floor[int(gh * 0.22) : int(gh * 0.42), int(gw * 0.35) : int(gw * 0.65)]),
        "S": ((0.0, 1.0), open_floor[int(gh * 0.58) : int(gh * 0.78), int(gw * 0.35) : int(gw * 0.65)]),
        "W": ((-1.0, 0.0), open_floor[int(gh * 0.35) : int(gh * 0.65), int(gw * 0.18) : int(gw * 0.38)]),
        "E": ((1.0, 0.0), open_floor[int(gh * 0.35) : int(gh * 0.65), int(gw * 0.62) : int(gw * 0.82)]),
    }
    scores = {k: (float(mask.mean()) if mask.size else 0.0) for k, (_vec, mask) in quads.items()}
    best_dir = max(scores, key=lambda k: scores[k])
    if best_dir != "S" and scores[best_dir] >= 0.20 and scores[best_dir] >= scores["S"] + 0.15:
        return quads[best_dir][0]
    return 0.0, 1.0


def _match_digit_mask(mask: np.ndarray) -> tuple[str, float]:
    """Match a single binary digit glyph mask against the 10x14 HUD digit templates."""
    norm = (cv2.resize(mask * 255, (10, 14), interpolation=cv2.INTER_AREA) >= 115).astype(np.float32)
    best_d = "?"
    best_iou = -1.0
    for digit, tpl in _DIGIT_TEMPLATES.items():
        inter = float((norm * tpl).sum())
        union = float(np.maximum(norm, tpl).sum())
        iou = inter / max(1.0, union)
        if iou > best_iou:
            best_iou = iou
            best_d = digit
    return best_d, best_iou


class ElevatorHudDetector:
    """Reads the top-center ELEVATOR IN / ELEVATOR OPEN / DEPTH N banner and MM:SS timer."""

    @classmethod
    def _parse_timer(cls, raw_rgb: np.ndarray) -> tuple[int | None, str, int | None]:
        h, w = raw_rgb.shape[:2]
        y_off = int(h * 0.042)
        roi = raw_rgb[y_off : int(h * 0.135), int(w * 0.41) : int(w * 0.59)]
        if roi.size == 0:
            return None, "", None

        rh, rw = roi.shape[:2]
        r = roi[:, :, 0].astype(np.int16)
        g = roi[:, :, 1].astype(np.int16)
        b = roi[:, :, 2].astype(np.int16)
        cmax = np.maximum(np.maximum(r, g), b)
        cmin = np.minimum(np.minimum(r, g), b)
        white = ((cmin >= 210) & ((cmax - cmin) <= 32)).astype(np.uint8) * 255

        num, labels, stats, _ = cv2.connectedComponentsWithStats(white, connectivity=8)
        digits: list[tuple[int, int, int, int, np.ndarray]] = []
        dots: list[tuple[int, int, int, int]] = []
        min_area = max(6, int(round(rh * rh * 0.006)))

        for i in range(1, num):
            x, y, cw, ch, area = stats[i]
            if area < min_area:
                continue
            if ch >= rh * 0.22 and ch <= rh * 0.80 and cw >= rh * 0.09 and cw <= rh * 0.78:
                # Verify dark outline stroke around the white digit (rejects bright snow sky!)
                pad = max(2, int(round(ch * 0.12)))
                x1, y1 = max(0, x - pad), max(0, y - pad)
                x2, y2 = min(rw, x + cw + pad), min(rh, y + ch + pad)
                patch = roi[y1:y2, x1:x2]
                patch_lum = cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY)
                if float(np.percentile(patch_lum, 15)) > 85.0:
                    continue
                digits.append((x, y, cw, ch, (labels[y : y + ch, x : x + cw] == i).astype(np.uint8)))
            elif ch >= rh * 0.06 and ch <= rh * 0.22 and cw <= rh * 0.22:
                dots.append((x, y, cw, ch))

        if len(digits) < 3:
            return None, "", None

        # Keep vertically aligned digits belonging to the largest (bottom) timer row
        digits.sort(key=lambda d: -d[3])
        ref_h = float(digits[0][3])
        ref_yc = float(digits[0][1] + digits[0][3] * 0.5)
        digits = [
            d
            for d in digits
            if abs(d[3] - ref_h) <= ref_h * 0.35 and abs((d[1] + d[3] * 0.5) - ref_yc) <= ref_h * 0.38
        ]
        if len(digits) not in (3, 4):
            return None, "", None

        digits.sort(key=lambda d: d[0])
        med_h = float(np.median([d[3] for d in digits]))

        # Require a valid colon (at least 1 dot) positioned between the minutes and seconds groups!
        split_idx = len(digits) - 2
        gap_left = digits[split_idx - 1][0] + digits[split_idx - 1][2]
        gap_right = digits[split_idx][0]
        if gap_right <= gap_left:
            return None, "", None
        colon_dots = [
            dt for dt in dots if (gap_left - med_h * 0.15) <= (dt[0] + dt[2] * 0.5) <= (gap_right + med_h * 0.15)
        ]
        if not colon_dots:
            return None, "", None

        parsed_chars: list[str] = []
        for _, _, _, _, m in digits:
            ch, iou = _match_digit_mask(m)
            if iou < 0.42 or not ch.isdigit():
                return None, "", None
            parsed_chars.append(ch)

        mins_str = "".join(parsed_chars[:split_idx])
        secs_str = "".join(parsed_chars[split_idx:])
        mins = int(mins_str)
        secs = int(secs_str)
        if secs >= 60 or mins > 59:
            return None, "", None
        timer_top_y = y_off + min(d[1] for d in digits)
        return mins * 60 + secs, f"{mins}:{secs:02d}", int(timer_top_y)

    @classmethod
    def detect(cls, img: Image.Image) -> ElevatorHudState:
        """Detect banner mode, remaining countdown seconds, and depth floor."""
        ow, oh = img.size
        if ow < 200 or oh < 120:
            return ElevatorHudState()

        raw = _pil_to_rgb(img)
        rem_sec, raw_timer, timer_top_y = cls._parse_timer(raw)

        # Anchor header text band directly above the detected timer digits so both
        # fullscreen and windowed Roblox (where the top bar shifts the banner down) work!
        if timer_top_y is not None:
            hy2 = max(int(oh * 0.045), min(int(oh * 0.095), timer_top_y - max(2, int(oh * 0.004))))
            hy1 = max(0, hy2 - int(oh * 0.046))
        else:
            hy1 = int(oh * 0.014)
            hy2 = int(oh * 0.062)
        hroi = raw[hy1:hy2, int(ow * 0.36) : int(ow * 0.64)]
        if hroi.size == 0:
            return ElevatorHudState(mode="unknown", remaining_sec=rem_sec, raw_timer=raw_timer)

        hrh, hrw = hroi.shape[:2]
        hr = hroi[:, :, 0].astype(np.int16)
        hg = hroi[:, :, 1].astype(np.int16)
        hb = hroi[:, :, 2].astype(np.int16)
        htxt = ((np.maximum(np.maximum(hr, hg), hb) >= 200) & (hg >= 180)).astype(np.uint8) * 255

        hnum, hlabels, hstats, _ = cv2.connectedComponentsWithStats(htxt, connectivity=8)
        glyphs: list[tuple[int, int, int, int, int]] = []
        min_g_area = max(4, int(round(hrh * hrh * 0.008)))

        for i in range(1, hnum):
            x, y, cw, ch, area = hstats[i]
            if area < min_g_area:
                continue
            if ch >= hrh * 0.28 and ch <= hrh * 0.88 and cw <= hrh * 1.45:
                # Verify dark outline stroke around header letter
                pad = max(2, int(round(ch * 0.15)))
                x1, y1 = max(0, x - pad), max(0, y - pad)
                x2, y2 = min(hrw, x + cw + pad), min(hrh, y + ch + pad)
                patch_lum = cv2.cvtColor(hroi[y1:y2, x1:x2], cv2.COLOR_RGB2GRAY)
                if float(np.percentile(patch_lum, 15)) > 95.0:
                    continue
                glyphs.append((x, y, cw, ch, i))

        if len(glyphs) < 5:
            return ElevatorHudState()

        med_h = float(np.median([g[3] for g in glyphs]))
        med_yc = float(np.median([g[1] + g[3] * 0.5 for g in glyphs]))
        glyphs = [
            g
            for g in glyphs
            if abs(g[3] - med_h) <= med_h * 0.35 and abs((g[1] + g[3] * 0.5) - med_yc) <= med_h * 0.42
        ]
        if len(glyphs) < 5:
            return ElevatorHudState()

        glyphs.sort(key=lambda g: g[0])
        span_px = float((glyphs[-1][0] + glyphs[-1][2]) - glyphs[0][0])
        span_ratio = span_px / max(1.0, med_h)
        n_glyphs = len(glyphs)

        # Require a valid timer (or strong header alignment centered horizontally) to reject random bright clouds
        if rem_sec is None:
            center_x = ((glyphs[0][0] + glyphs[-1][0] + glyphs[-1][2]) * 0.5) / float(hrw)
            if abs(center_x - 0.50) > 0.14:
                return ElevatorHudState()

        # Check green background glow behind ELEVATOR OPEN banner
        bg_roi = raw[int(oh * 0.01) : int(oh * 0.105), int(ow * 0.40) : int(ow * 0.60)]
        bg_r = float(bg_roi[:, :, 0].mean())
        bg_g = float(bg_roi[:, :, 1].mean())
        bg_b = float(bg_roi[:, :, 2].mean())
        is_green_glow = (bg_g - bg_r) >= 20.0 and (bg_g >= bg_b - 12.0)

        # Classify mode using aspect-ratio-invariant header span/height + glyph count:
        #   DEPTH N       -> n=6..7,  span/h ~ 5.5..7.6
        #   ELEVATOR IN   -> n=10,    span/h ~ 8.6..11.0
        #   ELEVATOR OPEN -> n=12,    span/h ~ 11.4..14.5 (plus green glow)
        if span_ratio >= 11.2 or (n_glyphs >= 11 and (span_ratio >= 10.6 or is_green_glow)):
            return ElevatorHudState(mode="elevator_open", remaining_sec=rem_sec, raw_timer=raw_timer)

        if span_ratio >= 8.2 or n_glyphs >= 9:
            return ElevatorHudState(mode="elevator_in", remaining_sec=rem_sec, raw_timer=raw_timer)

        if 4.5 <= span_ratio <= 8.1 and 5 <= n_glyphs <= 8:
            # Parse rightmost digit(s) of "DEPTH N"
            depth_val: int | None = None
            last_x, last_y, last_w, last_h, last_idx = glyphs[-1]
            d_mask = (hlabels[last_y : last_y + last_h, last_x : last_x + last_w] == last_idx).astype(np.uint8)
            d_ch, d_iou = _match_digit_mask(d_mask)
            if d_ch.isdigit() and d_iou >= 0.40:
                depth_val = int(d_ch)
                # Handle 2-digit depth (e.g. DEPTH 10, DEPTH 12) when n_glyphs >= 7
                if n_glyphs >= 7:
                    px, py, pw, ph, pidx = glyphs[-2]
                    if (last_x - (px + pw)) <= med_h * 0.45:
                        p_mask = (hlabels[py : py + ph, px : px + pw] == pidx).astype(np.uint8)
                        p_ch, p_iou = _match_digit_mask(p_mask)
                        if p_ch.isdigit() and p_iou >= 0.48:
                            depth_val = int(p_ch + d_ch)
            return ElevatorHudState(
                mode="depth",
                remaining_sec=rem_sec,
                depth=depth_val,
                raw_timer=raw_timer,
            )

        return ElevatorHudState(mode="unknown", remaining_sec=rem_sec, raw_timer=raw_timer)


class ElevatorWorldDetector:
    """Detects the cave Elevator's glowing neon-yellow ELEVATOR sign on its dark metal frame."""

    WORK_MAX_WIDTH: int = 960
    _K_GROUP = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))

    @classmethod
    def detect(cls, img: Image.Image) -> ElevatorTarget | None:
        """Return the strongest Elevator landmark candidate in frame, or None."""
        ow, oh = img.size
        if ow < 200 or oh < 120:
            return None

        raw = _pil_to_rgb(img)
        if ow > cls.WORK_MAX_WIDTH:
            gw = cls.WORK_MAX_WIDTH
            gh = max(180, int(round(oh * gw / float(ow))))
            small = cv2.resize(raw, (gw, gh), interpolation=cv2.INTER_AREA)
        else:
            gw, gh = ow, oh
            small = raw

        r = small[:, :, 0].astype(np.int16)
        g = small[:, :, 1].astype(np.int16)
        b = small[:, :, 2].astype(np.int16)

        # Neon-yellow ELEVATOR signboard pixels (pure bright yellow, rejects warm orange lanterns)
        yellow = (
            (r >= 200)
            & (g >= 185)
            & (b <= 115)
            & ((r - b) >= 110)
            & ((g - b) >= 100)
            & (np.abs(r - g) <= 45)
        ).astype(np.uint8) * 255

        # Mask HUD overlays & Flint dialogue banner
        yellow[: int(gh * 0.12), :] = 0
        yellow[int(gh * 0.90) :, :] = 0
        yellow[int(gh * 0.38) : int(gh * 0.63), : int(gw * 0.12)] = 0
        yellow[int(gh * 0.54) : int(gh * 0.72), : int(gw * 0.32)] = 0  # Flint dialogue name
        yellow[int(gh * 0.75) :, : int(gw * 0.18)] = 0
        yellow[: int(gh * 0.28), int(gw * 0.82) :] = 0
        yellow[int(gh * 0.32) : int(gh * 0.75), int(gw * 0.92) :] = 0

        grouped = cv2.dilate(yellow, cls._K_GROUP)
        num, _, stats, _ = cv2.connectedComponentsWithStats(grouped, connectivity=8)
        if num <= 1:
            return None

        gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
        aspect = ow / float(max(1, oh))
        min_raw_px = max(75, int(round((gw * gh) * 0.00022)))
        best: ElevatorTarget | None = None

        for i in range(1, num):
            x, y, cw, ch, _area = stats[i]
            sub_y = yellow[y : y + ch, x : x + cw]
            raw_px = int((sub_y > 0).sum())
            if raw_px < min_raw_px:
                continue

            # Dark metal signboard background check (rejects bright snow / brazier fire)
            dark_frac = float((gray[y : y + ch, x : x + cw] < 72).mean())
            if dark_frac < 0.32:
                continue

            # Multiple yellow letter/chevron blobs inside the sign (ELEVATOR has >= 6)
            sub_n, _, sub_st, _ = cv2.connectedComponentsWithStats(sub_y, connectivity=8)
            min_letter_area = max(3, int(round((gw * gh) * 0.000009)))
            letter_cnt = sum(1 for j in range(1, sub_n) if sub_st[j, cv2.CC_STAT_AREA] >= min_letter_area)
            if letter_cnt < 6:
                continue

            cx_n = (x + cw * 0.5) / float(gw)
            cy_n = (y + ch * 0.5) / float(gh)
            # Walk target is the entrance threshold below the ELEVATOR sign!
            entry_cx = cx_n
            entry_cy = min(0.88, cy_n + max(0.11, (ch / float(gh)) * 1.15))

            dx_n = (entry_cx - OreDetector.PLAYER_X_RATIO) * aspect
            dy_n = entry_cy - OreDetector.PLAYER_Y_RATIO
            dist_n = math.hypot(dx_n, dy_n)

            conf = min(
                1.0,
                0.55
                + min(0.25, (letter_cnt - 5) / 8.0 * 0.25)
                + min(0.20, max(0.0, dark_frac - 0.32) / 0.50 * 0.20),
            )
            cand = ElevatorTarget(
                cx=cx_n,
                cy=cy_n,
                entry_cx=entry_cx,
                entry_cy=entry_cy,
                bbox=(x / float(gw), y / float(gh), (x + cw) / float(gw), (y + ch) / float(gh)),
                dist_norm=dist_n,
                dx_norm=dx_n,
                dy_norm=dy_n,
                confidence=conf,
            )
            if best is None or cand.confidence > best.confidence:
                best = cand

        return best

    @classmethod
    def detect_any(
        cls,
        img: Image.Image,
        *,
        include_flint: bool = True,
    ) -> ElevatorTarget | None:
        """Detect direct ELEVATOR sign first, falling back to adjacent FLINT billboard."""
        direct = cls.detect(img)
        if direct is not None or not include_flint:
            return direct
        return FlintBillboardDetector.detect(img)


class FlintBillboardDetector:
    """Detects the 'FLINT / Mutation Exchange' 3D billboard standing beside the Elevator.

    In bird's-eye Smart Camera view or when facing away from the Elevator gate,
    the yellow ELEVATOR roof sign is often clipped or occluded by cave overhangs,
    whereas FLINT's upright white+cyan billboard remains visible from across the cave.
    """

    WORK_MAX_WIDTH: int = 1440

    @classmethod
    def detect(cls, img: Image.Image) -> ElevatorTarget | None:
        """Return an ElevatorTarget anchored near FLINT, or None."""
        ow, oh = img.size
        if ow < 200 or oh < 120:
            return None

        raw = _pil_to_rgb(img)
        if ow > cls.WORK_MAX_WIDTH:
            gw = cls.WORK_MAX_WIDTH
            gh = max(180, int(round(oh * gw / float(ow))))
            small = cv2.resize(raw, (gw, gh), interpolation=cv2.INTER_AREA)
        else:
            gw, gh = ow, oh
            small = raw

        r = small[:, :, 0].astype(np.int16)
        g = small[:, :, 1].astype(np.int16)
        b = small[:, :, 2].astype(np.int16)
        gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)

        cmin = np.minimum(np.minimum(r, g), b)
        cmax = np.maximum(np.maximum(r, g), b)
        white = ((cmin >= 180) & ((cmax - cmin) <= 45) & ((b - r) >= -15)).astype(np.uint8) * 255

        # Mask HUD overlays while keeping upper-left/upper-right cave open
        white[: int(gh * 0.065), :] = 0
        white[: int(gh * 0.13), int(gw * 0.36) : int(gw * 0.64)] = 0
        white[int(gh * 0.89) :, :] = 0
        white[int(gh * 0.37) : int(gh * 0.64), : int(gw * 0.12)] = 0
        white[int(gh * 0.74) :, : int(gw * 0.19)] = 0
        white[: int(gh * 0.29), int(gw * 0.81) :] = 0
        white[int(gh * 0.32) : int(gh * 0.76), int(gw * 0.91) :] = 0
        white[int(gh * 0.11) : int(gh * 0.19), int(gw * 0.41) : int(gw * 0.59)] = 0

        num, _, stats, _ = cv2.connectedComponentsWithStats(white, connectivity=8)
        if num <= 4:
            return None

        min_h = max(6, int(round(gh * 0.008)))
        max_h = max(18, int(round(gh * 0.045)))
        letters: list[tuple[int, int, int, int]] = []
        for i in range(1, num):
            x, y, cw, ch, area = stats[i]
            if ch < min_h or ch > max_h or cw < 2 or cw > ch * 1.45 or area < 8:
                continue
            pad = max(2, int(round(ch * 0.30)))
            x1, y1 = max(0, x - pad), max(0, y - pad)
            x2, y2 = min(gw, x + cw + pad), min(gh, y + ch + pad)
            if float(np.percentile(gray[y1:y2, x1:x2], 15)) > 95.0:
                continue
            letters.append((int(x), int(y), int(cw), int(ch)))

        if len(letters) < 4:
            return None

        letters.sort(key=lambda l: (l[1], l[0]))
        used = [False] * len(letters)
        words: list[list[tuple[int, int, int, int]]] = []
        for i in range(len(letters)):
            if used[i]:
                continue
            _x, y, _cw, ch = letters[i]
            yc = y + ch * 0.5
            row = [i]
            for j in range(i + 1, len(letters)):
                if used[j]:
                    continue
                _xj, yj, _cwj, chj = letters[j]
                if abs((yj + chj * 0.5) - yc) <= max(ch, chj) * 0.35 and abs(chj - ch) <= max(ch, chj) * 0.38:
                    row.append(j)
            row.sort(key=lambda idx: letters[idx][0])
            cur = [row[0]]
            for idx in row[1:]:
                prev = letters[cur[-1]]
                nxt = letters[idx]
                med_h = float(np.median([letters[k][3] for k in cur]))
                if nxt[0] - (prev[0] + prev[2]) <= med_h * 1.15:
                    cur.append(idx)
                else:
                    if 4 <= len(cur) <= 6:
                        words.append([letters[k] for k in cur])
                        for k in cur:
                            used[k] = True
                    cur = [idx]
            if 4 <= len(cur) <= 6:
                words.append([letters[k] for k in cur])
                for k in cur:
                    used[k] = True

        aspect = ow / float(max(1, oh))
        best: ElevatorTarget | None = None

        for grp in words:
            gx1 = min(l[0] for l in grp)
            gy1 = min(l[1] for l in grp)
            gx2 = max(l[0] + l[2] for l in grp)
            gy2 = max(l[1] + l[3] for l in grp)
            gw_l = float(gx2 - gx1)
            gh_l = float(np.median([l[3] for l in grp]))
            span_ratio = gw_l / max(1.0, gh_l)
            if not (3.3 <= span_ratio <= 6.5):
                continue

            # "FLINT" always contains narrow vertical letter(s) (L/I) + wide letters (F/N/T)
            narrow_cnt = sum(1 for l in grp if l[2] <= gh_l * 0.50)
            wide_cnt = sum(1 for l in grp if l[2] >= gh_l * 0.60)
            if narrow_cnt < 1 or wide_cnt < 2:
                continue

            cx_l = (gx1 + gx2) * 0.5
            sy1 = min(gh - 1, int(gy2 + max(1, gh_l * 0.15)))
            sy2 = min(gh, int(gy2 + max(10, gh_l * 2.50)))
            sx1 = max(0, int(cx_l - gw_l * 1.40))
            sx2 = min(gw, int(cx_l + gw_l * 1.40))
            if sy2 - sy1 < 4 or sx2 - sx1 < gw_l:
                continue

            sr = r[sy1:sy2, sx1:sx2]
            sg = g[sy1:sy2, sx1:sx2]
            sb = b[sy1:sy2, sx1:sx2]
            sub_txt = (
                (sb >= 165) & (sg >= 155) & (sr >= 125) & ((sb - sr) >= -15) & ((sb - sr) <= 75)
            ).astype(np.uint8) * 255

            row_cnts = (sub_txt > 0).sum(axis=1)
            active = row_cnts >= max(4, int(gw_l * 0.12))
            runs: list[tuple[int, int]] = []
            in_run = False
            r_start = 0
            for ri, val in enumerate(active):
                if val and not in_run:
                    r_start = ri
                    in_run = True
                elif not val and in_run:
                    runs.append((r_start, ri))
                    in_run = False
            if in_run:
                runs.append((r_start, len(active)))

            matched = False
            sub_box = (gx1, gy1, gx2, gy2)
            for r1, r2 in runs:
                if (r2 - r1) < 2 or (r2 - r1) > max(9, gh_l * 1.35):
                    continue
                band_txt = sub_txt[r1:r2, :]
                cols = np.where(band_txt.any(axis=0))[0]
                if cols.size < 10:
                    continue
                sub_x1, sub_x2 = int(cols[0]), int(cols[-1])
                sub_w = float(sub_x2 - sub_x1)
                w_ratio = sub_w / max(1.0, gw_l)
                if not (1.40 <= w_ratio <= 2.85):
                    continue
                sub_cx = sx1 + (sub_x1 + sub_x2) * 0.5
                if abs(sub_cx - cx_l) > gw_l * 0.40:
                    continue
                fill_frac = float((band_txt[:, sub_x1 : sub_x2 + 1] > 0).mean())
                if not (0.10 <= fill_frac <= 0.65):
                    continue
                sub_gray = gray[sy1 + r1 : sy1 + r2, sx1 + sub_x1 : sx1 + sub_x2 + 1]
                if sub_gray.size == 0 or float(np.percentile(sub_gray, 15)) > 110.0:
                    continue
                matched = True
                sub_box = (sx1 + sub_x1, gy1, sx1 + sub_x2, sy1 + r2)
                break

            if not matched:
                continue

            cx_n = cx_l / float(gw)
            cy_n = (gy2 + gh_l * 0.5) / float(gh)
            entry_cx = cx_n
            entry_cy = min(0.92, cy_n + 0.03)
            dx_n = (entry_cx - OreDetector.PLAYER_X_RATIO) * aspect
            dy_n = entry_cy - OreDetector.PLAYER_Y_RATIO
            dist_n = math.hypot(dx_n, dy_n)
            conf = 0.80 if len(grp) == 5 else 0.72
            cand = ElevatorTarget(
                cx=cx_n,
                cy=cy_n,
                entry_cx=entry_cx,
                entry_cy=entry_cy,
                bbox=(
                    sub_box[0] / float(gw),
                    sub_box[1] / float(gh),
                    sub_box[2] / float(gw),
                    sub_box[3] / float(gh),
                ),
                dist_norm=dist_n,
                dx_norm=dx_n,
                dy_norm=dy_n,
                confidence=conf,
                source="flint_landmark",
            )
            if best is None or cand.confidence > best.confidence:
                best = cand

        return best


class LadderDetector:
    """Detects hidden Depths ladder wells (icy-white circular ring + vertical white light beam)."""

    WORK_MAX_WIDTH: int = 560
    MATCH_THRESHOLD: float = 0.74

    @classmethod
    def detect(
        cls,
        img: Image.Image,
        *,
        threshold: float | None = None,
    ) -> list[LadderCandidate]:
        """Return detected hidden ladder candidates sorted by confidence descending."""
        ow, oh = img.size
        if ow < 200 or oh < 120:
            return []

        raw = _pil_to_rgb(img)
        if ow > cls.WORK_MAX_WIDTH:
            gw = cls.WORK_MAX_WIDTH
            gh = max(180, int(round(oh * gw / float(ow))))
            small = cv2.resize(raw, (gw, gh), interpolation=cv2.INTER_AREA)
        else:
            gw, gh = ow, oh
            small = raw

        rgb_f = small.astype(np.float32)
        r, g, b = rgb_f[:, :, 0], rgb_f[:, :, 1], rgb_f[:, :, 2]
        gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY).astype(np.float32)

        thr = float(cls.MATCH_THRESHOLD if threshold is None else threshold)
        aspect = ow / float(max(1, oh))
        raw_cands: list[LadderCandidate] = []

        for wf in (0.042, 0.056, 0.072, 0.092, 0.115):
            tw = max(18, int(round(gw * wf)))
            th = max(24, int(round(tw * 46.0 / 36.0)))
            if th >= gh * 0.50 or tw >= gw * 0.40:
                continue

            tpl = cv2.resize(_LADDER_TPL_BASE, (tw, th), interpolation=cv2.INTER_AREA)
            res = cv2.matchTemplate(gray, tpl, cv2.TM_CCOEFF_NORMED)
            res = np.nan_to_num(res, nan=0.0, posinf=0.0, neginf=0.0)
            res[: int(gh * 0.02), :] = 0.0
            res[max(0, int(gh * 0.86) - th) :, :] = 0.0
            res[:, : int(gw * 0.11)] = 0.0
            res[:, max(0, int(gw * 0.84) - tw) :] = 0.0

            res_work = res.copy()
            for _ in range(3):
                _, mv, _, ml = cv2.minMaxLoc(res_work)
                if mv < thr:
                    break
                x, y = ml
                cv2.rectangle(
                    res_work,
                    (max(0, x - tw // 2), max(0, y - th // 2)),
                    (min(res_work.shape[1] - 1, x + tw // 2), min(res_work.shape[0] - 1, y + th // 2)),
                    0.0,
                    -1,
                )

                cx_n = (x + tw * 0.5) / float(gw)
                cy_n = (y + th * 0.67) / float(gh)
                # Reject top-center HUD timer area
                if cy_n < 0.14 and 0.38 <= cx_n <= 0.62:
                    continue

                bx1, bx2 = x + int(tw * 0.32), x + int(tw * 0.68)
                by1, by2 = y + int(th * 0.05), y + int(th * 0.52)
                fl_x1, fl_x2 = x, x + int(tw * 0.24)
                fr_x1, fr_x2 = x + int(tw * 0.76), x + tw
                if bx2 <= bx1 or by2 <= by1 or fl_x2 <= fl_x1 or fr_x2 <= fr_x1:
                    continue

                beam_l = float(gray[by1:by2, bx1:bx2].mean())
                flank_l = 0.5 * (
                    float(gray[by1:by2, fl_x1:fl_x2].mean())
                    + float(gray[by1:by2, fr_x1:fr_x2].mean())
                )
                beam_r = float(r[by1:by2, bx1:bx2].mean())
                beam_g = float(g[by1:by2, bx1:bx2].mean())
                beam_b = float(b[by1:by2, bx1:bx2].mean())
                flank_r = 0.5 * (
                    float(r[by1:by2, fl_x1:fl_x2].mean())
                    + float(r[by1:by2, fr_x1:fr_x2].mean())
                )
                flank_b = 0.5 * (
                    float(b[by1:by2, fl_x1:fl_x2].mean())
                    + float(b[by1:by2, fr_x1:fr_x2].mean())
                )

                # Blue cave backdrop + brighter neutral-white vertical beam
                if (flank_b - flank_r) < 16.0:
                    continue
                if (beam_l - flank_l) < 18.0 or (beam_r - flank_r) < 22.0:
                    continue
                # Reject warm amber lanterns, red capes, and cyan floor cracks
                if (beam_r - beam_b) > 25.0 or (beam_r - beam_g) > 25.0 or (beam_b - beam_r) > 55.0:
                    continue

                ry1, ry2 = y + int(th * 0.52), y + int(th * 0.88)
                rr = r[ry1:ry2, x : x + tw]
                rg = g[ry1:ry2, x : x + tw]
                rb = b[ry1:ry2, x : x + tw]
                if float(((rr >= 195.0) & ((rr - rb) >= 65.0)).mean()) > 0.03:
                    continue
                if float(((rr >= 135.0) & ((rr - rg) >= 40.0) & ((rr - rb) >= 40.0)).mean()) > 0.06:
                    continue

                ring_l = gray[ry1:ry2, x : x + tw]
                ring_p90 = float(np.percentile(ring_l, 90))
                if float(np.percentile(rb, 90)) < 180.0 or ring_p90 < 160.0:
                    continue

                cy1, cy2 = y + int(th * 0.78), min(gh, y + th)
                collar = gray[cy1:cy2, x + int(tw * 0.20) : x + int(tw * 0.80)]
                if collar.size == 0:
                    continue
                collar_p25 = float(np.percentile(collar, 25))
                if (ring_p90 - collar_p25) < 55.0:
                    continue

                dx_n = (cx_n - OreDetector.PLAYER_X_RATIO) * aspect
                dy_n = cy_n - OreDetector.PLAYER_Y_RATIO
                dist_n = math.hypot(dx_n, dy_n)

                raw_cands.append(
                    LadderCandidate(
                        cx=cx_n,
                        cy=cy_n,
                        bbox=(x / float(gw), y / float(gh), (x + tw) / float(gw), (y + th) / float(gh)),
                        dist_norm=dist_n,
                        dx_norm=dx_n,
                        dy_norm=dy_n,
                        confidence=float(mv),
                    )
                )

        # NMS deduplicate across scales keeping highest-confidence match
        raw_cands.sort(key=lambda c: -c.confidence)
        merged: list[LadderCandidate] = []
        for cand in raw_cands:
            if any(math.hypot(cand.cx - prev.cx, cand.cy - prev.cy) < 0.05 for prev in merged):
                continue
            merged.append(cand)
        return merged


class PromptDetector:
    """Detects Roblox's [E] ProximityPrompt and distinguishes Talk / Ride Down / Climb Down."""

    WORK_MAX_WIDTH: int = 720
    MATCH_THRESHOLD: float = 0.67

    @classmethod
    def detect(cls, img: Image.Image) -> PromptDetection | None:
        """Return detected [E] prompt with action classification, or None."""
        ow, oh = img.size
        if ow < 200 or oh < 120:
            return None

        raw = _pil_to_rgb(img)
        if ow > cls.WORK_MAX_WIDTH:
            scale = cls.WORK_MAX_WIDTH / float(ow)
            gw = cls.WORK_MAX_WIDTH
            gh = max(160, int(round(oh * scale)))
            small = cv2.resize(raw, (gw, gh), interpolation=cv2.INTER_AREA)
        else:
            scale = 1.0
            gw, gh = ow, oh
            small = raw

        # Crop gameplay interior (excludes top/bottom/side HUD -> faster & zero HUD FPs)
        x_off = int(gw * 0.12)
        y_off = int(gh * 0.14)
        x_end = int(gw * 0.84)
        y_end = int(gh * 0.88)
        gray = cv2.cvtColor(small[y_off:y_end, x_off:x_end], cv2.COLOR_RGB2GRAY)
        base_h = max(11, int(round(gh * 0.0375)))
        best: tuple[float, int, int, int, int] | None = None

        # Inner 14x15 keycap crop (no mask needed -> uses OpenCV's fast FFT correlation!)
        inner_tpl = _E_TPL_BASE[1:18, 1:17]
        for mult in (0.82, 0.96, 1.12, 1.26):
            th = max(10, int(round(base_h * mult * 17.0 / 19.0)))
            tw = max(10, int(round(th * 16.0 / 17.0)))
            if th >= gray.shape[0] or tw >= gray.shape[1]:
                continue
            tpl = cv2.resize(inner_tpl, (tw, th), interpolation=cv2.INTER_AREA)
            res = cv2.matchTemplate(gray, tpl, cv2.TM_CCOEFF_NORMED)
            _, mv, _, ml = cv2.minMaxLoc(res)
            if best is None or float(mv) > best[0]:
                best = (float(mv), ml[0] + x_off, ml[1] + y_off, tw, th)

        if best is None or best[0] < cls.MATCH_THRESHOLD:
            return None

        score, x, y, tw, th = best
        # Reject colorful non-UI icons: inner keycap should be low-saturation grey/white
        ix1, iy1 = x + int(tw * 0.22), y + int(th * 0.22)
        ix2, iy2 = x + int(tw * 0.78), y + int(th * 0.78)
        if ix2 <= ix1 or iy2 <= iy1:
            return None
        inner_rgb = small[iy1:iy2, ix1:ix2].astype(np.float32)
        inner_sat = float((inner_rgb.max(axis=2) - inner_rgb.min(axis=2)).mean())
        if inner_sat > 52.0:
            return None

        # Measure bold white action text at full resolution directly to the right of [E]
        fx = int(round(x / scale))
        fy = int(round(y / scale))
        ftw = max(12, int(round(tw / scale)))
        fth = max(12, int(round(th / scale)))

        tx1 = min(ow - 1, int(fx + ftw * 1.15))
        tx2 = min(ow, int(fx + ftw * 7.8))
        ty1 = max(0, int(fy + fth * 0.35))
        ty2 = min(oh, int(fy + fth * 1.18))
        span = 0.0
        if tx2 > tx1 + 4 and ty2 > ty1 + 4:
            roi = raw[ty1:ty2, tx1:tx2]
            roi_gray = cv2.cvtColor(roi, cv2.COLOR_RGB2GRAY)
            rh, rw = roi_gray.shape[:2]
            rr = roi[:, :, 0].astype(np.int16)
            rg = roi[:, :, 1].astype(np.int16)
            rb = roi[:, :, 2].astype(np.int16)
            cmax = np.maximum(np.maximum(rr, rg), rb)
            cmin = np.minimum(np.minimum(rr, rg), rb)
            white = ((cmin >= 180) & ((cmax - cmin) <= 42)).astype(np.uint8) * 255
            tn, _, tstats, _ = cv2.connectedComponentsWithStats(white, connectivity=8)
            # Filter candidate glyphs: require text-like shape and dark prompt backdrop
            # around each glyph so bright background objects (snow, beams, ore rims)
            # cannot inflate text_span and misclassify the prompt.
            glyphs: list[tuple[int, int, float, int]] = []
            min_a = max(3, int(round((fth * 0.10) ** 2)))
            for j in range(1, tn):
                jx, jy, jw, jh, ja = tstats[j]
                if not (fth * 0.16 <= jh <= fth * 0.72 and jw <= ftw * 1.25 and ja >= min_a):
                    continue
                # Reject solid white non-letter blocks (e.g. snow chunks / bright panels)
                fill_ratio = float(ja) / float(max(1, jw * jh))
                if jw >= ftw * 0.45 and fill_ratio > 0.84:
                    continue
                # Verify dark prompt pill / drop-shadow backdrop immediately around glyph
                pad = max(2, int(round(jh * 0.25)))
                px1, py1 = max(0, jx - pad), max(0, jy - pad)
                px2, py2 = min(rw, jx + jw + pad), min(rh, jy + jh + pad)
                if float(np.percentile(roi_gray[py1:py2, px1:px2], 20)) > 95.0:
                    continue
                glyphs.append((jx, jx + jw, jy + jh * 0.5, jh))
            glyphs.sort(key=lambda item: item[0])
            kept: list[tuple[int, int, float, int]] = []
            for a, bx, yc, gh_i in glyphs:
                if not kept:
                    if a <= ftw * 1.25:
                        kept.append((a, bx, yc, gh_i))
                else:
                    ref_yc = float(np.median([k[2] for k in kept]))
                    ref_h = float(np.median([k[3] for k in kept]))
                    # Require horizontal continuity (bridges normal word spaces even if a
                    # narrow glyph drops at low res, while rejecting distant background noise)
                    # and single-line vertical alignment.
                    if (
                        (a - kept[-1][1]) <= ftw * 0.70
                        and abs(yc - ref_yc) <= max(3.5, ref_h * 0.65)
                        and (ref_h * 0.40 <= gh_i <= ref_h * 2.00)
                    ):
                        kept.append((a, bx, yc, gh_i))
                    elif (a - kept[-1][1]) > ftw * 0.70:
                        break
            if kept:
                span = float(max(k[1] for k in kept) - kept[0][0]) / float(ftw)

        if span <= 0.0:
            return None
        if span < 1.30:
            kind = "talk"
        elif span <= 3.95:
            kind = "interact_down"
        else:
            kind = "return_surface"

        return PromptDetection(
            kind=kind,
            cx=(x + tw * 0.5) / float(gw),
            cy=(y + th * 0.5) / float(gh),
            score=score,
            text_span=span,
        )
