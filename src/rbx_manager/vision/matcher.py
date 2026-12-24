"""OpenCV template matching and RGB color blob matching with preview rendering."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from rbx_manager.models import FarmRule, MatchMode, MatchResult, Rect
from rbx_manager.storage.paths import resolve_template_path


class VisualMatcher:
    """Matches screen frames against image templates or target RGB colors."""

    def __init__(self) -> None:
        self._template_cache: dict[str, tuple[float, np.ndarray]] = {}

    def clear_cache(self) -> None:
        self._template_cache.clear()

    def load_template_bgr(self, template_path: str) -> np.ndarray | None:
        """Load template PNG as BGR numpy array, cached by file mtime."""
        if not template_path:
            return None
        resolved = resolve_template_path(template_path)
        if not resolved.exists() or not resolved.is_file():
            return None

        key = str(resolved)
        mtime = resolved.stat().st_mtime
        cached = self._template_cache.get(key)
        if cached and cached[0] == mtime:
            return cached[1]

        # Read via numpy buffer so Unicode Windows file paths always work
        data = np.fromfile(str(resolved), dtype=np.uint8)
        img = cv2.imdecode(data, cv2.IMREAD_COLOR)
        if img is None or img.size == 0:
            return None
        self._template_cache[key] = (mtime, img)
        return img

    def match_rule(
        self,
        frame_bgr: np.ndarray,
        frame_origin: tuple[int, int],
        rule: FarmRule,
    ) -> MatchResult:
        """Evaluate one FarmRule against a captured BGR frame."""
        if frame_bgr is None or frame_bgr.size == 0:
            return MatchResult(found=False, confidence=0.0, message="Empty screen capture")

        fh, fw = frame_bgr.shape[:2]
        roi_offset_x = 0
        roi_offset_y = 0
        search_bgr = frame_bgr

        if rule.roi and rule.roi.is_valid():
            rx1 = max(0, min(fw - 1, rule.roi.x))
            ry1 = max(0, min(fh - 1, rule.roi.y))
            rx2 = max(rx1, min(fw, rule.roi.right))
            ry2 = max(ry1, min(fh, rule.roi.bottom))
            if rx2 - rx1 < 4 or ry2 - ry1 < 4:
                return MatchResult(
                    found=False,
                    confidence=0.0,
                    message="Scan ROI lies outside current window",
                )
            search_bgr = frame_bgr[ry1:ry2, rx1:rx2]
            roi_offset_x = rx1
            roi_offset_y = ry1

        origin_x = frame_origin[0] + roi_offset_x
        origin_y = frame_origin[1] + roi_offset_y

        if rule.match_mode == MatchMode.COLOR:
            res = self._match_color(search_bgr, (origin_x, origin_y), rule)
        else:
            res = self._match_template(search_bgr, (origin_x, origin_y), rule)

        # Shift relative_box back into full frame coordinates for preview overlay
        if res.relative_box is not None:
            res.relative_box = Rect(
                x=res.relative_box.x + roi_offset_x,
                y=res.relative_box.y + roi_offset_y,
                width=res.relative_box.width,
                height=res.relative_box.height,
            )
        return res

    def _match_template(
        self,
        search_bgr: np.ndarray,
        origin: tuple[int, int],
        rule: FarmRule,
    ) -> MatchResult:
        tpl_bgr = self.load_template_bgr(rule.template_path)
        if tpl_bgr is None:
            return MatchResult(
                found=False,
                confidence=0.0,
                message="Template image not set (click Snip Template)",
            )

        if rule.use_grayscale:
            search_img = cv2.cvtColor(search_bgr, cv2.COLOR_BGR2GRAY)
            tpl_base = cv2.cvtColor(tpl_bgr, cv2.COLOR_BGR2GRAY)
        else:
            search_img = search_bgr
            tpl_base = tpl_bgr

        sh, sw = search_img.shape[:2]
        scales = (0.90, 0.95, 1.0, 1.05, 1.10) if rule.multi_scale else (1.0,)

        best_val = -1.0
        best_loc = (0, 0)
        best_size = (tpl_base.shape[1], tpl_base.shape[0])

        for scale in scales:
            if scale == 1.0:
                tpl = tpl_base
            else:
                nw = max(4, int(round(tpl_base.shape[1] * scale)))
                nh = max(4, int(round(tpl_base.shape[0] * scale)))
                interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LINEAR
                tpl = cv2.resize(tpl_base, (nw, nh), interpolation=interp)

            th, tw = tpl.shape[:2]
            if th > sh or tw > sw:
                continue

            result = cv2.matchTemplate(search_img, tpl, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, max_loc = cv2.minMaxLoc(result)
            if float(max_val) > best_val:
                best_val = float(max_val)
                best_loc = (int(max_loc[0]), int(max_loc[1]))
                best_size = (tw, th)

        if best_val < 0.0:
            return MatchResult(
                found=False,
                confidence=0.0,
                message="Template is larger than the scan area",
            )

        clamped_conf = max(0.0, min(1.0, best_val))
        rel_box = Rect(x=best_loc[0], y=best_loc[1], width=best_size[0], height=best_size[1])
        abs_box = Rect(
            x=origin[0] + rel_box.x,
            y=origin[1] + rel_box.y,
            width=rel_box.width,
            height=rel_box.height,
        )
        found = clamped_conf >= rule.confidence
        status = "MATCH" if found else "Below threshold"
        return MatchResult(
            found=found,
            confidence=clamped_conf,
            box=abs_box,
            relative_box=rel_box,
            message=f"{status}: {clamped_conf * 100:.1f}% (need {rule.confidence * 100:.0f}%)",
        )

    def _match_color(
        self,
        search_bgr: np.ndarray,
        origin: tuple[int, int],
        rule: FarmRule,
    ) -> MatchResult:
        r, g, b = rule.target_color
        tol = max(0, min(128, int(rule.color_tolerance)))
        # OpenCV uses BGR channel order
        lower = np.array([max(0, b - tol), max(0, g - tol), max(0, r - tol)], dtype=np.uint8)
        upper = np.array([min(255, b + tol), min(255, g + tol), min(255, r + tol)], dtype=np.uint8)

        mask = cv2.inRange(search_bgr, lower, upper)
        kernel = np.ones((3, 3), dtype=np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return MatchResult(
                found=False,
                confidence=0.0,
                matched_area=0,
                message="Target color not found on screen",
            )

        largest = max(contours, key=cv2.contourArea)
        area = int(cv2.contourArea(largest))
        x, y, w, h = cv2.boundingRect(largest)

        min_area = max(1, int(rule.min_color_area))
        conf = min(1.0, area / float(min_area))
        found = area >= min_area

        rel_box = Rect(x=int(x), y=int(y), width=int(w), height=int(h))
        abs_box = Rect(
            x=origin[0] + rel_box.x,
            y=origin[1] + rel_box.y,
            width=rel_box.width,
            height=rel_box.height,
        )
        return MatchResult(
            found=found,
            confidence=conf,
            box=abs_box,
            relative_box=rel_box,
            matched_area=area,
            message=f"{'MATCH' if found else 'Too small'}: {area} px² (need {min_area} px²)",
        )


def annotate_match_preview(
    frame_bgr: np.ndarray,
    rule: FarmRule,
    result: MatchResult,
) -> np.ndarray:
    """Draw ROI box, detected bounding box, and click crosshair on a copy of frame_bgr."""
    vis = frame_bgr.copy()

    # Draw custom scan ROI in cyan if present
    if rule.roi and rule.roi.is_valid():
        cv2.rectangle(
            vis,
            (rule.roi.x, rule.roi.y),
            (rule.roi.right, rule.roi.bottom),
            (255, 220, 40),
            2,
        )
        cv2.putText(
            vis,
            "SCAN ROI",
            (rule.roi.x + 6, max(20, rule.roi.y + 20)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (255, 220, 40),
            2,
            cv2.LINE_AA,
        )

    if result.relative_box and result.relative_box.is_valid():
        box = result.relative_box
        color = (80, 235, 110) if result.found else (65, 90, 245)
        cv2.rectangle(vis, (box.x, box.y), (box.right, box.bottom), color, 3)

        cx = box.center[0] + rule.click_offset_x
        cy = box.center[1] + rule.click_offset_y
        cv2.drawMarker(vis, (cx, cy), (0, 255, 255), cv2.MARKER_CROSS, 18, 2)

        label = f"{'MATCH' if result.found else 'BEST'} {result.confidence * 100:.1f}%"
        label_y = max(24, box.y - 10)
        cv2.putText(
            vis,
            label,
            (box.x, label_y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.65,
            color,
            2,
            cv2.LINE_AA,
        )
    return vis


def save_template_png(bgr_image: np.ndarray, destination: Path) -> Path:
    """Save BGR numpy image to PNG safely even with Unicode paths."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    ok, encoded = cv2.imencode(".png", bgr_image)
    if not ok:
        raise RuntimeError("Failed to encode template PNG")
    encoded.tofile(str(destination))
    return destination
