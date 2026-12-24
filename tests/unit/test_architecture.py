"""Architecture boundary, isolation, file-size warning, and profile-load checks."""

from __future__ import annotations

import ast
from pathlib import Path
import warnings

from rbx_manager.storage.profiles import get_profile_path, load_profile

REPO_ROOT = Path(__file__).resolve().parents[2]
PKG_ROOT = REPO_ROOT / "src" / "rbx_manager"

REGISTRY_ONLY_ALLOWLIST = {
    "farm/engine.py",
    "farm/controller.py",
    "storage/profiles.py",
    "ui/views/farm/farm_view.py",
    "ui/views/farm/status_panel.py",
}

SEASONAL_THEME_ALLOWLIST_PREFIXES = (
    "ui/themes/seasonal/xmas/",
)
SEASONAL_THEME_ALLOWLIST_FILES = {
    "ui/themes/registry.py",
}


def _iter_source_files() -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    for py in sorted(PKG_ROOT.rglob("*.py")):
        if "__pycache__" in py.parts:
            continue
        out.append((py.relative_to(PKG_ROOT).as_posix(), py))
    return out


def _resolve_relative_module(rel_posix: str, level: int, module: str | None) -> str:
    pkg_parts = ["rbx_manager"] + rel_posix.split("/")[:-1]
    drop = max(0, level - 1)
    if drop >= len(pkg_parts):
        base: list[str] = []
    else:
        base = pkg_parts[: len(pkg_parts) - drop]
    if module:
        return ".".join(base + module.split("."))
    return ".".join(base)


def _iter_imported_targets(rel_posix: str, tree: ast.AST) -> list[tuple[int, str, list[str]]]:
    """Return (lineno, resolved_module, imported_names) for every import statement."""
    targets: list[tuple[int, str, list[str]]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                targets.append((node.lineno, alias.name, []))
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                resolved = _resolve_relative_module(rel_posix, node.level, node.module)
            else:
                resolved = node.module or ""
            names = [alias.name for alias in node.names]
            targets.append((node.lineno, resolved, names))
    return targets


def _is_registry_only_import(mod: str, names: list[str]) -> bool:
    if mod == "rbx_manager.features.registry" or mod.startswith("rbx_manager.features.registry."):
        return True
    if mod == "rbx_manager.features" and names and all(n == "registry" for n in names):
        return True
    return False


def test_no_forbidden_feature_imports() -> None:
    violations: list[str] = []
    for rel, path in _iter_source_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        parts = rel.split("/")

        # Inside features/<name>/...
        if parts[0] == "features":
            if rel == "features/registry.py" or rel == "features/__init__.py":
                continue
            owner = parts[1] if len(parts) > 1 else ""
            for lineno, mod, names in _iter_imported_targets(rel, tree):
                if mod == "rbx_manager.features":
                    for n in names:
                        if n not in (owner, "__init__"):
                            violations.append(f"{rel}:{lineno}: imports sibling feature {n!r} from {mod}")
                elif mod.startswith("rbx_manager.features."):
                    target_feat = mod.split(".")[2]
                    if target_feat != owner:
                        violations.append(f"{rel}:{lineno}: cross-feature import -> {mod}")
            continue

        # Outside features/
        for lineno, mod, names in _iter_imported_targets(rel, tree):
            if mod == "rbx_manager.features" or mod.startswith("rbx_manager.features."):
                if rel in REGISTRY_ONLY_ALLOWLIST and _is_registry_only_import(mod, names):
                    continue
                violations.append(f"{rel}:{lineno}: forbidden feature import -> {mod} (names={names})")

    assert not violations, "Forbidden feature imports found:\n" + "\n".join(violations)


def test_seasonal_theme_isolated() -> None:
    violations: list[str] = []
    for rel, path in _iter_source_files():
        if rel in SEASONAL_THEME_ALLOWLIST_FILES or rel.startswith(SEASONAL_THEME_ALLOWLIST_PREFIXES):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for lineno, mod, names in _iter_imported_targets(rel, tree):
            if mod == "rbx_manager.ui.themes.seasonal" or mod.startswith("rbx_manager.ui.themes.seasonal."):
                violations.append(f"{rel}:{lineno}: forbidden seasonal theme import -> {mod}")
            elif mod == "rbx_manager.ui.themes" and "seasonal" in names:
                violations.append(f"{rel}:{lineno}: forbidden seasonal theme import -> {mod}.seasonal")
    assert not violations, "Seasonal theme leakage found:\n" + "\n".join(violations)


def test_no_legacy_core_imports() -> None:
    violations: list[str] = []
    for rel, path in _iter_source_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for lineno, mod, _names in _iter_imported_targets(rel, tree):
            if mod == "core" or mod.startswith("core."):
                violations.append(f"{rel}:{lineno}: legacy core import -> {mod}")
    assert not violations, "Legacy core imports found:\n" + "\n".join(violations)


def test_file_size_warning_report() -> None:
    large: list[tuple[int, str]] = []
    for rel, path in _iter_source_files():
        count = sum(1 for _ in path.open("r", encoding="utf-8"))
        if count > 800:
            large.append((count, rel))
    large.sort(reverse=True)
    if large:
        summary = ", ".join(f"{rel} ({count} lines)" for count, rel in large)
        warnings.warn(f"Source files > 800 lines: {summary}", UserWarning, stacklevel=1)


def test_existing_farm_default_profile_loads() -> None:
    profile = get_profile_path("farm_default")
    if not profile.is_file():
        return
    loaded = load_profile("farm_default")
    assert isinstance(loaded, tuple) and len(loaded) == 4
