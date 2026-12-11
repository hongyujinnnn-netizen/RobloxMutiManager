"""Visual navigation, monster motion tracking, obstacle/portal avoidance, and wall-stuck recovery.

Ported cleanly from Switchhit_core/switch_hit_bot.py for Windows PC Roblox Player.
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass

from PIL import Image

# 8-way compass directions (keys, unit_dx, unit_dy in screen coordinates where +y is down)
DIRECTIONS_8: tuple[tuple[tuple[str, ...], float, float], ...] = (
    (("W",), 0.0, -1.0),
    (("W", "D"), 0.7071, -0.7071),
    (("D",), 1.0, 0.0),
    (("S", "D"), 0.7071, 0.7071),
    (("S",), 0.0, 1.0),
    (("S", "A"), -0.7071, 0.7071),
    (("A",), -1.0, 0.0),
    (("W", "A"), -0.7071, -0.7071),
)


@dataclass(frozen=True)
class PortalInfo:
    """Detected glowing teleport portal / gate on the 160x90 visual obstacle grid."""

    gx: float
    gy: float
    bbox: tuple[int, int, int, int]
    arch_bbox: tuple[int, int, int, int]
    dist_edge: float
    ux: float
    uy: float
    cells: int


class ObstacleMap:
    """8-sector visual obstacle map around the player on a 160x90 grid.

    Detects arena perimeter, stuck hazards, and teleport portals so Auto Monster
    and Random Move stay on open walkable floor and steer cleanly away from:
      - Wooden fences & tree trunks (warm brown)
      - Dark green pine trees
      - Glowing neon-cyan ice crystals / spikes & solid deep-blue ice block walls
      - Large dark/slate perimeter brick walls & boulders (cluster >= 24 cells)
      - Fire braziers (orange/yellow flame)
      - Glowing cyan teleport portals / stone arch gates (hard keep-out zone)
    """

    GRID_W = 160
    GRID_H = 90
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
    }

    def __init__(
        self,
        grid: list[list[int]],
        scores: list[float],
        sector_types: list[set[str]],
        portals: list[PortalInfo] | None = None,
    ) -> None:
        self.grid = grid
        self.scores = scores
        self.sector_types = sector_types
        self.portals: list[PortalInfo] = list(portals) if portals else []
        self.portal: PortalInfo | None = self.portals[0] if self.portals else None
        self.portal_too_close: bool = (
            self.portal is not None and self.portal.dist_edge <= self.PORTAL_RETREAT_DIST
        )
        self.max_score = max(scores) if scores else 0.0
        self.too_close = self.max_score >= self.TOO_CLOSE_THRESHOLD or self.portal_too_close

    @classmethod
    def _detect_portals_from_bytes(cls, data: bytes) -> list[PortalInfo]:
        gw, gh = cls.GRID_W, cls.GRID_H
        x_min = int(gw * cls.X_MIN_RATIO)
        x_max = int(gw * cls.X_MAX_RATIO)
        y_min = cls.PORTAL_Y_MIN
        y_max = cls.PORTAL_Y_MAX

        cyan_mask = [[False] * gw for _ in range(gh)]
        core_mask = [[False] * gw for _ in range(gh)]
        for y in range(y_min, y_max):
            off = y * gw * 3
            cm = cyan_mask[y]
            km = core_mask[y]
            for x in range(x_min, x_max):
                if x < 42 and y < 11:
                    continue
                i = off + x * 3
                r, g, b = data[i], data[i + 1], data[i + 2]
                if (
                    b >= 236
                    and g >= 218
                    and (g - r) >= 22
                    and (b - r) >= 26
                    and (b - g) <= 28
                ):
                    cm[x] = True
                    if b >= 245 and g >= 232:
                        km[x] = True

        vis = [[False] * gw for _ in range(gh)]
        found: list[PortalInfo] = []
        cx_g, cy_g = gw * 0.50, gh * 0.50

        for y in range(y_min, y_max):
            for x in range(x_min, x_max):
                if not cyan_mask[y][x] or vis[y][x]:
                    continue
                stack = [(x, y)]
                vis[y][x] = True
                pts: list[tuple[int, int]] = []
                core_cnt = 0
                while stack:
                    px, py = stack.pop()
                    pts.append((px, py))
                    if core_mask[py][px]:
                        core_cnt += 1
                    for dy in (-1, 0, 1):
                        ny = py + dy
                        if ny < y_min or ny >= y_max:
                            continue
                        row_c = cyan_mask[ny]
                        row_v = vis[ny]
                        for dx in (-1, 0, 1):
                            nx = px + dx
                            if x_min <= nx < x_max and row_c[nx] and not row_v[nx]:
                                row_v[nx] = True
                                stack.append((nx, ny))

                cnt = len(pts)
                if cnt < 14:
                    continue
                xs = [p[0] for p in pts]
                ys = [p[1] for p in pts]
                x1, x2, y1, y2 = min(xs), max(xs), min(ys), max(ys)
                bw = x2 - x1 + 1
                bh = y2 - y1 + 1
                fill = cnt / float(bw * bh)
                core_ratio = core_cnt / float(cnt)

                if bh < 6 or fill < 0.46 or core_ratio < 0.72 or bh < bw * 0.68:
                    continue

                pad_side = max(4, min(8, bw + 1))
                pad_top = max(3, min(6, max(3, bh // 2)))
                l_arch = l_tot = r_arch = r_tot = t_arch = t_tot = 0
                l_stone = r_stone = t_stone = 0
                fire_cnt = 0
                tusk_cnt = 0

                sy1 = max(y_min, y1 - pad_top)
                sy2 = min(y_max, y2 + 5)
                sx1 = max(x_min, x1 - pad_side - 4)
                sx2 = min(x_max, x2 + pad_side + 5)
                for ny in range(sy1, sy2):
                    off = ny * gw * 3
                    for nx in range(sx1, sx2):
                        if cyan_mask[ny][nx]:
                            continue
                        i = off + nx * 3
                        r, g, b = data[i], data[i + 1], data[i + 2]
                        if r >= 170 and g <= 80 and b <= 80:
                            continue
                        is_stone = (
                            r <= 122
                            and g <= 134
                            and b <= 185
                            and (r + g + b) <= 425
                            and g >= r - 8
                        )
                        is_tusk = (
                            115 <= r <= 238
                            and 105 <= g <= 228
                            and 75 <= b <= 185
                            and (r - b) >= 18
                            and abs(r - g) <= 28
                        )
                        is_fire = r >= 185 and g >= 85 and b <= 125 and (r - b) >= 70
                        if is_fire:
                            fire_cnt += 1
                        if is_tusk:
                            tusk_cnt += 1

                        is_frame = is_stone or is_tusk
                        if y1 <= ny <= y2:
                            if x1 - pad_side <= nx < x1:
                                l_tot += 1
                                if is_frame:
                                    l_arch += 1
                                if is_stone:
                                    l_stone += 1
                            elif x2 < nx <= x2 + pad_side:
                                r_tot += 1
                                if is_frame:
                                    r_arch += 1
                                if is_stone:
                                    r_stone += 1
                        elif y1 - pad_top <= ny < y1 and x1 - 2 <= nx <= x2 + 2:
                            t_tot += 1
                            if is_frame:
                                t_arch += 1
                            if is_stone:
                                t_stone += 1

                l_r = l_arch / max(1, l_tot)
                r_r = r_arch / max(1, r_tot)
                t_r = t_arch / max(1, t_tot)
                ring_tot = max(1, l_tot + r_tot + t_tot)
                ring_r = (l_arch + r_arch + t_arch) / ring_tot
                stone_r = (l_stone + r_stone + t_stone) / ring_tot
                framed_sides = int(l_r >= 0.30) + int(r_r >= 0.30) + int(t_r >= 0.30)

                is_portal = (
                    framed_sides >= 2
                    and ring_r >= 0.42
                    and stone_r >= 0.28
                    and (bh >= bw * 0.90 or fire_cnt >= 1 or tusk_cnt >= 8)
                ) or (
                    cnt >= 55
                    and bh >= 11
                    and bh >= bw * 0.85
                    and stone_r >= 0.30
                    and framed_sides >= 1
                )
                if not is_portal:
                    continue

                mx = sum(xs) / float(cnt)
                my = sum(ys) / float(cnt)
                arch_pad_x = max(5, int(round(bw * 0.75)))
                arch_pad_top = max(4, int(round(bh * 0.30)))
                arch_pad_bot = max(3, int(round(bh * 0.20)))
                ax1 = max(x_min, x1 - arch_pad_x)
                ax2 = min(x_max - 1, x2 + arch_pad_x)
                ay1 = max(y_min, y1 - arch_pad_top)
                ay2 = min(y_max - 1, y2 + arch_pad_bot)

                clx = min(max(cx_g, ax1), ax2)
                cly = min(max(cy_g, ay1), ay2)
                dist_edge = math.hypot(clx - cx_g, cly - cy_g)

                pdx = mx - cx_g
                pdy = my - cy_g
                pmag = math.hypot(pdx, pdy)
                if pmag > 1e-6:
                    pux, puy = pdx / pmag, pdy / pmag
                else:
                    pux, puy = 0.0, -1.0

                found.append(
                    PortalInfo(
                        gx=mx,
                        gy=my,
                        bbox=(x1, y1, x2, y2),
                        arch_bbox=(ax1, ay1, ax2, ay2),
                        dist_edge=dist_edge,
                        ux=pux,
                        uy=puy,
                        cells=cnt,
                    )
                )

        found.sort(key=lambda item: item.dist_edge)
        return found

    @classmethod
    def detect_portals(cls, img: Image.Image) -> list[PortalInfo]:
        rgb = img.convert("RGB") if img.mode != "RGB" else img
        nearest = getattr(Image, "Resampling", Image).NEAREST
        data = rgb.resize((cls.GRID_W, cls.GRID_H), nearest).tobytes()
        return cls._detect_portals_from_bytes(data)

    @classmethod
    def build(cls, img: Image.Image) -> ObstacleMap:
        gw, gh = cls.GRID_W, cls.GRID_H
        rgb = img.convert("RGB") if img.mode != "RGB" else img
        nearest = getattr(Image, "Resampling", Image).NEAREST
        data = rgb.resize((gw, gh), nearest).tobytes()

        x_min, x_max = int(gw * cls.X_MIN_RATIO), int(gw * cls.X_MAX_RATIO)
        y_min, y_max = int(gh * cls.Y_MIN_RATIO), int(gh * cls.Y_MAX_RATIO)
        obs = [[0] * gw for _ in range(gh)]

        for y in range(y_min, y_max):
            off = y * gw * 3
            row = obs[y]
            for x in range(x_min, x_max):
                i = off + x * 3
                r, g, b = data[i], data[i + 1], data[i + 2]
                if r >= 170 and g <= 75 and b <= 75:
                    continue
                if r >= 195 and g >= 95 and b <= 115 and (r - b) >= 95:
                    row[x] = 5
                elif g >= r + 8 and g >= b - 4 and r <= 85 and g <= 115 and b <= 95:
                    row[x] = 2
                elif r >= g + 6 and r >= b + 8 and 55 <= r <= 175 and g <= 145 and b <= 120:
                    row[x] = 1
                elif (
                    (b >= 195 and r <= 128 and (b - r) >= 110 and g <= 215)
                    or (b >= 242 and g >= 232 and (g - r) >= 34 and (b - r) >= 40)
                ):
                    row[x] = 3
                elif r <= 102 and g <= 120 and (r + g + b) <= 395 and b <= 185:
                    row[x] = 4

        vis = [[False] * gw for _ in range(gh)]
        for y in range(y_min, y_max):
            for x in range(x_min, x_max):
                if obs[y][x] != 4 or vis[y][x]:
                    continue
                stack = [(x, y)]
                vis[y][x] = True
                pts = []
                while stack:
                    px, py = stack.pop()
                    pts.append((px, py))
                    for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                        nx, ny = px + dx, py + dy
                        if (
                            x_min <= nx < x_max
                            and y_min <= ny < y_max
                            and obs[ny][nx] == 4
                            and not vis[ny][nx]
                        ):
                            vis[ny][nx] = True
                            stack.append((nx, ny))
                if len(pts) < 24:
                    for px, py in pts:
                        obs[py][px] = 0

        portals = cls._detect_portals_from_bytes(data)
        for p in portals:
            ax1, ay1, ax2, ay2 = p.arch_bbox
            for py in range(max(0, ay1), min(gh, ay2 + 1)):
                row = obs[py]
                for px in range(max(0, ax1), min(gw, ax2 + 1)):
                    row[px] = 6

        cx, cy = gw * 0.50, gh * 0.50
        sector_val = [0.0] * 8
        sector_tot = [0] * 8
        sector_types: list[set[str]] = [set() for _ in range(8)]

        for y in range(y_min, y_max):
            row = obs[y]
            dy = y - cy
            for x in range(x_min, x_max):
                dx = x - cx
                dist = math.hypot(dx, dy)
                if dist < 6.5 or dist > 28.0:
                    continue
                ang = math.atan2(dy, dx)
                idx = int(round((ang + math.pi / 2.0) / (math.pi / 4.0))) % 8
                sector_tot[idx] += 1
                t = row[x]
                if t > 0:
                    w_close = 1.6 if dist <= 18.0 else 1.0
                    w_type = 3.5 if t == 6 else (2.8 if t in (1, 5) else 1.0)
                    sector_val[idx] += w_close * w_type
                    sector_types[idx].add(cls.TYPE_NAMES[t])

        scores = [sector_val[k] / max(1, sector_tot[k]) for k in range(8)]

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

        return cls(obs, scores, sector_types, portals=portals)

    @staticmethod
    def direction_index(dx: float, dy: float) -> int:
        ang = math.atan2(dy, dx)
        return int(round((ang + math.pi / 2.0) / (math.pi / 4.0))) % 8

    def moves_toward_portal(self, dx: float, dy: float) -> bool:
        if not self.portals:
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
        return False

    def is_near_portal(self, gx: float, gy: float, pad: float = 10.0) -> bool:
        for p in self.portals:
            ax1, ay1, ax2, ay2 = p.arch_bbox
            if (ax1 - pad) <= gx <= (ax2 + pad) and (ay1 - pad) <= gy <= (ay2 + pad):
                return True
        return False

    def portal_blocked_indices(self) -> set[int]:
        if not self.portals:
            return set()
        return {
            k for k, (_, ux, uy) in enumerate(DIRECTIONS_8) if self.moves_toward_portal(ux, uy)
        }

    def blocked_indices(self, threshold: float | None = None) -> set[int]:
        thr = self.BLOCK_THRESHOLD if threshold is None else threshold
        blocked = {k for k, sc in enumerate(self.scores) if sc >= thr}
        if self.portals:
            blocked |= self.portal_blocked_indices()
        return blocked

    def best_safe_direction(self) -> tuple[int, tuple[str, ...], float, float]:
        def _cost(k: int) -> float:
            cost = self.scores[k] + 0.35 * (self.scores[(k - 1) % 8] + self.scores[(k + 1) % 8])
            if self.portals:
                _, ux, uy = DIRECTIONS_8[k]
                for p in self.portals:
                    if p.dist_edge > self.PORTAL_NO_APPROACH_DIST:
                        continue
                    dot = ux * p.ux + uy * p.uy
                    if dot > 0.0:
                        cost += 4.0 + 3.0 * dot
                    else:
                        cost += 0.6 * dot
            return cost

        best_k = min(range(8), key=_cost)
        keys, ux, uy = DIRECTIONS_8[best_k]
        return best_k, keys, ux, uy

    def danger_labels(self) -> str:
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
        if self.moves_toward_portal(dx, dy):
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
                    cell_t = self.grid[gy][gx]
                    break
            if cell_t == 6:
                return True
            if cell_t > 0:
                total_hits += 1
                if cell_t in (1, 2, 5):
                    barrier_hits += 1
                if barrier_hits >= 2 or total_hits >= 4:
                    return True

        sec = self.direction_index(dx, dy)
        return self.scores[sec] >= 0.65 and dist > 12.0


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
        rgb = img.convert("RGB") if img.mode != "RGB" else img
        resample = getattr(Image, "Resampling", Image).BILINEAR
        return rgb.resize((cls.GRID_W, cls.GRID_H), resample).tobytes()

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
        gw, gh = cls.GRID_W, cls.GRID_H
        x_min, x_max = int(gw * cls.X_MIN_RATIO), int(gw * cls.X_MAX_RATIO)
        y_min_r = cls.Y_MIN_BIRDSEYE if y_min_ratio is None else y_min_ratio
        y_min, y_max = int(gh * y_min_r), int(gh * cls.Y_MAX_RATIO)
        cx_g, cy_g = gw * 0.50, gh * 0.50
        excl_r2 = cls.PLAYER_EXCLUDE_R**2
        thr = cls.VIEW_DIFF_THRESHOLD
        changed = 0
        total = 0
        for y in range(y_min, y_max):
            off = y * gw * 3
            dy = y - cy_g
            dy2 = dy * dy
            for x in range(x_min, x_max):
                dx = x - cx_g
                if (dx * dx + dy2) < excl_r2:
                    continue
                total += 1
                i = off + x * 3
                if (
                    abs(ab[i] - bb[i])
                    + abs(ab[i + 1] - bb[i + 1])
                    + abs(ab[i + 2] - bb[i + 2])
                ) >= thr:
                    changed += 1
        return changed / max(1, total)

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

        omap = ObstacleMap.build(img_b)
        close_hazard: tuple[float, float, str] | None = None
        if blobs:
            blobs.sort(key=lambda item: item[0])
            for dist_norm, dx_norm, dy_norm, cnt, (sx, sy), mx, my in blobs:
                if omap.is_near_portal(mx, my) or omap.moves_toward_portal(dx_norm, dy_norm):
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


def vector_to_wasd(dx: float, dy: float) -> tuple[tuple[str, ...], float, float]:
    """Convert screen-space direction vector (dx, dy) into 8-way WASD keys and unit vector."""
    if dx == 0.0 and dy == 0.0:
        return ("W",), 0.0, -1.0
    keys: list[str] = []
    adx, ady = abs(dx), abs(dy)
    tan_22_5 = 0.4142
    if dy < 0 and ady > tan_22_5 * adx:
        keys.append("W")
    elif dy > 0 and ady > tan_22_5 * adx:
        keys.append("S")
    if dx < 0 and adx > tan_22_5 * ady:
        keys.append("A")
    elif dx > 0 and adx > tan_22_5 * ady:
        keys.append("D")
    if not keys:
        keys.append("D" if dx >= 0 else "A")
    key_tuple = tuple(keys)
    for d_keys, ux, uy in DIRECTIONS_8:
        if d_keys == key_tuple:
            return d_keys, ux, uy
    mag = math.hypot(dx, dy) or 1.0
    return key_tuple, dx / mag, dy / mag


def pick_patrol_step(
    est_x: float,
    est_y: float,
    base_step_ms: int,
    last_dir_idx: int | None,
    blocked_dirs: set[int] | None = None,
) -> tuple[int, tuple[str, ...], float, float, int]:
    """Pick a smooth tethered 8-way patrol step avoiding blocked directions."""
    blocked = blocked_dirs or set()
    open_dirs = [i for i in range(len(DIRECTIONS_8)) if i not in blocked]
    if not open_dirs:
        open_dirs = list(range(len(DIRECTIONS_8)))

    max_radius = max(700.0, base_step_ms * 3.0)
    dist = math.hypot(est_x, est_y)
    if dist > max_radius:
        angle = math.atan2(-est_y, -est_x) + random.uniform(-0.75, 0.75)
        hx, hy = math.cos(angle), math.sin(angle)
        dir_idx = max(open_dirs, key=lambda i: DIRECTIONS_8[i][1] * hx + DIRECTIONS_8[i][2] * hy)
        keys, ux, uy = DIRECTIONS_8[dir_idx]
    else:
        candidates = list(open_dirs)
        if last_dir_idx is not None and len(candidates) > 1:
            opp = (last_dir_idx + 4) % len(DIRECTIONS_8)
            if opp in candidates:
                candidates.remove(opp)
        dir_idx = random.choice(candidates)
        keys, ux, uy = DIRECTIONS_8[dir_idx]

    dur_ms = int(round(base_step_ms * random.uniform(0.75, 1.25)))
    dur_ms = max(120, min(2000, dur_ms))
    return dir_idx, keys, ux, uy, dur_ms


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
        cur_bytes = MonsterDetector._downsample_bytes(img)
        if self._anchor_bytes is None:
            self._anchor_bytes = cur_bytes
            self.view_stuck_since = t
            return 0.0
        return MonsterDetector.view_change_ratio_bytes(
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
        b1 = MonsterDetector._downsample_bytes(img1)
        b2 = MonsterDetector._downsample_bytes(img2)
        if self._anchor_bytes is None:
            self._anchor_bytes = b2
            self.view_stuck_since = t
            return 0.0, 0.0
        c1 = MonsterDetector.view_change_ratio_bytes(self._anchor_bytes, b1, y_min_ratio=y_min_ratio)
        c2 = MonsterDetector.view_change_ratio_bytes(self._anchor_bytes, b2, y_min_ratio=y_min_ratio)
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
        self._anchor_bytes = MonsterDetector._downsample_bytes(post_img) if post_img is not None else None

    def finish_escape(self, post_img: Image.Image | None = None, now: float | None = None) -> None:
        t = time.monotonic() if now is None else float(now)
        self.view_stuck_since = t
        self.walk_stuck_since = t
        self.failed_walk_streak = 0
        self.occluded_since = None
        self.cam_unsettled_since = None
        self._anchor_bytes = MonsterDetector._downsample_bytes(post_img) if post_img is not None else None
        self.consecutive_escapes += 1
