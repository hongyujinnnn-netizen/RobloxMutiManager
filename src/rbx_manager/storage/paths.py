"""Path helpers that work both from Python source and PyInstaller .exe builds."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _project_root() -> Path:
    """Return repo root in src/ layout, or active app dir when packaged/patched."""
    pkg_parent = Path(__file__).resolve().parents[2]
    if pkg_parent.name == "src":
        return pkg_parent.parent
    return pkg_parent


def get_app_dir() -> Path:
    """Return writable base directory (next to .exe when frozen, project root in dev)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return _project_root()


def get_resource_dir() -> Path:
    """Return active code/resource root (patched app dir first, then _MEIPASS, then project root)."""
    active_env = os.environ.get("RMM_ACTIVE_APP_DIR")
    if active_env:
        p = Path(active_env)
        if p.is_dir():
            return p
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        builtin = Path(meipass) / "app_builtin"
        if builtin.is_dir():
            return builtin
        return Path(meipass)
    return _project_root()


def get_assets_dir() -> Path:
    """Return directory containing static app assets (patched assets first, then bundled fallback)."""
    cand = get_resource_dir() / "assets"
    if cand.is_dir():
        return cand
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        mp_assets = Path(meipass) / "assets"
        if mp_assets.is_dir():
            return mp_assets
    return _project_root() / "assets"


def get_asset_path(filename: str) -> Path:
    """Resolve a bundled asset path, falling back to next to the executable if present."""
    bundled = get_assets_dir() / filename
    if bundled.exists():
        return bundled
    return get_app_dir() / "assets" / filename


def get_data_dir() -> Path:
    """Return directory storing profiles and snipped templates."""
    data_dir = get_app_dir() / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def get_templates_dir() -> Path:
    """Return directory for captured image templates."""
    templates_dir = get_data_dir() / "templates"
    templates_dir.mkdir(parents=True, exist_ok=True)
    return templates_dir


def get_profiles_dir() -> Path:
    """Return directory for saved JSON farm profiles."""
    profiles_dir = get_data_dir() / "profiles"
    profiles_dir.mkdir(parents=True, exist_ok=True)
    return profiles_dir


def get_farm_stats_path() -> Path:
    """Return path to the persisted Farm Live Status JSON file."""
    return get_data_dir() / "farm_stats.json"


def resolve_template_path(template_path: str) -> Path:
    """Resolve a template path stored relative to app dir or absolute."""
    p = Path(template_path)
    if p.is_absolute():
        return p
    return get_app_dir() / p


def make_relative_template_path(path: Path) -> str:
    """Store template paths relative to app dir when possible for portability."""
    try:
        return path.resolve().relative_to(get_app_dir().resolve()).as_posix()
    except ValueError:
        return str(path.resolve())
