"""Hybrid in-app updater: fast Python hot-patches + rare runtime .exe upgrades.

Security guarantees:
  - HTTPS only with strict GitHub host allowlist
  - Mandatory SHA-256 verification before extracting or staging any file
  - Zip-Slip path traversal guard and strict file extension allowlist
  - Never modifies accounts.json, cookies.vault, or Credential Manager entries
  - Automatic boot-crash rollback via active.json pending_verify guard
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any, Callable
from urllib.parse import urlparse
import zipfile

import requests

from rbx_manager.storage.paths import get_app_dir
from rbx_manager.app.version import (
    APP_VERSION,
    MANIFEST_URL,
    RELEASES_API_URL,
    RELEASES_PAGE_URL,
    get_runtime_version,
    parse_version,
)

ALLOWED_DOWNLOAD_HOSTS: frozenset[str] = frozenset(
    {
        "github.com",
        "api.github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "github-releases.githubusercontent.com",
        "codeload.github.com",
    }
)

ALLOWED_PATCH_EXTENSIONS: frozenset[str] = frozenset(
    {".py", ".json", ".png", ".ico", ".txt", ".md"}
)

MAX_BOOT_ATTEMPTS = 2
_CHUNK_SIZE = 65536


class UpdateError(Exception):
    """Base error for update check or installation failures."""


class UpdateSecurityError(UpdateError):
    """Raised when an update fails URL, SHA-256, Zip-Slip, or extension checks."""


@dataclass(frozen=True)
class UpdateManifest:
    app_version: str
    min_runtime_version: str = "1.0.0"
    released_at: str = ""
    changelog: str = ""
    patch_url: str = ""
    patch_sha256: str = ""
    patch_size: int = 0
    exe_url: str = ""
    exe_sha256: str = ""
    exe_size: int = 0
    release_url: str = RELEASES_PAGE_URL

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UpdateManifest:
        if not isinstance(data, dict):
            raise UpdateError("Manifest payload must be a JSON object.")
        app_ver = str(data.get("app_version") or "").strip().lstrip("vV")
        if not app_ver or parse_version(app_ver) == (0, 0, 0):
            raise UpdateError("Manifest is missing a valid app_version.")
        min_rt = str(data.get("min_runtime_version") or "1.0.0").strip().lstrip("vV")
        return cls(
            app_version=app_ver,
            min_runtime_version=min_rt or "1.0.0",
            released_at=str(data.get("released_at") or ""),
            changelog=str(data.get("changelog") or "").strip(),
            patch_url=str(data.get("patch_url") or "").strip(),
            patch_sha256=str(data.get("patch_sha256") or "").strip().lower(),
            patch_size=max(0, int(data.get("patch_size") or 0)),
            exe_url=str(data.get("exe_url") or "").strip(),
            exe_sha256=str(data.get("exe_sha256") or "").strip().lower(),
            exe_size=max(0, int(data.get("exe_size") or 0)),
            release_url=str(data.get("release_url") or RELEASES_PAGE_URL).strip(),
        )


@dataclass(frozen=True)
class UpdateCheckResult:
    status: str  # "up_to_date" | "patch_available" | "exe_required" | "error"
    current_app_version: str
    current_runtime_version: str
    manifest: UpdateManifest | None = None
    message: str = ""


def get_updates_dir(base_data_dir: Path | None = None) -> Path:
    """Return %LOCALAPPDATA%\\RobloxMultiManager\\updates (separate from accounts/vault)."""
    if base_data_dir is not None:
        return Path(base_data_dir) / "updates"
    local_app = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    return local_app / "RobloxMultiManager" / "updates"


def validate_download_url(url: str) -> None:
    """Enforce HTTPS and strict GitHub host allowlist."""
    if not url or not isinstance(url, str):
        raise UpdateSecurityError("Download URL is empty.")
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() != "https":
        raise UpdateSecurityError(f"Blocked non-HTTPS update URL: {parsed.scheme or 'none'}")
    host = (parsed.hostname or "").lower()
    if not host:
        raise UpdateSecurityError("Download URL has no hostname.")
    if host in ALLOWED_DOWNLOAD_HOSTS or host.endswith(".githubusercontent.com"):
        return
    raise UpdateSecurityError(f"Blocked untrusted update host: {host}")


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(_CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def evaluate_manifest(
    manifest: UpdateManifest,
    current_app_version: str,
    current_runtime_version: str,
) -> UpdateCheckResult:
    """Compare a parsed UpdateManifest against the running app and runtime versions."""
    cur_app = parse_version(current_app_version)
    rem_app = parse_version(manifest.app_version)
    if rem_app <= cur_app:
        return UpdateCheckResult(
            status="up_to_date",
            current_app_version=current_app_version,
            current_runtime_version=current_runtime_version,
            manifest=manifest,
            message=f"You are on the latest version (v{current_app_version}).",
        )

    cur_rt = parse_version(current_runtime_version)
    min_rt = parse_version(manifest.min_runtime_version)
    if cur_rt < min_rt:
        return UpdateCheckResult(
            status="exe_required",
            current_app_version=current_app_version,
            current_runtime_version=current_runtime_version,
            manifest=manifest,
            message=(
                f"v{manifest.app_version} requires Runtime v{manifest.min_runtime_version} "
                f"(you have v{current_runtime_version})."
            ),
        )

    if not manifest.patch_url or not manifest.patch_sha256:
        if manifest.exe_url and manifest.exe_sha256:
            return UpdateCheckResult(
                status="exe_required",
                current_app_version=current_app_version,
                current_runtime_version=current_runtime_version,
                manifest=manifest,
                message=f"v{manifest.app_version} is available as a full .exe update.",
            )
        return UpdateCheckResult(
            status="error",
            current_app_version=current_app_version,
            current_runtime_version=current_runtime_version,
            manifest=manifest,
            message="Update manifest is missing patch download URL or SHA-256.",
        )

    return UpdateCheckResult(
        status="patch_available",
        current_app_version=current_app_version,
        current_runtime_version=current_runtime_version,
        manifest=manifest,
        message=f"Fast patch v{manifest.app_version} is available.",
    )


def _check_latest_release_via_redirect(timeout: float) -> UpdateManifest | None:
    """Resolve the latest GitHub Release tag via HTTP 302 redirect (zero api.github.com rate limit).

    Returns:
      - UpdateManifest if a release exists (fetching its manifest or building a release-tag fallback)
      - None if the repository has no published releases yet
    """
    validate_download_url(RELEASES_PAGE_URL)
    resp = requests.get(
        RELEASES_PAGE_URL,
        headers={"User-Agent": "RobloxMultiManager-Updater/1.0"},
        timeout=timeout,
        allow_redirects=False,
    )
    if resp.status_code == 404:
        return None
    if resp.status_code not in (301, 302, 303, 307, 308):
        raise UpdateError(f"Could not check GitHub Releases (HTTP {resp.status_code}).")

    location = str(resp.headers.get("Location") or "").strip()
    if not location:
        return None
    validate_download_url(location)

    # When no releases exist yet, GitHub redirects /releases/latest -> /releases (no /tag/<ver>)
    marker = "/releases/tag/"
    if marker not in location:
        return None

    tag = location.split(marker, 1)[1].split("?", 1)[0].strip().strip("/")
    clean_ver = tag.lstrip("vV")
    if not clean_ver or parse_version(clean_ver) == (0, 0, 0):
        return None

    # Try fetching update_manifest.json for this specific tag directly (also zero API rate limit)
    repo_base = location.split(marker, 1)[0]
    tag_manifest_url = f"{repo_base}/releases/download/{tag}/update_manifest.json"
    validate_download_url(tag_manifest_url)
    m_resp = requests.get(
        tag_manifest_url,
        headers={"User-Agent": "RobloxMultiManager-Updater/1.0"},
        timeout=timeout,
    )
    if m_resp.status_code == 200:
        data = m_resp.json()
        data.setdefault("release_url", location)
        return UpdateManifest.from_dict(data)

    # Release exists without an update_manifest.json asset (e.g. manual GitHub release)
    return UpdateManifest(
        app_version=clean_ver,
        min_runtime_version="999.0.0",
        released_at="",
        changelog="",
        release_url=location,
    )


def check_for_updates(
    current_app_version: str | None = None,
    current_runtime_version: str | None = None,
    *,
    manifest_url: str = MANIFEST_URL,
    timeout: float = 8.0,
) -> UpdateCheckResult:
    """Fetch remote update manifest (zero GitHub API rate limit) and evaluate version status."""
    cur_app = current_app_version or APP_VERSION
    cur_rt = current_runtime_version or get_runtime_version()
    try:
        validate_download_url(manifest_url)
        resp = requests.get(
            manifest_url,
            headers={"User-Agent": "RobloxMultiManager-Updater/1.0"},
            timeout=timeout,
        )
        if resp.status_code == 200:
            if resp.url:
                validate_download_url(resp.url)
            manifest = UpdateManifest.from_dict(resp.json())
            return evaluate_manifest(manifest, cur_app, cur_rt)
        if resp.status_code == 404:
            manifest = _check_latest_release_via_redirect(timeout=timeout)
            if manifest is None:
                return UpdateCheckResult(
                    status="up_to_date",
                    current_app_version=cur_app,
                    current_runtime_version=cur_rt,
                    manifest=None,
                    message=f"No releases published on GitHub yet (running v{cur_app}).",
                )
            return evaluate_manifest(manifest, cur_app, cur_rt)
        raise UpdateError(f"Could not fetch update manifest (HTTP {resp.status_code}).")
    except (UpdateError, requests.RequestException, ValueError) as exc:
        return UpdateCheckResult(
            status="error",
            current_app_version=cur_app,
            current_runtime_version=cur_rt,
            manifest=None,
            message=str(exc),
        )


def download_and_verify(
    url: str,
    dest_path: Path,
    expected_sha256: str,
    *,
    on_progress: Callable[[int, int], None] | None = None,
    timeout: float = 30.0,
) -> Path:
    """Stream-download a file over HTTPS and strictly verify its SHA-256 digest."""
    validate_download_url(url)
    expected = (expected_sha256 or "").strip().lower()
    if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
        raise UpdateSecurityError("Invalid expected SHA-256 digest.")

    dest_path = Path(dest_path)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_suffix(dest_path.suffix + ".part")

    hasher = hashlib.sha256()
    downloaded = 0
    try:
        with requests.get(
            url,
            stream=True,
            headers={"User-Agent": "RobloxMultiManager-Updater/1.0"},
            timeout=timeout,
        ) as resp:
            if resp.url:
                validate_download_url(resp.url)
            if resp.status_code != 200:
                raise UpdateError(f"Download failed (HTTP {resp.status_code}).")
            total = int(resp.headers.get("Content-Length") or 0)
            with tmp_path.open("wb") as f:
                for chunk in resp.iter_content(chunk_size=_CHUNK_SIZE):
                    if not chunk:
                        continue
                    f.write(chunk)
                    hasher.update(chunk)
                    downloaded += len(chunk)
                    if on_progress is not None:
                        on_progress(downloaded, total)
        actual = hasher.hexdigest().lower()
        if actual != expected:
            tmp_path.unlink(missing_ok=True)
            raise UpdateSecurityError(
                f"SHA-256 mismatch: expected {expected[:12]}…, got {actual[:12]}…."
            )
        os.replace(tmp_path, dest_path)
        return dest_path
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def safe_extract_zip(zip_path: Path, dest_dir: Path) -> list[Path]:
    """Extract a patch zip with Zip-Slip protection, symlink blocking, and extension allowlist."""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_root = dest_dir.resolve()
    extracted: list[Path] = []

    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            raw_name = info.filename
            if not raw_name or raw_name.endswith("/"):
                continue
            # Block symlinks inside zip archives
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise UpdateSecurityError(f"Blocked symlink inside patch archive: {raw_name}")

            norm_rel = raw_name.replace("\\", "/")
            if norm_rel.startswith("/") or ":" in norm_rel.split("/")[0]:
                raise UpdateSecurityError(f"Blocked absolute path in patch archive: {raw_name}")
            parts = [p for p in norm_rel.split("/") if p]
            if any(p == ".." for p in parts):
                raise UpdateSecurityError(f"Blocked path traversal in patch archive: {raw_name}")

            target = (dest_root / Path(*parts)).resolve()
            try:
                target.relative_to(dest_root)
            except ValueError:
                raise UpdateSecurityError(f"Blocked Zip-Slip target: {raw_name}") from None

            ext = target.suffix.lower()
            if ext not in ALLOWED_PATCH_EXTENSIONS:
                raise UpdateSecurityError(
                    f"Blocked disallowed file type '{ext or '<none>'}' in patch: {raw_name}"
                )

            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            extracted.append(target)

    return extracted


def _active_file(updates_dir: Path) -> Path:
    return Path(updates_dir) / "active.json"


def read_active_state(updates_dir: Path | None = None) -> dict[str, Any]:
    udir = get_updates_dir() if updates_dir is None else Path(updates_dir)
    p = _active_file(udir)
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def write_active_state(state: dict[str, Any], updates_dir: Path | None = None) -> None:
    udir = get_updates_dir() if updates_dir is None else Path(updates_dir)
    udir.mkdir(parents=True, exist_ok=True)
    p = _active_file(udir)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def _prune_old_versions(updates_dir: Path, keep_dirs: set[str]) -> None:
    try:
        for entry in Path(updates_dir).iterdir():
            if not entry.is_dir():
                continue
            if entry.name == "staging" or entry.name in keep_dirs:
                continue
            if entry.name.startswith("v"):
                shutil.rmtree(entry, ignore_errors=True)
    except OSError:
        pass


def apply_python_patch(
    zip_path: Path,
    version: str,
    *,
    updates_dir: Path | None = None,
) -> Path:
    """Extract a verified patch zip into updates/v<version>/ and arm active.json with rollback metadata."""
    clean_ver = str(version).strip().lstrip("vV")
    if not clean_ver or parse_version(clean_ver) == (0, 0, 0):
        raise UpdateError(f"Invalid patch version: {version}")

    udir = get_updates_dir() if updates_dir is None else Path(updates_dir)
    udir.mkdir(parents=True, exist_ok=True)
    staging_dir = udir / "staging" / f"extract_{clean_ver}_{int(time.time() * 1000)}"
    target_dir_name = f"v{clean_ver}"
    target_dir = udir / target_dir_name

    try:
        safe_extract_zip(Path(zip_path), staging_dir)
        if not (staging_dir / "main.py").is_file():
            raise UpdateError("Patch archive is missing main.py.")

        prev_state = read_active_state(udir)
        prev_dir = str(prev_state.get("dir") or "")
        prev_ver = str(prev_state.get("version") or "")
        if prev_dir == target_dir_name:
            prev_dir = str(prev_state.get("prev_dir") or "")
            prev_ver = str(prev_state.get("prev_version") or "")

        if target_dir.exists():
            shutil.rmtree(target_dir, ignore_errors=True)
        shutil.move(str(staging_dir), str(target_dir))

        new_state = {
            "version": clean_ver,
            "dir": target_dir_name,
            "prev_dir": prev_dir,
            "prev_version": prev_ver,
            "pending_verify": True,
            "boot_attempts": 0,
            "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "last_rollback_notice": "",
        }
        write_active_state(new_state, udir)
        _prune_old_versions(udir, {target_dir_name, prev_dir} - {""})
        return target_dir
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)


def prepare_boot_dir(updates_dir: Path | None = None) -> tuple[Path | None, str | None]:
    """Select the active patched app directory for bootstrap.py with automatic crash rollback.

    Returns (active_patch_dir_or_None_for_builtin, active_version_or_None).
    """
    udir = get_updates_dir() if updates_dir is None else Path(updates_dir)
    state = read_active_state(udir)
    cur_dir_name = str(state.get("dir") or "")
    cur_ver = str(state.get("version") or "")
    if not cur_dir_name:
        return None, None

    cur_path = udir / cur_dir_name
    pending = bool(state.get("pending_verify", False))
    attempts = int(state.get("boot_attempts") or 0)

    if (pending and attempts >= MAX_BOOT_ATTEMPTS) or not (cur_path / "main.py").is_file():
        return _rollback_active_state(
            udir,
            state,
            reason=f"Update v{cur_ver or cur_dir_name} failed to start cleanly",
        )

    if pending:
        state["boot_attempts"] = attempts + 1
        write_active_state(state, udir)
    return cur_path, cur_ver or None


def _rollback_active_state(
    udir: Path,
    state: dict[str, Any],
    *,
    reason: str,
) -> tuple[Path | None, str | None]:
    prev_dir_name = str(state.get("prev_dir") or "")
    prev_ver = str(state.get("prev_version") or "")
    prev_path = (udir / prev_dir_name) if prev_dir_name else None

    if prev_path is not None and (prev_path / "main.py").is_file():
        notice = f"{reason} — rolled back to v{prev_ver or prev_dir_name}."
        write_active_state(
            {
                "version": prev_ver,
                "dir": prev_dir_name,
                "prev_dir": "",
                "prev_version": "",
                "pending_verify": False,
                "boot_attempts": 0,
                "last_rollback_notice": notice,
            },
            udir,
        )
        return prev_path, prev_ver or None

    notice = f"{reason} — rolled back to built-in version."
    write_active_state(
        {
            "version": "",
            "dir": "",
            "prev_dir": "",
            "prev_version": "",
            "pending_verify": False,
            "boot_attempts": 0,
            "last_rollback_notice": notice,
        },
        udir,
    )
    return None, None


def record_boot_crash(err_msg: str, *, updates_dir: Path | None = None) -> tuple[Path | None, str | None]:
    """Immediately roll back a pending patch if main.main() crashes during startup."""
    udir = get_updates_dir() if updates_dir is None else Path(updates_dir)
    state = read_active_state(udir)
    if not state.get("dir"):
        return None, None
    cur_ver = str(state.get("version") or state.get("dir"))
    return _rollback_active_state(
        udir,
        state,
        reason=f"Update v{cur_ver} crashed on boot ({err_msg})",
    )


def mark_boot_healthy(updates_dir: Path | None = None) -> None:
    """Confirm the active patched version booted cleanly so rollback guard disarms."""
    udir = get_updates_dir() if updates_dir is None else Path(updates_dir)
    state = read_active_state(udir)
    if not state:
        return
    if state.get("pending_verify") or state.get("boot_attempts"):
        state["pending_verify"] = False
        state["boot_attempts"] = 0
        try:
            write_active_state(state, udir)
        except Exception:
            pass


def pop_last_rollback_notice(updates_dir: Path | None = None) -> str:
    """Return and clear any rollback warning recorded by bootstrap.py."""
    udir = get_updates_dir() if updates_dir is None else Path(updates_dir)
    state = read_active_state(udir)
    notice = str(state.get("last_rollback_notice") or "").strip()
    if notice:
        state["last_rollback_notice"] = ""
        try:
            write_active_state(state, udir)
        except Exception:
            pass
    return notice


def stage_exe_update(
    new_exe_path: Path,
    target_exe_path: Path,
    expected_sha256: str,
    *,
    current_pid: int | None = None,
    updates_dir: Path | None = None,
) -> Path:
    """Verify a downloaded .exe and create a swap script that replaces target_exe_path after exit."""
    new_exe = Path(new_exe_path).resolve()
    target_exe = Path(target_exe_path).resolve()
    if not new_exe.is_file():
        raise UpdateError(f"Staged executable not found: {new_exe}")
    actual = compute_sha256(new_exe)
    if actual != expected_sha256.strip().lower():
        raise UpdateSecurityError("Staged .exe SHA-256 verification failed.")

    udir = get_updates_dir() if updates_dir is None else Path(updates_dir)
    staging = udir / "staging"
    staging.mkdir(parents=True, exist_ok=True)
    script_path = staging / "swap_exe.cmd"
    pid = int(current_pid if current_pid is not None else os.getpid())
    bak_exe = target_exe.with_suffix(".exe.bak")

    # Minimal Windows batch swapper: wait for current PID exit, swap .exe with backup, relaunch
    script = (
        "@echo off\r\n"
        "setlocal\r\n"
        f'set "PID={pid}"\r\n'
        f'set "NEW_EXE={new_exe}"\r\n'
        f'set "TARGET_EXE={target_exe}"\r\n'
        f'set "BAK_EXE={bak_exe}"\r\n'
        ":waitloop\r\n"
        'tasklist /FI "PID eq %PID%" 2>NUL | find "%PID%" >NUL\r\n'
        "if not errorlevel 1 (\r\n"
        "  timeout /t 1 /nobreak >NUL\r\n"
        "  goto waitloop\r\n"
        ")\r\n"
        'if exist "%BAK_EXE%" del /f /q "%BAK_EXE%" >NUL 2>&1\r\n'
        'move /y "%TARGET_EXE%" "%BAK_EXE%" >NUL 2>&1\r\n'
        'move /y "%NEW_EXE%" "%TARGET_EXE%" >NUL 2>&1\r\n'
        'if exist "%TARGET_EXE%" (\r\n'
        '  start "" "%TARGET_EXE%"\r\n'
        ") else (\r\n"
        '  if exist "%BAK_EXE%" move /y "%BAK_EXE%" "%TARGET_EXE%" >NUL 2>&1\r\n'
        '  start "" "%TARGET_EXE%"\r\n'
        ")\r\n"
        'del /f /q "%~f0" >NUL 2>&1\r\n'
    )
    script_path.write_text(script, encoding="utf-8")
    return script_path


_RELAUNCH_STRIP_EXACT: frozenset[str] = frozenset(
    {
        "_MEIPASS",
        "_MEIPASS2",
        "TCL_LIBRARY",
        "TK_LIBRARY",
        "TIX_LIBRARY",
        "PYTHONHOME",
        "PYTHONPATH",
        "RMM_ACTIVE_APP_DIR",
        "RMM_RUNTIME_VERSION",
    }
)


def clean_relaunch_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Return a clean environment stripped of PyInstaller/Tk onefile variables.

    Without stripping `_PYI_*` / `_MEIPASS2`, a PyInstaller --onefile child
    process tries to reuse the exiting parent's `Temp\\_MEI*` folder, causing
    'Failed to start embedded python interpreter!' and 'Failed to remove
    temporary directory'.
    """
    src = os.environ if base_env is None else base_env
    cleaned: dict[str, str] = {}
    for k, v in src.items():
        ku = k.upper()
        if ku.startswith("_PYI_") or ku in _RELAUNCH_STRIP_EXACT:
            continue
        cleaned[k] = v

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        mei_norm = os.path.normcase(os.path.normpath(str(meipass)))
        for pk in list(cleaned.keys()):
            if pk.upper() == "PATH":
                parts = cleaned[pk].split(os.pathsep)
                kept = [
                    p
                    for p in parts
                    if not os.path.normcase(os.path.normpath(p)).startswith(mei_norm)
                ]
                cleaned[pk] = os.pathsep.join(kept)
    return cleaned


