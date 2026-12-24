"""Build a lightweight hot-patch zip (~150 KB) and update_manifest.json for GitHub Releases.

Usage:
    python scripts/build_patch.py [--out dist] [--tag v1.1.0] [--changelog "..."] [--exe dist/RobloxMultiManager.exe]
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parent.parent
for _p in (str(ROOT / "src"), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from rbx_manager.app.version import APP_VERSION, GITHUB_REPO, RUNTIME_VERSION  # noqa: E402

TOP_LEVEL_PY = (
    "main.py",
    "ui.py",
    "theme.py",
    "theme_xmas.py",
    "farm_controller.py",
    "farm_view.py",
)

ALLOWED_ASSET_EXTS = {".png", ".ico", ".json", ".txt"}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def collect_patch_files(project_root: Path = ROOT) -> list[tuple[Path, str]]:
    """Return sorted list of (absolute_path, archive_rel_posix_path) for the Python hot-patch."""
    files: list[tuple[Path, str]] = []
    for fname in TOP_LEVEL_PY:
        p = project_root / fname
        if p.is_file():
            files.append((p, fname))

    core_dir = project_root / "core"
    if core_dir.is_dir():
        for py in sorted(core_dir.glob("*.py")):
            files.append((py, f"core/{py.name}"))

    pkg_dir = project_root / "src" / "rbx_manager"
    if pkg_dir.is_dir():
        src_root = project_root / "src"
        for py in sorted(pkg_dir.rglob("*.py")):
            if "__pycache__" in py.parts:
                continue
            files.append((py, py.relative_to(src_root).as_posix()))

    assets_dir = project_root / "assets"
    if assets_dir.is_dir():
        for asset in sorted(assets_dir.iterdir()):
            if asset.is_file() and asset.suffix.lower() in ALLOWED_ASSET_EXTS:
                files.append((asset, f"assets/{asset.name}"))

    return files


def build_patch_and_manifest(
    out_dir: Path,
    *,
    project_root: Path = ROOT,
    app_version: str = APP_VERSION,
    min_runtime_version: str = RUNTIME_VERSION,
    repo: str = GITHUB_REPO,
    tag: str | None = None,
    changelog: str = "",
    exe_path: Path | None = None,
) -> tuple[Path, Path, dict]:
    """Create app_patch_<version>.zip and update_manifest.json in `out_dir`."""
    clean_ver = app_version.strip().lstrip("vV")
    clean_rt = min_runtime_version.strip().lstrip("vV")
    release_tag = tag or f"v{clean_ver}"

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    zip_name = f"app_patch_{clean_ver}.zip"
    zip_path = out_dir / zip_name

    files = collect_patch_files(project_root)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for abs_path, rel_name in files:
            zf.write(abs_path, arcname=rel_name)

    patch_sha256 = _sha256_file(zip_path)
    patch_size = zip_path.stat().st_size

    base_dl = f"https://github.com/{repo}/releases/download/{release_tag}"
    manifest: dict[str, object] = {
        "app_version": clean_ver,
        "min_runtime_version": clean_rt,
        "released_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "changelog": changelog.strip() or f"Release v{clean_ver}",
        "patch_url": f"{base_dl}/{zip_name}",
        "patch_sha256": patch_sha256,
        "patch_size": patch_size,
        "release_url": f"https://github.com/{repo}/releases/tag/{release_tag}",
    }

    if exe_path is not None and Path(exe_path).is_file():
        ep = Path(exe_path)
        manifest["exe_url"] = f"{base_dl}/{ep.name}"
        manifest["exe_sha256"] = _sha256_file(ep)
        manifest["exe_size"] = ep.stat().st_size

    manifest_path = out_dir / "update_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return zip_path, manifest_path, manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Build hot-patch zip & update_manifest.json")
    parser.add_argument("--out", default="dist", help="Output directory (default: dist)")
    parser.add_argument("--version", default=APP_VERSION, help="App version override")
    parser.add_argument("--min-runtime", default=RUNTIME_VERSION, help="Min runtime .exe version")
    parser.add_argument("--tag", default=None, help="GitHub Release tag (default: v<version>)")
    parser.add_argument("--changelog", default="", help="Release notes text")
    parser.add_argument("--exe", default=None, help="Optional path to RobloxMultiManager.exe to include in manifest")
    args = parser.parse_args()

    zip_path, manifest_path, manifest = build_patch_and_manifest(
        Path(args.out),
        app_version=args.version,
        min_runtime_version=args.min_runtime,
        tag=args.tag,
        changelog=args.changelog,
        exe_path=Path(args.exe) if args.exe else None,
    )
    print(f"Built patch:    {zip_path} ({manifest['patch_size']:,} bytes, sha256={manifest['patch_sha256'][:12]}...)")
    print(f"Built manifest: {manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
