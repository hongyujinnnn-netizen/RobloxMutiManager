"""Generic no-go landmark contracts, pack registry, and spatial memory."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Callable

import numpy as np
from PIL import Image

from .._common import (
    BRAZIER_MIN_DIST,
    CELLS_PER_MS,
    DIRECTIONS_8,
    LANDMARK_KIND_LABELS,
    LANDMARK_NO_APPROACH_DIST,
    LANDMARK_RETREAT_DIST,
    MEMORY_TTL_SEC,
    YAW_DEG_PER_MS,
    PortalInfo,
    _GRID_H,
    _GRID_W,
    _HUD_MASK,
    _bbox_gap,
    _bbox_iou,
    _bbox_union,
    _clamp_bbox,
    detect_portals_from_array,
)

LandmarkPackFn = Callable[
    [np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, list[PortalInfo] | None],
    list["Landmark"],
]


@dataclass(frozen=True)
class Landmark:
    """Detected world no-go landmark on the 160x90 visual navigation grid."""

    kind: str  # "brazier_stairs" | "exchange_station" | "portal_arch" | "brazier"
    bbox: tuple[int, int, int, int]
    keepout: tuple[int, int, int, int]
    gx: float
    gy: float
    dist_edge: float
    ux: float
    uy: float
    confidence: float


def _make_landmark(
    kind: str,
    bbox: tuple[int, int, int, int],
    keepout: tuple[int, int, int, int],
    confidence: float,
) -> Landmark:
    cx_g, cy_g = _GRID_W * 0.50, _GRID_H * 0.50
    bx1, by1, bx2, by2 = _clamp_bbox(*bbox)
    kx1, ky1, kx2, ky2 = _clamp_bbox(*keepout)
    gx = (kx1 + kx2) * 0.5
    gy = (ky1 + ky2) * 0.5
    clx = min(max(cx_g, kx1), kx2)
    cly = min(max(cy_g, ky1), ky2)
    dist_edge = math.hypot(clx - cx_g, cly - cy_g)
    dx, dy = gx - cx_g, gy - cy_g
    mag = math.hypot(dx, dy)
    if mag > 1e-6:
        ux, uy = dx / mag, dy / mag
    else:
        ux, uy = 0.0, -1.0
    return Landmark(
        kind=kind,
        bbox=(bx1, by1, bx2, by2),
        keepout=(kx1, ky1, kx2, ky2),
        gx=gx,
        gy=gy,
        dist_edge=dist_edge,
        ux=ux,
        uy=uy,
        confidence=max(0.0, min(1.0, float(confidence))),
    )


class LandmarkDetector:
    """Generic pure-image detector dispatching registered landmark packs on a 160x90 grid."""

    GRID_W = _GRID_W
    GRID_H = _GRID_H

    _packs: dict[str, LandmarkPackFn] = {}
    _kind_priorities: dict[str, int] = {}

    @classmethod
    def register_pack(
        cls,
        name: str,
        detector_fn: LandmarkPackFn,
        *,
        labels: dict[str, str] | None = None,
        priorities: dict[str, int] | None = None,
    ) -> None:
        """Register a named landmark detector pack and its kind metadata."""
        cls._packs[str(name)] = detector_fn
        if labels:
            LANDMARK_KIND_LABELS.update(labels)
        if priorities:
            cls._kind_priorities.update(priorities)

    @classmethod
    def unregister_pack(cls, name: str) -> None:
        """Remove a previously registered landmark pack."""
        cls._packs.pop(str(name), None)

    @classmethod
    def _merge_landmarks(cls, landmarks: list[Landmark]) -> list[Landmark]:
        if len(landmarks) <= 1:
            return sorted(landmarks, key=lambda lm: lm.dist_edge)

        priority = cls._kind_priorities
        ordered = sorted(
            landmarks,
            key=lambda lm: (priority.get(lm.kind, 0), lm.confidence, -lm.dist_edge),
            reverse=True,
        )
        merged: list[Landmark] = []
        for lm in ordered:
            did_merge = False
            lm_prio = priority.get(lm.kind, 0)
            for idx, existing in enumerate(merged):
                ex_prio = priority.get(existing.kind, 0)
                iou = _bbox_iou(existing.keepout, lm.keepout)
                # Absorb lower-priority sub-landmarks (e.g. a single marker) inside composite landmarks
                sub_inside = (
                    lm_prio <= 1
                    and ex_prio > lm_prio
                    and _bbox_gap(existing.keepout, lm.bbox) <= 4.0
                )
                same_kind_close = (
                    lm.kind == existing.kind and iou > 0.15
                )
                if iou > 0.30 or sub_inside or same_kind_close:
                    new_keep = _bbox_union(existing.keepout, lm.keepout)
                    new_bbox = _bbox_union(existing.bbox, lm.bbox)
                    new_conf = max(existing.confidence, lm.confidence)
                    merged[idx] = _make_landmark(existing.kind, new_bbox, new_keep, new_conf)
                    did_merge = True
                    break
            if not did_merge:
                merged.append(lm)

        merged.sort(key=lambda lm: lm.dist_edge)
        return merged

    @classmethod
    def detect_from_array(
        cls,
        arr: np.ndarray,
        portals: list[PortalInfo] | None = None,
    ) -> list[Landmark]:
        """Run all registered landmark packs on a (90, 160, 3) uint8 RGB array."""
        r = arr[:, :, 0].astype(np.int16)
        g = arr[:, :, 1].astype(np.int16)
        b = arr[:, :, 2].astype(np.int16)
        red_annot = (r >= 170) & (g <= 75) & (b <= 75)
        valid = (~_HUD_MASK) & (~red_annot)

        found: list[Landmark] = []
        for pack_fn in list(cls._packs.values()):
            found.extend(pack_fn(arr, r, g, b, valid, portals))
        return cls._merge_landmarks(found)

    @classmethod
    def detect(cls, img: Image.Image) -> list[Landmark]:
        rgb = img.convert("RGB") if img.mode != "RGB" else img
        nearest = getattr(Image, "Resampling", Image).NEAREST
        small = rgb.resize((cls.GRID_W, cls.GRID_H), nearest)
        arr = np.asarray(small, dtype=np.uint8)
        portals = detect_portals_from_array(arr)
        return cls.detect_from_array(arr, portals=portals)


@dataclass
class _MemoryEntry:
    kind: str
    bearing_rad: float
    dist_edge: float
    seen_at: float


class NoGoMemory:
    """Short-term spatial memory of no-go landmarks across camera rotations and steps."""

    def __init__(self, ttl_sec: float = MEMORY_TTL_SEC) -> None:
        self.ttl_sec = max(0.5, float(ttl_sec))
        self._entries: list[_MemoryEntry] = []

    @staticmethod
    def _wrap_angle(rad: float) -> float:
        return math.atan2(math.sin(rad), math.cos(rad))

    @staticmethod
    def _angle_diff(a: float, b: float) -> float:
        return abs(math.atan2(math.sin(a - b), math.cos(a - b)))

    def clear(self) -> None:
        self._entries.clear()

    def active(self, now: float | None = None) -> list[_MemoryEntry]:
        t = time.monotonic() if now is None else float(now)
        self._entries = [e for e in self._entries if (t - e.seen_at) <= self.ttl_sec]
        return list(self._entries)

    def update(self, landmarks: list[Landmark], now: float | None = None) -> None:
        t = time.monotonic() if now is None else float(now)
        self.active(now=t)

        matched_existing: set[int] = set()
        for lm in landmarks:
            bearing = math.atan2(lm.uy, lm.ux)
            best_idx = -1
            best_da = 0.65  # ~37 degrees
            for idx, entry in enumerate(self._entries):
                da = self._angle_diff(entry.bearing_rad, bearing)
                if entry.kind == lm.kind and da < best_da:
                    best_da = da
                    best_idx = idx
            if best_idx >= 0:
                self._entries[best_idx] = _MemoryEntry(
                    kind=lm.kind,
                    bearing_rad=bearing,
                    dist_edge=lm.dist_edge,
                    seen_at=t,
                )
                matched_existing.add(best_idx)
            else:
                self._entries.append(
                    _MemoryEntry(
                        kind=lm.kind,
                        bearing_rad=bearing,
                        dist_edge=lm.dist_edge,
                        seen_at=t,
                    )
                )
                matched_existing.add(len(self._entries) - 1)

        # Drop entries squarely in the forward center view that were re-observed as absent
        kept: list[_MemoryEntry] = []
        for idx, entry in enumerate(self._entries):
            if idx not in matched_existing:
                forward_da = self._angle_diff(entry.bearing_rad, -math.pi * 0.5)
                if forward_da <= 0.55 and entry.dist_edge <= 24.0 and (t - entry.seen_at) >= 1.2:
                    continue
            kept.append(entry)
        self._entries = kept

    def on_camera_rotate(self, direction: str, duration_ms: int) -> None:
        """Shift stored landmark bearings opposite to camera yaw rotation."""
        if not self._entries or duration_ms <= 0:
            return
        yaw_rad = math.radians(YAW_DEG_PER_MS * float(duration_ms))
        # Rotating camera right shifts world landmarks left (more negative angle from -pi/2 -> -pi)
        delta = -yaw_rad if str(direction).lower() == "right" else yaw_rad
        for entry in self._entries:
            entry.bearing_rad = self._wrap_angle(entry.bearing_rad + delta)

    def on_move(self, ux: float, uy: float, dur_ms: int) -> None:
        """Approximate dead-reckoning update of distance to remembered landmarks."""
        if not self._entries or dur_ms <= 0:
            return
        step_cells = float(dur_ms) * CELLS_PER_MS
        for entry in self._entries:
            ex = math.cos(entry.bearing_rad)
            ey = math.sin(entry.bearing_rad)
            proj = ux * ex + uy * ey
            entry.dist_edge = max(0.0, entry.dist_edge - proj * step_cells)

    def blocked_dirs(
        self,
        now: float | None = None,
        safe_distance: float = LANDMARK_NO_APPROACH_DIST,
    ) -> set[int]:
        entries = self.active(now=now)
        if not entries:
            return set()
        blocked: set[int] = set()
        for entry in entries:
            max_dist = min(safe_distance, 26.0) if entry.kind == "brazier" else safe_distance
            if entry.dist_edge > max_dist:
                continue
            ex = math.cos(entry.bearing_rad)
            ey = math.sin(entry.bearing_rad)
            retreat_d = BRAZIER_MIN_DIST if entry.kind == "brazier" else LANDMARK_RETREAT_DIST
            dot_thr = 0.08 if entry.dist_edge <= retreat_d else 0.22
            for k, (_, ux, uy) in enumerate(DIRECTIONS_8):
                if (ux * ex + uy * ey) > dot_thr:
                    blocked.add(k)
        return blocked
