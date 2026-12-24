"""Offline video replay harness for Auto Monster smart hunting perception + decisions.

Usage:
    python tests/replay_video.py tests/features/switch_hit/fixtures/monster/manual_kill_reference.mp4 [--out tests/out/hunt]
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

import cv2
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from rbx_manager.features.switch_hit.hunt import Action, HuntStateMachine  # noqa: E402
from rbx_manager.vision.monsters import (  # noqa: E402
    KillEvent,
    MonsterAppearanceDetector,
    MonsterDetector,
)
from rbx_manager.vision.obstacles import ObstacleMap  # noqa: E402


class FakeController:
    """No-op controller that records emitted hunt actions during pre-recorded video replay."""

    def __init__(self) -> None:
        self.recorded: list[tuple[float, Action]] = []

    def execute(self, t: float, actions: list[Action]) -> None:
        for act in actions:
            self.recorded.append((t, act))


@dataclass
class ReplayStep:
    t: float
    frame_idx: int
    state: str
    target: str
    actions: list[Action]
    kill: KillEvent | None
    num_cands: int


@dataclass
class ReplayResult:
    steps: list[ReplayStep] = field(default_factory=list)
    kills: list[KillEvent] = field(default_factory=list)
    controller: FakeController = field(default_factory=FakeController)


def _format_actions(actions: list[Action]) -> str:
    if not actions:
        return "none"
    parts: list[str] = []
    for a in actions:
        if a.kind == "move":
            parts.append(f"Move({'+'.join(a.keys)},{a.ms}ms,{a.reason})")
        elif a.kind == "rotate":
            parts.append(f"Rotate({a.dir},{a.ms}ms,{a.reason})")
        elif a.kind == "aim":
            parts.append(f"Aim({a.x},{a.y})")
        elif a.kind == "zoom":
            parts.append(f"Zoom({a.dir},{a.ms}ms)")
        elif a.kind == "hold":
            parts.append(f"Hold({a.reason})")
        else:
            parts.append(f"{a.kind}({a.reason})")
    return " + ".join(parts)


def replay_video(
    video_path: str | Path,
    *,
    out_dir: str | Path | None = None,
    stride: int = 3,
    verbose: bool = False,
) -> ReplayResult:
    """Run appearance detector + tracker + kill confirmer + HuntStateMachine over a video."""
    vpath = Path(video_path)
    if not vpath.is_file():
        raise FileNotFoundError(f"Video not found: {vpath}")

    cap = cv2.VideoCapture(str(vpath))
    if not cap.isOpened():
        raise RuntimeError(f"Failed to open video: {vpath}")

    fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
    if fps <= 1.0:
        fps = 30.0

    out_path: Path | None = Path(out_dir) if out_dir is not None else None
    if out_path is not None:
        out_path.mkdir(parents=True, exist_ok=True)

    sm = HuntStateMachine()
    ctrl = FakeController()
    result = ReplayResult(controller=ctrl)

    prev_img: Image.Image | None = None
    prev_state: str = ""
    last_saved_t: float = -10.0
    frame_idx = 0

    try:
        while True:
            ret, bgr = cap.read()
            if not ret:
                break
            if frame_idx % max(1, int(stride)) != 0:
                frame_idx += 1
                continue

            t = frame_idx / fps
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            img = Image.fromarray(rgb)
            w, h = img.size

            omap = ObstacleMap.build(img, avoid_landmarks=True)
            cam_moved = False
            if prev_img is not None:
                cam_moved = (
                    MonsterDetector.view_change_ratio(
                        prev_img, img, y_min_ratio=MonsterDetector.Y_MIN_BIRDSEYE
                    )
                    > MonsterDetector.MAX_GLOBAL_CHANGE
                )

            cands = MonsterAppearanceDetector.detect(
                img,
                prev_img=prev_img if not cam_moved else None,
                omap=omap,
                y_min_ratio=MonsterDetector.Y_MIN_BIRDSEYE,
                include_motion=False,
            )

            actions = sm.step(img, prev_img, cands, omap, cam_moved, now=t)
            ctrl.execute(t, actions)

            locked = sm.tracker.locked
            if locked is not None:
                hp_s = f" hp={locked.hp_fill:.2f}" if locked.hp_fill is not None else ""
                tgt_desc = f"#{sm.tracker.track_id}({locked.cx * w:.0f},{locked.cy * h:.0f}) d={locked.dist_norm:.2f}{hp_s}"
            else:
                tgt_desc = "-"

            kev = sm.last_kill_event
            if kev is not None:
                result.kills.append(kev)

            step = ReplayStep(
                t=t,
                frame_idx=frame_idx,
                state=sm.state,
                target=tgt_desc,
                actions=actions,
                kill=kev,
                num_cands=len(cands),
            )
            result.steps.append(step)

            if verbose:
                kill_txt = f"KILL#{sm.kills}({'+'.join(kev.cues)}, ttk={kev.ttk:.1f}s)" if kev else ""
                print(
                    f"t={t:5.2f}s | {sm.state:12s} | {tgt_desc:28s} | "
                    f"{_format_actions(actions):38s} | {kill_txt}"
                )

            if out_path is not None:
                should_save = (
                    sm.state != prev_state
                    or kev is not None
                    or (t - last_saved_t) >= 1.0
                )
                if should_save:
                    overlay = sm.render_debug(img)
                    tag = f"replay_t{t:05.2f}_{sm.state.lower()}"
                    if kev is not None:
                        tag += "_kill"
                    overlay.save(out_path / f"{tag}.png")
                    last_saved_t = t

            prev_state = sm.state
            prev_img = img
            frame_idx += 1
    finally:
        cap.release()

    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Replay Auto Monster HuntStateMachine over a gameplay video.")
    parser.add_argument("video", type=Path, help="Path to reference .mp4 video")
    parser.add_argument("--out", type=Path, default=None, help="Optional directory to write overlay PNGs")
    parser.add_argument("--stride", type=int, default=3, help="Process every Nth frame (default: 3)")
    args = parser.parse_args(argv)

    print(f"Replaying {args.video} (stride={args.stride})...")
    res = replay_video(args.video, out_dir=args.out, stride=args.stride, verbose=True)
    print(f"\nSummary: {len(res.steps)} steps, {len(res.kills)} kills detected:")
    for idx, k in enumerate(res.kills, 1):
        print(f"  Kill #{idx}: t={k.t:.2f}s cues={'+'.join(k.cues)} track=#{k.track_id} ttk={k.ttk:.2f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
