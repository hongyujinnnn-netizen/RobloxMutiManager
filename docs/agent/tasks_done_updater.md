# Feature: Hybrid In-App Version Updater (No `.exe` Rebuild for Code Updates)

> Status: **Implemented & verified**
> Created: 2026-12-21  ·  Completed: 2026-12-21  ·  Previous feature (Fast Server Hop) archived in [`tasks_done_fast_hop.md`](tasks_done_fast_hop.md)

---

## 1. Goal

Add an in-app **Check for Updates / Update Version** feature so users can update `RobloxMultiManager` in **~2 seconds (`~150 KB`) without rebuilding the 81 MB `.exe`** whenever Python code or assets change—while keeping a clean fallback `.exe` upgrade path if `requirements.txt` ever adds a new binary dependency.

| Requirement | How Option 3 (Hybrid) meets it |
|---|---|
| Update without rebuilding `.exe` | Build `RobloxMultiManager.exe` **once** as a thin runtime shell (`bootstrap.py` + bundled third-party libraries). App `.py` files + `assets/` load from `%LOCALAPPDATA%\RobloxMultiManager\updates\current\` |
| Fast, tiny code updates | Pushing a version tag publishes a `~150 KB` `app_patch.zip` + `update_manifest.json` on GitHub Releases (~15 s workflow, no PyInstaller build) |
| Rare `.exe` upgrades supported | Manifest includes `min_runtime_version`. If a future release needs a new pip package, the app downloads the updated `.exe`, verifies SHA-256, swaps it on exit, and relaunches |
| Zero bricking risk | Mandatory SHA-256 check, Zip-Slip validation, atomic folder swap, and automatic **boot-crash rollback** to the previous working version (or built-in `.exe` copy) |
| User data untouched | `accounts.json`, `cookies.vault`, Credential Manager key, and farm profiles stay completely separate from `updates/` |

---

## 2. How the Thin `.exe` + Hot-Patch Architecture Works

### Why a Thin Bootstrapper Is Needed
In a standard PyInstaller build, app `.py` files are compiled inside `PYZ` (`FrozenImporter`), which takes precedence over `sys.path` (`PathFinder`)—meaning dropping new `.py` files on disk would be ignored.

By making **`bootstrap.py`** the PyInstaller entry point:
- **Heavy dependencies** (`customtkinter`, `cv2`, `numpy`, `PIL`, `pywin32`, `pynput`, `mss`, `requests`) stay frozen inside the `.exe` (instant startup, never re-downloaded).
- **App code** (`main.py`, `ui.py`, `roblox_api.py`, `launcher.py`, `core/*.py`, `assets/`) is excluded from `PYZ` and bundled as plain fallback files in `_MEIPASS/app_builtin/`.
- At boot, `bootstrap.py` prepends `%LOCALAPPDATA%\RobloxMultiManager\updates\<active_dir>\` to `sys.path` (falling back to `_MEIPASS/app_builtin/` if no patch is installed), then runs `main.main()`.

```mermaid
flowchart TD
    EXE["RobloxMultiManager.exe (Thin Runtime v1.0.0)"] --> B["bootstrap.py"]
    B --> A{"Read updates/active.json"}
    A -- "No patch installed" --> BI["Load _MEIPASS/app_builtin/"]
    A -- "Patch pending_verify & boot_attempts >= 2" --> RB["Auto-rollback to prev_dir (or app_builtin)"]
    A -- "Healthy or 1st boot of new patch" --> PATCH["Prepend updates/v1.x.y/ to sys.path"]
    BI --> MAIN["Run main.main()"]
    RB --> MAIN
    PATCH --> MAIN
    MAIN --> READY["Tk App initialized cleanly"]
    READY --> OK["updater.mark_boot_healthy() (pending_verify = false)"]
```

### On-Disk Layout (`%LOCALAPPDATA%\RobloxMultiManager\`)

```text
%LOCALAPPDATA%\RobloxMultiManager\
├── accounts.json               # User metadata + auto_check_updates (NEVER touched by updater)
├── cookies.vault               # DPAPI encrypted cookies (NEVER touched by updater)
└── updates\
    ├── active.json             # {"version": "1.1.0", "dir": "v1.1.0", "prev_dir": "v1.0.0",
    │                           #  "pending_verify": false, "boot_attempts": 0}
    ├── v1.0.0\                 # Previous known-good code (instant rollback target)
    ├── v1.1.0\                 # Currently active patched code + assets/
    └── staging\                # Temp download & extraction dir (wiped after swap)
```

---

## 3. Update Check & Install Flow

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant UI as Settings -> App Update
    participant UPD as core/updater.py
    participant GH as GitHub Releases (hongyujinnnn-netizen/RobloxMutiManager)
    participant FS as %LOCALAPPDATA%/.../updates/

    User->>UI: Click "Check for updates" (or auto-check on startup)
    UI->>UPD: check_for_updates() [background thread]
    UPD->>GH: GET .../releases/latest/download/update_manifest.json
    GH-->>UPD: manifest (app_version, min_runtime_version, patch_url, sha256, changelog)
    UPD-->>UI: UpdateInfo (up_to_date | patch_available | exe_required)

    User->>UI: Click "Update & Restart"
    alt Fast Python Patch (RUNTIME_VERSION >= min_runtime_version)
        UPD->>GH: Stream download app_patch_X.Y.Z.zip (~150 KB) with progress callback
        UPD->>UPD: Verify SHA-256 digest + Zip-Slip path safety + allowed extensions
        UPD->>FS: Extract to updates/staging/ -> atomic move to updates/vX.Y.Z/
        UPD->>FS: Write updates/active.json (pending_verify=true, prev_dir=old)
        UPD->>UI: Close cleanly (release mutex & hotkeys) -> relaunch same .exe
    else Full Runtime .exe Upgrade (RUNTIME_VERSION < min_runtime_version)
        UPD->>GH: Stream download RobloxMultiManager.exe + verify SHA-256
        UPD->>FS: Write staging/RobloxMultiManager.new.exe + swap helper script
        UPD->>UI: Exit app -> helper waits for PID exit, swaps .exe, relaunches
    end
```

### Manifest Format (`update_manifest.json`)

```json
{
  "app_version": "1.1.0",
  "min_runtime_version": "1.0.0",
  "released_at": "2026-12-21T17:00:00Z",
  "changelog": "- Fast Server Hop pipeline\n- Hotkey Config center & Hop Server hotkey\n- Quick Respawn hotkey",
  "patch_url": "https://github.com/hongyujinnnn-netizen/RobloxMutiManager/releases/download/v1.1.0/app_patch_1.1.0.zip",
  "patch_sha256": "<64-hex-sha256>",
  "patch_size": 165000,
  "exe_url": "https://github.com/hongyujinnnn-netizen/RobloxMutiManager/releases/download/v1.1.0/RobloxMultiManager.exe",
  "exe_sha256": "<64-hex-sha256>",
  "exe_size": 82000000
}
```

### Source / Dev Mode Behavior
When running from source (`python main.py`, `not sys.frozen`):
- Checking for updates still works and shows the latest remote version & changelog.
- The action button displays **"Open Release Page"** (or a hint to run `git pull`) instead of overwriting your local git working tree.

---

## 4. Settings UI: "App Update" Card

Placed in **Settings** (below Appearance / above Maintenance):

```
┌─ ⟳ App Update ──────────────────────────────────────── [ Check for updates ] ┐
│ Current version: v1.0.0   (Runtime v1.0.0)   ● Up to date                    │
│                                                                              │
│ Auto-check for updates on startup                                   [ ● ON ] │
│ ──────────────────────────────────────────────────────────────────────────── │
│  ✨ v1.1.0 available (155 KB fast patch — no .exe rebuild needed)            │ ← shown only when
│  • Fast Server Hop pipeline                                                  │   update available
│  • Hotkey Config center & Hop Server hotkey                                  │
│  [ ██████████████░░░░  68%  Downloading… ]        [  Update & Restart  ]     │
└──────────────────────────────────────────────────────────────────────────────┘
```

- When startup auto-check finds a new version: shows a small badge dot on **Settings** in the sidebar + a non-intrusive toast `"Update available: v1.1.0 — open Settings to update"`.
- If a rollback occurred on startup: shows a warning toast & log line `"Recovered from update v1.1.0 — rolled back to v1.0.0"`.

---

## 5. Publishing Workflow (Developer Experience)

1. **Normal code update (~15 seconds, zero local PyInstaller build):**
   - Bump `APP_VERSION` in `version.py` (e.g. `"1.1.0"`).
   - Commit & tag: `git tag v1.1.0 && git push origin main --tags` (or run `python scripts/build_patch.py` locally to produce `dist/app_patch_1.1.0.zip` + `dist/update_manifest.json`).
   - `.github/workflows/publish-patch.yml` runs on `ubuntu-latest` (~15 s), packages the `.py` + `assets/` zip, computes SHA-256, builds `update_manifest.json`, and publishes the GitHub Release automatically.
2. **Rare runtime `.exe` update (only when `requirements.txt` changes):**
   - Bump both `RUNTIME_VERSION` and `APP_VERSION` in `version.py` and push a `runtime-v*` tag (or run `.venv\Scripts\pyinstaller.exe --noconfirm --clean RobloxMultiManager.spec` locally).
   - `.github/workflows/build-exe.yml` builds the thin `.exe` on `windows-latest` and attaches it alongside the patch & manifest.

---

## 6. Tasks

### Phase 1: Version Metadata & Core Updater Engine
- [x] **T1.** Create `version.py` with `APP_VERSION = "1.0.0"`, `RUNTIME_VERSION = "1.0.0"`, `GITHUB_REPO = "hongyujinnnn-netizen/RobloxMutiManager"`, and `parse_version(str) -> tuple[int, int, int]`.
- [x] **T2.** Create `core/updater.py`:
  - `UpdateManifest` & `UpdateCheckResult` dataclasses (`status`: `"up_to_date" | "patch_available" | "exe_required" | "error"`).
  - `check_for_updates(current_app_ver, current_runtime_ver, *, manifest_url=...)` fetching `update_manifest.json` over HTTPS (with GitHub Releases API fallback and 8 s timeout).
  - URL host allowlist (`github.com`, `objects.githubusercontent.com`, `release-assets.githubusercontent.com`) and mandatory HTTPS validation.
- [x] **T3.** Implement patch installer in `core/updater.py`:
  - `download_and_verify(url, dest, expected_sha256, on_progress=...)` streaming download with progress callback and strict SHA-256 verification.
  - `safe_extract_zip(zip_path, dest_dir)` with Zip-Slip path traversal guard and file extension allowlist (`.py`, `.json`, `.png`, `.ico`, `.txt`, `.md`).
  - `apply_python_patch(zip_path, version, updates_dir)` atomic install into `updates/v<version>/`, updating `active.json` (`pending_verify=True`, `prev_dir=<old>`), and pruning old versions (keeping active + previous 1 for rollback).
  - `mark_boot_healthy(updates_dir)` + `get_last_rollback_notice(updates_dir)`.
- [x] **T4.** Implement runtime `.exe` self-swapper helper in `core/updater.py`:
  - `stage_exe_update(new_exe_path, target_exe_path)` verifying SHA-256 and writing a minimal hidden PowerShell/cmd swapper that waits for current PID exit, replaces `RobloxMultiManager.exe` (keeping `.bak` until verified), and relaunches it.

### Phase 2: Thin `.exe` Bootstrapper & Asset Path Resolution
- [x] **T5.** Create `bootstrap.py` (frozen entry point):
  - Read `updates/active.json` from `%LOCALAPPDATA%\RobloxMultiManager\updates\`.
  - Implement boot-attempt counter & automatic rollback if `pending_verify == True` and `boot_attempts >= 2` (or if importing `main` raises an exception!).
  - Prepend active patch directory (or `_MEIPASS/app_builtin/`) to `sys.path`, set `RMM_ACTIVE_APP_DIR` & `RMM_RUNTIME_VERSION`, and invoke `main.main()`.
- [x] **T6.** Update `theme.py` (`ASSETS_DIR`) and `core/paths.py` so patched `assets/` load cleanly from `RMM_ACTIVE_APP_DIR` (falling back to `_MEIPASS/assets`), and call `updater.mark_boot_healthy()` in `main.py` once `App(root, storage)` finishes initializing.
- [x] **T7.** Update `RobloxMultiManager.spec`:
  - Switch entry script to `bootstrap.py`, keep all 3rd-party packages frozen in `PYZ`, exclude app modules from `PYZ`, and bundle app `.py` + `assets/` into `app_builtin/` so the `.exe` works out-of-the-box and accepts hot-patches seamlessly.

### Phase 3: Storage & Settings UI ("App Update" Card)
- [x] **T8.** Persist `auto_check_updates: bool = True` in `storage.py` (`accounts.json`, backward-compatible default `True`).
- [x] **T9.** Build the **App Update** card in `ui.py › _build_settings_view`:
  - Current version + runtime badge, status pill, `Auto-check on startup` switch, **Check for updates** button, changelog box, download progress bar, and **Update & Restart** (or **Open Release Page** in source mode) button.
  - Handle clean shutdown + relaunch (`farm.shutdown()`, `mutex.release()`, spawn new `.exe` process, `root.destroy()`).
- [x] **T10.** Startup check & notifications:
  - 3 s after startup (when `auto_check_updates` is ON), check in background; if an update is found, show a subtle badge dot on the **Settings** sidebar button and an info toast.
  - If `get_last_rollback_notice()` is present, show a warning toast + Activity log message.

### Phase 4: Patch Packaging Script & GitHub Actions Workflows
- [x] **T11.** Create `scripts/build_patch.py`: builds `dist/app_patch_<version>.zip` (including only runtime `.py` files and `assets/`, excluding `tests/`, `.venv/`, `data/`, `*.exe`, `*.vault`) and `dist/update_manifest.json` with exact SHA-256 and byte size.
- [x] **T12.** Create `.github/workflows/publish-patch.yml` (triggers on `v*` tags, runs `build_patch.py` on `ubuntu-latest` in ~15 s, publishes GitHub Release) and `.github/workflows/build-exe.yml` (triggers on `runtime-v*` tags or manual dispatch, builds thin `RobloxMultiManager.exe` on `windows-latest` and attaches to Release).

### Phase 5: Tests & Documentation
- [x] **T13.** Add `tests/test_updater.py`:
  - Semantic version parsing & comparison (`1.0.0` vs `1.1.0` vs `1.10.0`).
  - Manifest decision matrix: `up_to_date`, `patch_available`, `exe_required` (when `min_runtime_version > RUNTIME_VERSION`), malformed/network error.
  - Security tests: rejects non-HTTPS URLs, rejects untrusted domains, rejects SHA-256 mismatch, rejects Zip-Slip (`../evil.py`) and disallowed extensions (`.exe`/`.bat` inside patch zip).
  - Atomic patch install + `active.json` state + **boot-crash auto-rollback** (2 failed boots roll back cleanly to `prev_dir`, healthy boot clears `pending_verify`).
  - `scripts/build_patch.py` round-trip test verifying generated zip & manifest SHA-256 match and exclude `tests/` & secrets.
- [x] **T14.** Run full `pytest -q` suite + UI smoke test verifying **Settings → App Update** card in Light/Dark themes and startup check queue handling.
- [x] **T15.** Update `README.md` with an **In-App Updates & Releasing** section explaining how users update in-app and how to publish a new patch in one git tag.

---

## 7. Security & Reliability Notes

| Concern | Mitigation |
|---|---|
| **Tampered download / MITM** | HTTPS-only, strict GitHub host allowlist, and mandatory SHA-256 verification before extracting or swapping. |
| **Broken Python patch crashes on launch** | `bootstrap.py` wraps `main.main()` and tracks `pending_verify` + `boot_attempts`; any crash before `App` boots rolls back automatically to the previous version or built-in fallback. |
| **Mutex conflict during restart** | Clean restart releases `ROBLOX_singletonMutex` and waits briefly (using the existing `_acquire_mutex_with_retry`) before the relaunched process acquires it. |
| **Windows Store Python vs Frozen `.exe`** | Updater paths resolve under `storage.DATA_DIR / "updates"`, staying consistent with `accounts.json` and never touching `cookies.vault`. |
