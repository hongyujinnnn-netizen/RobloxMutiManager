"""Thin PyInstaller runtime bootstrapper supporting hot-patchable Python app updates.

How it works:
  1. Heavy binary/3rd-party packages live inside the frozen .exe (built once).
  2. App Python code & assets load from %LOCALAPPDATA%\\RobloxMultiManager\\updates\\vX.Y.Z\\
     when a verified patch is installed, falling back to <_MEIPASS>\\app_builtin\\.
  3. If a newly installed patch crashes on startup (or fails twice before marking healthy),
     this bootstrapper automatically rolls back to the previous working version or built-in copy.
"""

from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
import re
import sys
import traceback

# Compiled into the frozen .exe; bump only when requirements.txt changes.
EMBEDDED_RUNTIME_VERSION = "1.0.0"
MAX_BOOT_ATTEMPTS = 2
_VER_RE = re.compile(r"APP_VERSION\s*(?::\s*str\s*)?=\s*[\"']([^\"']+)[\"']")
_SEMVER_RE = re.compile(r"^[vV]?\s*(\d+)(?:\.(\d+))?(?:\.(\d+))?")


def _parse_ver(raw: str) -> tuple[int, int, int]:
    m = _SEMVER_RE.match((raw or "").strip())
    if not m:
        return (0, 0, 0)
    return (int(m.group(1) or 0), int(m.group(2) or 0), int(m.group(3) or 0))


def _read_builtin_version(builtin: Path) -> str:
    vf = builtin / "rbx_manager" / "app" / "version.py"
    if not vf.is_file():
        vf = builtin / "version.py"
    if not vf.is_file():
        return ""
    try:
        m = _VER_RE.search(vf.read_text(encoding="utf-8", errors="ignore"))
        return m.group(1).strip() if m else ""
    except Exception:
        return ""


def _updates_dir() -> Path:
    local_app = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    return local_app / "RobloxMultiManager" / "updates"


def _builtin_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cand = Path(meipass) / "app_builtin"
        if (cand / "main.py").is_file():
            return cand
        return Path(meipass)
    pkg_parent = Path(__file__).resolve().parents[2]
    if pkg_parent.name == "src":
        return pkg_parent.parent
    return pkg_parent


def _read_active(udir: Path) -> dict:
    p = udir / "active.json"
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_active(udir: Path, state: dict) -> None:
    udir.mkdir(parents=True, exist_ok=True)
    p = udir / "active.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def _rollback(udir: Path, state: dict, reason: str) -> Path:
    prev_dir_name = str(state.get("prev_dir") or "")
    prev_ver = str(state.get("prev_version") or "")
    prev_path = (udir / prev_dir_name) if prev_dir_name else None

    if prev_path is not None and (prev_path / "main.py").is_file():
        _write_active(
            udir,
            {
                "version": prev_ver,
                "dir": prev_dir_name,
                "prev_dir": "",
                "prev_version": "",
                "pending_verify": False,
                "boot_attempts": 0,
                "last_rollback_notice": f"{reason} — rolled back to v{prev_ver or prev_dir_name}.",
            },
        )
        return prev_path

    _write_active(
        udir,
        {
            "version": "",
            "dir": "",
            "prev_dir": "",
            "prev_version": "",
            "pending_verify": False,
            "boot_attempts": 0,
            "last_rollback_notice": f"{reason} — rolled back to built-in version.",
        },
    )
    return _builtin_dir()


def _select_app_dir(udir: Path) -> tuple[Path, bool]:
    """Return (app_dir, is_patched_dir)."""
    builtin = _builtin_dir()
    state = _read_active(udir)
    cur_dir_name = str(state.get("dir") or "")
    cur_ver = str(state.get("version") or "")
    if not cur_dir_name:
        return builtin, False

    # If the frozen .exe itself was rebuilt to >= the cached patch version,
    # prefer the newer/fresh built-in snapshot rather than shadowing it.
    builtin_ver = _read_builtin_version(builtin)
    if builtin_ver and cur_ver and _parse_ver(builtin_ver) >= _parse_ver(cur_ver):
        return builtin, False

    cur_path = udir / cur_dir_name
    pending = bool(state.get("pending_verify", False))
    attempts = int(state.get("boot_attempts") or 0)

    if (pending and attempts >= MAX_BOOT_ATTEMPTS) or not (cur_path / "main.py").is_file():
        rolled = _rollback(udir, state, f"Update v{cur_ver or cur_dir_name} failed to start cleanly")
        return rolled, (rolled != builtin)

    if pending:
        state["boot_attempts"] = attempts + 1
        try:
            _write_active(udir, state)
        except Exception:
            pass
    return cur_path, True


def _clear_app_modules() -> None:
    app_roots = {
        "main",
        "ui",
        "theme",
        "theme_xmas",
        "storage",
        "launcher",
        "roblox_api",
        "mutex",
        "farm_controller",
        "farm_view",
        "version",
        "core",
        "rbx_manager",
    }
    for name in list(sys.modules.keys()):
        top = name.split(".", 1)[0]
        if top in app_roots:
            sys.modules.pop(name, None)


def _run_from_dir(app_dir: Path) -> int:
    app_str = str(app_dir.resolve())
    os.environ["RMM_ACTIVE_APP_DIR"] = app_str
    os.environ["RMM_RUNTIME_VERSION"] = EMBEDDED_RUNTIME_VERSION

    # Ensure active app_dir is first on sys.path (ahead of builtin fallback)
    if app_str in sys.path:
        sys.path.remove(app_str)
    sys.path.insert(0, app_str)
    importlib.invalidate_caches()

    main_mod = importlib.import_module("main")
    return int(main_mod.main())


def main() -> int:
    udir = _updates_dir()
    app_dir, is_patched = _select_app_dir(udir)

    try:
        return _run_from_dir(app_dir)
    except Exception as exc:
        if not is_patched:
            traceback.print_exc()
            return 1
        # Patched version crashed during boot: roll back and retry once with previous/builtin copy
        state = _read_active(udir)
        cur_ver = str(state.get("version") or state.get("dir") or "patch")
        fallback_dir = _rollback(udir, state, f"Update v{cur_ver} crashed on boot ({exc.__class__.__name__})")
        _clear_app_modules()
        if str(app_dir.resolve()) in sys.path:
            sys.path.remove(str(app_dir.resolve()))
        return _run_from_dir(fallback_dir)


if __name__ == "__main__":
    sys.exit(main())
