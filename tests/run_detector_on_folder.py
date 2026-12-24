"""Run ObstacleMap + LandmarkDetector over a folder of screenshots and save debug overlays.

Usage:
    python tests/run_detector_on_folder.py tests/unit/fixtures/nogo [--out tests/out]
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from rbx_manager.vision.obstacles import ObstacleMap, choose_safe_direction  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render No-Go Landmark debug overlays for a folder of images.")
    parser.add_argument("folder", type=Path, help="Input directory containing .jpg/.jpeg/.png screenshots")
    parser.add_argument(
        "--out",
        type=Path,
        default=REPO_ROOT / "tests" / "out",
        help="Output directory for overlay PNGs (default: tests/out)",
    )
    parser.add_argument(
        "--include-negatives",
        action="store_true",
        help="Also render neg_*.jpg synthetic negative fixtures",
    )
    args = parser.parse_args(argv)

    src_dir: Path = args.folder
    if not src_dir.is_dir():
        print(f"Error: folder not found: {src_dir}", file=sys.stderr)
        return 1

    out_dir: Path = args.out
    out_dir.mkdir(parents=True, exist_ok=True)

    exts = {".jpg", ".jpeg", ".png", ".bmp"}
    images = sorted(p for p in src_dir.iterdir() if p.is_file() and p.suffix.lower() in exts)
    if not args.include_negatives:
        images = [p for p in images if not p.name.startswith("neg_")]

    if not images:
        print(f"No images found in {src_dir}")
        return 0

    for img_path in images:
        img = Image.open(img_path).convert("RGB")
        t0 = time.perf_counter()
        omap = ObstacleMap.build(img)
        dt_ms = (time.perf_counter() - t0) * 1000.0

        # Show safe direction if trying to move toward the closest landmark (or straight W)
        if omap.landmark is not None:
            _keys, dux, duy, reason = choose_safe_direction(omap, omap.landmark.ux, omap.landmark.uy)
        else:
            _keys, dux, duy, reason = choose_safe_direction(omap, 0.0, -1.0)

        overlay = omap.render_debug(img, chosen_dir=(dux, duy))
        dst = out_dir / f"{img_path.stem}_overlay.png"
        overlay.save(dst)

        lm_desc = ", ".join(
            f"{lm.kind}({lm.confidence:.2f}, d={lm.dist_edge:.0f}, box={lm.keepout})"
            for lm in omap.landmarks
        ) or "none"
        print(
            f"{img_path.name:36s} | {dt_ms:5.1f} ms | landmarks=[{lm_desc}] "
            f"| blocked={sorted(omap.blocked_indices())} | safe={'+'.join(_keys)} ({reason or 'ok'}) -> {dst.name}"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
