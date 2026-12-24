"""Generate negative test fixtures by replacing each labeled landmark region
with the median snow/floor color sampled from the lower walkable area of the frame.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from PIL import Image

FIXTURE_DIR = Path(__file__).resolve().parent / "unit" / "fixtures" / "nogo"
LABELS_PATH = FIXTURE_DIR / "labels.json"


def _sample_floor_color(arr: np.ndarray) -> tuple[int, int, int]:
    """Return median RGB of walkable snow/floor pixels in the lower half."""
    h, w, _ = arr.shape
    patch = arr[int(h * 0.58) : int(h * 0.80), int(w * 0.20) : int(w * 0.80)]
    r = patch[:, :, 0].astype(np.int16)
    g = patch[:, :, 1].astype(np.int16)
    b = patch[:, :, 2].astype(np.int16)
    # Prefer bright snow/light floor pixels (exclude red annotations and dark rocks)
    snow = (r >= 175) & (g >= 185) & (b >= 200) & (np.abs(b - r) <= 50)
    if np.count_nonzero(snow) >= 200:
        med = np.median(patch[snow], axis=0)
    else:
        med = np.median(patch.reshape(-1, 3), axis=0)
    return int(med[0]), int(med[1]), int(med[2])


def generate_negatives() -> list[Path]:
    labels = json.loads(LABELS_PATH.read_text(encoding="utf-8"))
    created: list[Path] = []
    for filename, meta in sorted(labels.items()):
        src = FIXTURE_DIR / filename
        if not src.exists():
            continue
        im = Image.open(src).convert("RGB")
        arr = np.asarray(im).copy()
        h, w, _ = arr.shape
        x1, y1, x2, y2 = meta["mask_px"]
        x1 = max(0, min(w - 1, int(x1)))
        y1 = max(0, min(h - 1, int(y1)))
        x2 = max(x1 + 1, min(w, int(x2)))
        y2 = max(y1 + 1, min(h, int(y2)))

        fill = _sample_floor_color(arr)
        arr[y1:y2, x1:x2] = fill

        prefix = filename.split("_", 1)[0]
        dst = FIXTURE_DIR / f"neg_{prefix}.jpg"
        Image.fromarray(arr).save(dst, quality=92)
        created.append(dst)
    return created


if __name__ == "__main__":
    paths = generate_negatives()
    for p in paths:
        print(f"Generated {p.relative_to(Path(__file__).resolve().parent.parent)}")
