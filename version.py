"""Application and runtime version metadata for Roblox Multi-Account Manager."""

from __future__ import annotations

import os
import re

# Bump APP_VERSION for any Python/asset update (hot-patchable without rebuilding .exe)
APP_VERSION: str = "1.1.1"

# Bump RUNTIME_VERSION only when binary/pip dependencies in requirements.txt change (.exe rebuild)
RUNTIME_VERSION: str = "1.0.0"

GITHUB_REPO: str = "hongyujinnnn-netizen/RobloxMutiManager"
MANIFEST_URL: str = f"https://github.com/{GITHUB_REPO}/releases/latest/download/update_manifest.json"
RELEASES_API_URL: str = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE_URL: str = f"https://github.com/{GITHUB_REPO}/releases/latest"

_SEMVER_RE = re.compile(r"^[vV]?\s*(\d+)(?:\.(\d+))?(?:\.(\d+))?")


def get_runtime_version() -> str:
    """Return the version of the frozen .exe runtime shell (or RUNTIME_VERSION in dev mode)."""
    return (os.environ.get("RMM_RUNTIME_VERSION") or RUNTIME_VERSION).strip()


def parse_version(raw: str | None) -> tuple[int, int, int]:
    """Parse a semantic version string like 'v1.2.3' or '1.10' into (major, minor, patch)."""
    if not raw:
        return (0, 0, 0)
    m = _SEMVER_RE.match(str(raw).strip())
    if not m:
        return (0, 0, 0)
    major = int(m.group(1) or 0)
    minor = int(m.group(2) or 0)
    patch = int(m.group(3) or 0)
    return (major, minor, patch)
