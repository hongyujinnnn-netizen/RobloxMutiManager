"""Central theme registry — the only on/off switch for seasonal themes."""

from __future__ import annotations

from typing import Any

from . import base
from .base import DARK_THEME, LIGHT_THEME, ThemeSpec
from .seasonal.xmas import THEME as XMAS

THEMES: dict[str, ThemeSpec] = {
    "light": LIGHT_THEME,
    "dark": DARK_THEME,
    "christmas": XMAS,
}
DEFAULT_THEME_ID: str = "dark"


def get_themes() -> list[ThemeSpec]:
    """Return enabled themes in display order from the live THEMES dict."""
    return list(THEMES.values())


def get_theme(name: str | None) -> ThemeSpec:
    """Return registered theme by id, falling back to Dark for unknown/removed names."""
    key = str(name or "").strip().lower()
    if key in THEMES:
        return THEMES[key]
    return THEMES.get(DEFAULT_THEME_ID, DARK_THEME)


def get_theme_by_label(label: str) -> ThemeSpec | None:
    """Look up an enabled theme by its UI display label."""
    target = str(label or "").strip()
    for spec in THEMES.values():
        if spec.label == target:
            return spec
    return None


def resolve_saved_theme(theme_mode: str, skin: str) -> ThemeSpec:
    """Resolve persisted (theme, skin) settings into an enabled ThemeSpec.

    If a saved seasonal skin is no longer registered, fall back safely to Dark.
    """
    skin_key = str(skin or "default").strip().lower()
    if skin_key and skin_key not in ("default", "light", "dark"):
        spec = THEMES.get(skin_key)
        if spec is not None:
            return spec
        return THEMES.get(DEFAULT_THEME_ID, DARK_THEME)
    return get_theme(theme_mode)


def apply_saved_theme(root: Any, storage: Any) -> ThemeSpec:
    """Apply the user's persisted theme/skin to `base` and the root window."""
    spec = resolve_saved_theme(
        getattr(storage, "theme", DEFAULT_THEME_ID),
        getattr(storage, "skin", "default"),
    )
    if spec.is_seasonal:
        base.apply_skin(spec.id)
    else:
        base.apply_skin("default")
    base.apply_theme(root, spec.appearance_mode)
    return spec


base.register_theme_resolver(lambda name: THEMES.get(str(name or "").strip().lower()))