def launch_exe_swapper(script_path: Path) -> None:
    """Spawn the staged .cmd swapper detached and hidden so the current app can exit immediately."""
    flags = (
        getattr(subprocess, "CREATE_NO_WINDOW", 0)
        | getattr(subprocess, "DETACHED_PROCESS", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    )
    subprocess.Popen(
        ["cmd.exe", "/c", str(script_path)],
        env=clean_relaunch_env(),
        cwd=str(Path(script_path).resolve().parent),
        creationflags=flags,
        close_fds=True,
    )


def relaunch_current_app(
    *,
    main_script: Path | None = None,
    current_pid: int | None = None,
    updates_dir: Path | None = None,
) -> None:
    """Safely relaunch the application after exiting (works cleanly in PyInstaller --onefile)."""
    env = clean_relaunch_env()
    if getattr(sys, "frozen", False):
        exe_path = Path(sys.executable).resolve()
        udir = get_updates_dir() if updates_dir is None else Path(updates_dir)
        staging = udir / "staging"
        staging.mkdir(parents=True, exist_ok=True)
        pid = int(current_pid if current_pid is not None else os.getpid())
        script_path = staging / f"relaunch_{pid}.cmd"
        # Wait for the parent onefile process to exit and clean up its _MEI temp dir
        # before starting the fresh instance with a sanitized environment.
        script = (
            "@echo off\r\n"
            "setlocal\r\n"
            f'set "PID={pid}"\r\n'
            f'set "EXE={exe_path}"\r\n'
            "set /a TRIES=0\r\n"
            ":waitloop\r\n"
            'tasklist /FI "PID eq %PID%" 2>NUL | find "%PID%" >NUL\r\n'
            "if not errorlevel 1 (\r\n"
            "  set /a TRIES+=1\r\n"
            "  if %TRIES% LSS 20 (\r\n"
            "    timeout /t 1 /nobreak >NUL\r\n"
            "    goto waitloop\r\n"
            "  )\r\n"
            ")\r\n"
            'start "" /D "' + str(exe_path.parent) + '" "%EXE%"\r\n'
            'del /f /q "%~f0" >NUL 2>&1\r\n'
        )
        script_path.write_text(script, encoding="utf-8")
        flags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
        subprocess.Popen(
            ["cmd.exe", "/c", str(script_path)],
            env=env,
            cwd=str(exe_path.parent),
            creationflags=flags,
            close_fds=True,
        )
        return

    entry = Path(main_script) if main_script is not None else (get_app_dir() / "main.py")
    flags = getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen(
        [sys.executable, str(entry)],
        env=env,
        creationflags=flags,
        close_fds=True,
    )
