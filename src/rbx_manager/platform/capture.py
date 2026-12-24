"""Fast thread-safe Windows screen capture built on mss."""

from __future__ import annotations

import mss
import numpy as np
from PIL import Image, ImageGrab

from rbx_manager.models import Rect, ScanTarget
from rbx_manager.platform.window_manager import (
    find_roblox_window,
    get_primary_screen_rect,
    get_virtual_screen_rect,
)


def clamp_rect(rect: Rect, bounds: Rect) -> Rect:
    """Clamp rect so it stays safely inside bounds."""
    left = max(rect.x, bounds.x)
    top = max(rect.y, bounds.y)
    right = min(rect.right, bounds.right)
    bottom = min(rect.bottom, bounds.bottom)
    return Rect(x=left, y=top, width=max(0, right - left), height=max(0, bottom - top))


def resolve_scan_rect(target: ScanTarget) -> tuple[Rect | None, str]:
    """Determine active screen rectangle for the chosen ScanTarget."""
    if target == ScanTarget.ROBLOX_WINDOW:
        info = find_roblox_window()
        if not info:
            return None, "Roblox window not found"
        if info.is_minimized or not info.client_rect.is_valid():
            return None, "Roblox window is minimized"
        virtual = get_virtual_screen_rect()
        clamped = clamp_rect(info.client_rect, virtual)
        if not clamped.is_valid():
            return None, "Roblox window is off-screen"
        return clamped, f"Roblox ({clamped.width}x{clamped.height})"

    if target == ScanTarget.ALL_MONITORS:
        rect = get_virtual_screen_rect()
        return rect, f"All Monitors ({rect.width}x{rect.height})"

    rect = get_primary_screen_rect()
    return rect, f"Primary Screen ({rect.width}x{rect.height})"


def capture_region_bgr(rect: Rect, sct: mss.mss | None = None) -> np.ndarray | None:
    """Capture a screen rectangle and return an OpenCV BGR uint8 numpy array.

    Note: mss instances are thread-local on Windows; pass a per-thread sct
    inside worker loops or leave None for one-shot captures.
    """
    if not rect.is_valid():
        return None
    virtual = get_virtual_screen_rect()
    safe = clamp_rect(rect, virtual)
    if not safe.is_valid():
        return None

    monitor = {
        "left": safe.x,
        "top": safe.y,
        "width": safe.width,
        "height": safe.height,
    }

    try:
        if sct is not None:
            raw = sct.grab(monitor)
            # mss returns BGRA; drop alpha channel and ensure contiguous BGR array
            return np.ascontiguousarray(np.asarray(raw)[:, :, :3])

        with mss.mss() as local_sct:
            raw = local_sct.grab(monitor)
            return np.ascontiguousarray(np.asarray(raw)[:, :, :3])
    except Exception:
        # Fallback to Pillow ImageGrab if GDI BitBlt raises a transient Access Denied error
        try:
            bbox = (safe.x, safe.y, safe.right, safe.bottom)
            pil_shot = ImageGrab.grab(bbox=bbox, all_screens=True).convert("RGB")
            rgb = np.asarray(pil_shot, dtype=np.uint8)
            return np.ascontiguousarray(rgb[:, :, ::-1])
        except Exception:
            return None


def capture_region_pil(rect: Rect) -> Image.Image | None:
    """Capture a screen rectangle as an RGB PIL Image."""
    bgr = capture_region_bgr(rect)
    if bgr is None:
        return None
    rgb = bgr[:, :, ::-1]
    return Image.fromarray(rgb)


def bgr_to_pil(bgr: np.ndarray) -> Image.Image:
    """Convert OpenCV BGR array to RGB PIL Image."""
    return Image.fromarray(bgr[:, :, ::-1])
