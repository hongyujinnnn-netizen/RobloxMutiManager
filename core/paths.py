"""Path helpers that work both from Python source and PyInstaller .exe builds."""

from __future__ import annotations

import sys
from pathlib import Path


def get_app_dir() -> Path:
    """Return writable base directory (next to .exe when frozen, project root in dev)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_resource_dir() -> Path:
    """Return bundled read-only resource root (PyInstaller _MEIPASS when frozen, project root in dev)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent.parent


def get_assets_dir() -> Path:
    """Return directory containing static app assets (icons, logos)."""
    return get_resource_dir() / "assets"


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
