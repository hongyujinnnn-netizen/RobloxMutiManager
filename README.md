# Roblox Multi-Account Manager

A modern Windows desktop application built with Python and **CustomTkinter** for securely managing multiple Roblox accounts, launching simultaneous game clients, fast server-hopping, joining friends or saved servers, and running a built-in computer-vision **Farm** automation suite (Switch Hit, Auto Monster Hunt, Auto Fishing, and Auto Mine).

![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0078D6?style=flat-square&logo=windows)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![UI](https://img.shields.io/badge/UI-CustomTkinter%20(Dark%20%2F%20Light)-232527?style=flat-square)
![Vision](https://img.shields.io/badge/Automation-OpenCV%20%2B%20Win32%20SendInput-10B981?style=flat-square)

---

## Table of Contents

- [Features](#features)
- [Architecture Overview](#architecture-overview)
- [How It Works](#how-it-works)
- [Prerequisites](#prerequisites)
- [Installation & Running](#installation--running)
  - [Run from Source](#run-from-source)
  - [Build Standalone Executable (`.exe`)](#build-standalone-executable-exe)
  - [Running Tests](#running-tests)
- [Usage Guide](#usage-guide)
  - [1. Startup & Mutex Acquisition](#1-startup--mutex-acquisition)
  - [2. Adding & Managing Accounts](#2-adding--managing-accounts)
  - [3. Switching Games & Server Modes](#3-switching-games--server-modes)
  - [4. Server Hop, Rejoin, Friends & Saved Servers](#4-server-hop-rejoin-friends--saved-servers)
  - [5. Farm Automation Engine](#5-farm-automation-engine)
  - [6. Hotkey Config & Fast Respawn](#6-hotkey-config--fast-respawn)
  - [7. Appearance & Christmas Theme](#7-appearance--christmas-theme)
  - [8. In-App Updates & Releasing](#8-in-app-updates--releasing)
- [Security & Data Storage](#security--data-storage)
- [Troubleshooting](#troubleshooting)
  - [Common Issues](#common-issues)
  - [When a Roblox Update Breaks Multi-Instance or Launching](#when-a-roblox-update-breaks-multi-instance-or-launching)
- [Project Structure](#project-structure)

---

## Features

- **True Multi-Instance Launching** — Acquires `ROBLOX_singletonMutex` before any client starts so multiple `RobloxPlayerBeta.exe` processes run side by side.
- **Smart Server Modes** — Join via **Auto**, **Random**, **Lowest**, or **Same** (places all launched accounts into one shared public server with enough free slots).
- **Fast Server Hop & Rejoin** — Hop running/selected accounts to a new non-full public server using persistent HTTP keep-alive sessions, cached `x-csrf-token` 1-POST auth tickets, parallel 3-wide `gamejoin` probing (`UdmuxEndpoints` verification to prevent Error Code `279`), background standby pre-verification, a 20-server anti-bounce visited history, direct Win32 process termination, and direct `RobloxPlayerBeta.exe` launching.
- **Join Friends** — Browse any account's Roblox friends list with live presence, batched avatar headshots, an **In-Game only** filter, friend/game search, and one-click server joining.
- **Saved Games & Saved Servers** — Add Roblox games in **Settings → Games** to switch between them from the top command bar (with live game icons, titles, active players, and votes), and bookmark `Place ID` + `Server Job ID` entries (auto-filled from a running account or local Roblox logs) under **Saved servers**.
- **Built-In Farm Automation Suite** — Computer-vision and Win32 hardware scan-code automation engine supporting:
  - **Switch Hit** — High-speed hotbar slot cycling (`1`–`0`) via keyboard scan codes or auto-detected hotbar coordinates, with optional concurrent **Auto Monster** hunting (Approach → Engage → Kill → Next, Smart Camera, wall-stuck recovery, and No-Go landmark/portal avoidance) or tethered 8-way **Random** patrol.
  - **Fishing** — Automated *Hold Cast → Detect `"Click Fast!"` / `"Tap Fast!"` → Rapid Burst → Cooldown* loop with failure banner detection (`"It got away..."`, `"Cast into the water!"`) and zero-dependency Windows 10/11 WinRT OCR caught-item tracking.
  - **Auto Mine** — Single-frame highlighted ore detection (invariant to mineral color and resolution), approach & mining timer with optional early leave on break, Smart Camera sweeping, and wall-stuck escape.
  - **Safety & Anti-AFK** — Roblox focus guard, auto-focus on start, configurable Anti-AFK (`Space` by default), PID window targeting, and live telemetry stats.
- **Hotkey Config Center & Fast Respawn** — Live-rebindable global shortcuts in **Settings → Hotkey Config** (`Start / Stop Farm`, `Emergency Stop`, `Fast Respawn`, `Hop Server`, `Rejoin Server`) with modifier chords (`Ctrl+H`, `Alt+F5`), optional double-press safety, topmost in-game HUD banners, and automatic conflict/overlap protection.
- **Encrypted Credential Vault** — `.ROBLOSECURITY` cookies are encrypted with Windows DPAPI and a per-user random 32-byte key stored in Windows Credential Manager—never saved in plaintext or in `accounts.json`.
- **Hybrid In-App Updates (No `.exe` Rebuild)** — Check for and apply fast `~150 KB` Python/asset patches in **Settings → App Update** with HTTPS GitHub host allowlist, SHA-256 verification, Zip-Slip protection, and automatic boot-crash rollback, while supporting full `.exe` upgrades only when binary dependencies change.
- **Modern Desktop UI** — CustomTkinter **Light**, **Dark**, and **Christmas** ("Holiday") themes (with Windows dark title bar, Per-Monitor V2 DPI awareness, procedural Pillow pine garland, snow caps, holly sprigs, candy-cane event progress bar, Santa-hat avatars, and optional twinkling lights), sidebar **Mutex & Client Summary** card, configurable **Event Countdown** card (`All eggs reset`), live **Activity** log, masked cookie display (`****abcd`), and account context menus.

---

## Architecture Overview

```mermaid
flowchart TD
    Boot["bootstrap.py (Thin Runtime .exe)"] -->|"Loads verified patch or app_builtin"| Main["main.py (DPI, Mutex, Storage, Boot)"]
    Main --> Mutex["mutex.py (ROBLOX_singletonMutex)"]
    Main --> Storage["storage.py (accounts.json + DPAPI cookies.vault)"]
    Main --> UI["ui.py + theme.py (CustomTkinter Desktop UI)"]

    UI --> Launch["launcher.py + roblox_api.py (Auth Tickets, Fast Hop, Friends, Win32 PIDs)"]
    UI --> FarmView["farm_view.py (Farm UI Panel)"]
    UI --> Updater["core/updater.py (SHA-256 Hot-Patch / EXE Updater)"]

    FarmView --> FarmCtrl["farm_controller.py (Thread-Safe Adapter)"]
    FarmCtrl --> Engine["core/engine.py (FarmEngine)"]
    FarmCtrl --> Hotkeys["core/hotkeys.py + hotkey_registry.py + keybinds.py"]
    UI --> Respawn["core/respawn.py (Fast Esc -> R -> Enter)"]

    Engine --> Vision["Vision: capture.py, fishing.py, mining.py, hunt.py, navigation.py, hotbar.py, matcher.py"]
    Engine --> Input["core/input_controller.py (Win32 SendInput Scan Codes)"]
    Engine --> WinMgr["core/window_manager.py (HWND / PID Focus & Rects)"]
```

---

## How It Works

1. **Singleton Mutex (`mutex.py`)**: On startup, Roblox checks whether the named Windows mutex `ROBLOX_singletonMutex` already exists. By creating and holding this mutex first, every Roblox client launched afterward sees an existing owner and stays open instead of closing older instances.
2. **Authentication Ticket (`roblox_api.py`)**: For each account launch, the app reuses a pooled HTTP keep-alive session and cached `x-csrf-token` to request a one-time `rbx-authentication-ticket` using the account's `.ROBLOSECURITY` cookie. The raw cookie is never passed on the command line or written to URLs.
3. **Protocol / Direct Launch (`launcher.py`)**: Builds a `roblox-player:` launch payload (`RequestGame` or `RequestGameJob` for a specific `jobId`) and launches `RobloxPlayerBeta.exe` directly (resolved from the Windows Registry) or via the `roblox-player:` URI handler.
4. **Process & Window Correlation (`launcher.py`, `core/window_manager.py`)**: Tracks `RobloxPlayerBeta.exe` PIDs via Win32 `CreateToolhelp32Snapshot` and filters out `--launch-to-tray` and `--crashhandler` processes via `NtQueryInformationProcess`, correlating windows for live status, targeting, and focus checks.
5. **Hardware Scan-Code Input & Vision (`core/`)**: Because Roblox Player uses DirectInput/RawInput, `core/input_controller.py` sends Win32 `SendInput` hardware scan codes (`KEYEVENTF_SCANCODE`) and a 1 px mouse wiggle before clicks, paired with high-speed `mss` screen capture and OpenCV/NumPy detectors.

---

## Prerequisites

- **OS:** Windows 10 or Windows 11 (`win32` only; relies on Windows DPAPI, Credential Manager, Registry, Win32 APIs, and WinRT OCR).
- **Python:** Python 3.10 or higher (if running from source).
- **Roblox Client:** Installed and launched at least once from the Roblox website so the `roblox-player:` URL protocol is registered in the Windows Registry.

---

## Installation & Running

### Run from Source

```powershell
cd d:\App-EXE\Muti_Roblox
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

> **Tip:** Always run with the virtual environment's interpreter (`.venv\Scripts\python.exe main.py`) so `customtkinter`, `requests`, `pywin32`, `opencv-python`, `mss`, and `pynput` resolve correctly.

### Build Standalone Executable (`.exe`)

The repository includes [`packaging/RobloxMultiManager.spec`](packaging/RobloxMultiManager.spec), configured as a thin-runtime PyInstaller bundle (`bootstrap.py` entry point) with the app icon, `app_builtin/` fallback snapshot, bundled `assets/`, and all required hidden imports:

```powershell
.venv\Scripts\pip.exe install pyinstaller
.venv\Scripts\pyinstaller.exe --noconfirm --clean packaging/RobloxMultiManager.spec
```

The compiled executable is output to `dist\RobloxMultiManager.exe`.

### Running Tests

Automated tests cover fast server hopping, fishing detection/OCR, monster hunting, auto mining, No-Go landmark avoidance, hotkeys/keybinds, and the updater:

```powershell
.venv\Scripts\pip.exe install pytest
.venv\Scripts\pytest.exe
```

---

## Usage Guide

### 1. Startup & Mutex Acquisition

- **Close all Roblox windows** before opening the app. If `RobloxPlayerBeta.exe` is already running, the app prompts to close existing clients so it can claim `ROBLOX_singletonMutex` cleanly.
- Check the summary card in the bottom-left sidebar:
  - **`Mutex held`** — Multi-instance is active and ready.
  - Shows a live **`X of Y clients running`** counter and progress bar, plus the **`All eggs reset`** event countdown timer directly above it.
- **Keep the app open while playing.** Closing it releases the mutex, which causes newly launched Roblox clients to close existing ones.

### 2. Adding & Managing Accounts

1. Click **`+ Add account`** in the **Accounts** view and enter a display **Label** and your **`.ROBLOSECURITY`** cookie (found in browser DevTools → *Application* → *Cookies* → `https://www.roblox.com`).
2. The app immediately validates the cookie against `users.roblox.com` and fetches your Roblox username and avatar headshot.
3. Use the search box, toolbar buttons (**`Hop selected`**, **`Rejoin`**, **`+ Add account`**), or an account row's menu to:
   - **Launch** / **Server Hop** / **Rejoin**
   - **Save Current Server**
   - **Validate** (re-check cookie validity & refresh avatar)
   - **Edit** (leave the cookie field blank to keep the existing cookie)
   - **Remove**

### 3. Switching Games & Server Modes

Add your favorite Roblox games in **Settings → Games** using a numeric **Place ID** (e.g., `2753915549`) or a full **`roblox.com/games/<placeId>/...` URL**, then switch between them anytime from the top command bar.

Choose a **Server Mode** in the top bar before clicking **`Launch all`** (or open the split dropdown `▾` for **`Launch selected`**):

| Mode | Behavior |
|---|---|
| **Auto** | Uses Roblox's default matchmaking (`RequestGame`). |
| **Random** | Picks a random verified, non-full public server for each account. |
| **Lowest** | Picks from the least-populated verified public servers (spreads accounts into quieter servers). |
| **Same** | Finds one verified public server with enough open slots for all accounts in the launch queue and places every account into that same `jobId`. |

Account statuses transition through: `Idle` → `Launching` → `Running` (or `Error`, with details printed in the **Activity** view).

### 4. Server Hop, Rejoin, Friends & Saved Servers

- **Server Hop**: Moves selected (or running/all) accounts to a different verified public server for the active Place ID, avoiding recently visited servers.
- **Rejoin**: Relaunches selected (or running/all) accounts back into their last recorded `jobId`.
- **Join friends**: Open the **Join friends** tab, pick an account, filter by **In-Game only** or search by friend/game name, and click to join a friend's active server.
- **Saved servers**: Open **Saved servers** and save a server name, Place ID, and Job ID (auto-filled from an active account or local Roblox session log when available) to rejoin bookmarked servers in one click.

### 5. Farm Automation Engine

Open the **Farm** tab to configure and run computer-vision automation against a Roblox window. You can pin automation to a specific client PID under **Settings → Farm Target Window**.

| Task Mode | What It Does | Key Options & Presets |
|---|---|---|
| **Switch Hit** | Cycles selected hotbar slots (`1`–`0`, default skips `2`) via keyboard scan codes or auto-detected hotbar coordinates. | Hit modes (**Click at Cursor**, **Click Window Center**, **Switch Only**); speed presets (`Fast`, `Normal`, `Slow`); concurrent **Auto Move**: **Off**, **Auto Monster** (Approach → Engage → Kill → Next, Smart Camera, wall-stuck escape, and No-Go landmark/portal avoidance), or **Random** (tethered 8-way patrol). |
| **Fishing** | Runs the *Hold Cast → Detect `"Click Fast!"` / `"Tap Fast!"` → Rapid Click Burst → Cooldown* loop. | Presets (`Fast`, `Balanced`, `Safe`), custom cast `(X, Y)`, built-in **Test Click Fast** check, automatic `"It got away..."` / `"Cast into the water!"` banner detection (auto-stops after 3 water misses), and Windows WinRT OCR caught-item log. |
| **Auto Mine** | Detects highlighted ore mounds, walks into mining range, waits for the ore to break, and moves to the next ore. | Mining wait presets (`2s`, `2.5s`, `3s`, or custom), **Early leave on break**, Smart Camera sweeping, wall-stuck recovery, and **Test Ore Detection** check. |

- **Safety & Anti-AFK**: Includes **Only when Roblox focused**, **Auto-focus Roblox on start**, and **Anti-AFK** (default `Space` every 600 s). All Farm settings are automatically persisted to `data/profiles/farm_default.json`.
- **Live Telemetry**: Displays active state, elapsed time, swings/loops, hits/sec, kills & average TTK, fishing catches & caught item history, and ores mined.

### 6. Hotkey Config & Fast Respawn

Open **Settings → Hotkey Config** (the top card in Settings) to configure every global keyboard shortcut in one place. Changes apply live with no restart.

| Action | Default | Trigger | Scope | Notes |
|---|---|---|---|---|
| **Start / Stop Farm** | `F6` | Press | Global | Toggles the Farm engine; button labels update dynamically |
| **Emergency Stop** | `F8` | Press | Global | Always enabled for safety (cannot be disabled or unbound) |
| **Fast Respawn** | `Shift` | Tap alone (≤ 350 ms) | Roblox focused | Sends `Esc → R → Enter` hardware scan codes; pauses/resumes Farm |
| **Hop Server** | `F5` | Press (optional Double-press) | Roblox focused | Hops the focused Roblox window's account (or selected/running accounts) |
| **Rejoin Server** | *(unbound)* | Press (optional Double-press) | Roblox focused | Rejoins the focused Roblox window's account back into its last server |

- **Rebinding & Chords**: Click any key chip (or `✎`) and press a key or modifier combo (e.g. `Ctrl+H`, `Alt+F5`). Press `Esc` to cancel, or `Backspace`/`Delete` to unbind. Click **Reset all** to restore defaults.
- **In-game HUD & Optional Double-press**: Pressing the Hop/Rejoin hotkey inside Roblox displays a non-focus-stealing topmost HUD banner over Roblox for immediate feedback. You can check **Double-press** to require two presses within 750 ms, or expand `▸` to switch the hop target (**Focused window** vs **Selected / running**) and adjust the cooldown (default 4 s).
- **Automatic overlap protection**: Duplicate bindings between enabled actions, system shortcuts (`Alt+F4`, `Alt+Tab`, `Ctrl+Esc`, `Ctrl+Alt+Del`, `Win+*`), bare Roblox reserved/movement keys (`W`/`A`/`S`/`D`/`Space`/arrows/`I`/`O`/`/`/`Tab`/`F9`/`F11`/`Backspace`/`` ` ``/`Shift+WASD`), bare respawn keys (`Esc`/`R`/`Enter`), Farm hotbar slots (`1`–`0`), and Farm Anti-AFK / screen-rule keys are blocked. Any conflicting hotkey is highlighted in red and automatically disabled until changed.
- **Notes**:
  - If the Roblox `Esc` menu is already open when triggering Fast Respawn, `Esc` closes the menu instead of respawning.
  - When using `Shift` for Fast Respawn, disable **Shift Lock Switch** in Roblox settings or rebind to another key.
  - If Farm is running on the window you hop from, Farm stops automatically before the hop begins.

### 7. Appearance & Christmas Theme

Open **Settings → Appearance** to switch between **Light**, **Dark**, and **🎄 Christmas**:

- **Light ↔ Dark** switches live with no restart.
- **🎄 Christmas** applies the festive evergreen dark palette with a top pine garland and lights, snow caps on cards and primary buttons, holly sprigs, a dashed candy-cane active nav pill, a gold server-mode highlight with bow, a candy-cane event countdown bar, and Santa-hat / holly-wreath avatars. Switching into or out of Christmas prompts for a quick clean restart so every widget adopts the new skin cleanly.
- Enable **Twinkling lights (Christmas only)** to gently animate the top garland lights.

### 8. In-App Updates & Releasing

Open **Settings → App Update** to check your current App & Runtime versions, toggle **Auto-check for updates on startup**, or click **Check for updates** and **Update & Restart**.

- **Fast Python patches (no `.exe` rebuild):** Most updates ship a `~150 KB` `app_patch_<version>.zip` downloaded over HTTPS from allowlisted GitHub hosts, verified by SHA-256 and Zip-Slip checks, and loaded by the thin `.exe` bootstrapper (`bootstrap.py`) from `%LOCALAPPDATA%\RobloxMultiManager\updates\`. Your `accounts.json` and `cookies.vault` are never touched, and any patch that fails to start cleanly automatically rolls back to the previous working version.
- **Publishing a new Python update (developer):**
  1. Bump `APP_VERSION` in [`version.py`](version.py) (e.g. `"1.1.0"`).
  2. Commit and push a `v*` tag: `git tag v1.1.0 && git push origin main --tags`.
  3. GitHub Actions ([`.github/workflows/publish-patch.yml`](.github/workflows/publish-patch.yml)) builds `app_patch_1.1.0.zip` + `update_manifest.json` in ~15 seconds and publishes the GitHub Release (or run `python scripts/build_patch.py` locally).
- **Publishing a new Runtime `.exe` (only when `requirements.txt` changes):**
  1. Bump both `RUNTIME_VERSION` (in [`version.py`](version.py) and `EMBEDDED_RUNTIME_VERSION` in [`bootstrap.py`](bootstrap.py)) and `APP_VERSION`.
  2. Push a `runtime-v*` tag to trigger [`.github/workflows/build-exe.yml`](.github/workflows/build-exe.yml) (or run PyInstaller locally with [`packaging/RobloxMultiManager.spec`](packaging/RobloxMultiManager.spec)).

---

## Security & Data Storage

Sensitive credentials and non-sensitive configuration are strictly separated under `%LOCALAPPDATA%\RobloxMultiManager\`:

| Artifact | Location | Contents & Protection |
|---|---|---|
| **Metadata** | `%LOCALAPPDATA%\RobloxMultiManager\accounts.json` | Labels, usernames, user IDs, recent places, saved games, saved servers, hotkeys, event timer, and UI theme. Contains **zero** cookie data. |
| **Cookie Vault** | `%LOCALAPPDATA%\RobloxMultiManager\cookies.vault` | Opaque binary vault encrypted with **Windows DPAPI** (`CryptProtectData`). |
| **Vault Entropy Key** | Windows Credential Manager (`RobloxMultiManager::VaultKey`) | Per-user random 32-byte key generated on first run; never hardcoded in source or written to disk. |
| **Farm Profile** | `data/profiles/farm_default.json` | Active task mode, Switch Hit / Fishing / Auto Mine configurations, and safety/Anti-AFK settings. |
| **Patch Cache** | `%LOCALAPPDATA%\RobloxMultiManager\updates\` | Verified hot-patch snapshots and `active.json` rollback state (isolated from credentials). |

> **Legacy Migration:** If an older v1 `accounts.json` exists next to the script/executable, the app automatically migrates its DPAPI cookies into `cookies.vault` on startup.

### Important Security Notes

- **User & Machine Bound:** DPAPI encryption is tied to your Windows user account and machine. Moving `cookies.vault` to another PC or reinstalling Windows makes it unreadable—simply re-add your accounts.
- **Same-User Threat Model:** DPAPI protects against offline file theft, not malicious software running under your own Windows user session.
- **Cookie Sensitivity:** A `.ROBLOSECURITY` cookie grants full access to a Roblox account. Never share `cookies.vault` or paste cookies publicly. If a cookie is ever exposed, use **Log out of all other sessions** in Roblox Account Settings to invalidate it immediately.

---

## Troubleshooting

### Common Issues

| Symptom | Likely Cause & Fix |
|---|---|
| `Invalid or expired cookie (401)` | Cookie was invalidated or rotated. Grab a fresh `.ROBLOSECURITY` cookie and **Edit** the account. |
| `Rate limited by Roblox (429)` | Too many API requests in a short period. Wait a minute before validating or launching again. |
| `Network error` | Internet disconnected, or a firewall/VPN/proxy is blocking `*.roblox.com`. |
| `Roblox is not installed` | Install Roblox and launch any game once from the browser. Verify `HKEY_CLASSES_ROOT\roblox-player\shell\open\command` exists. |
| `Mutex already held` warning at startup | A Roblox client or another multi-instance tool was already open. Close all Roblox processes and restart this app. |
| Launching a second client closes the first | Another process held the mutex first, or Roblox changed its single-instance mechanism (see below). |
| Status goes `Running` then `Idle` immediately | Roblox is applying an update and restarted itself. Wait for the update to complete and launch again. |
| Client opens to home screen / not logged in | Auth ticket expired or the `roblox-player:` launch URL format changed (see below). |
| Farm inputs not registering in Roblox | Ensure Roblox is focused (or enable **Auto-focus Roblox on start**), check that your target PID matches in **Settings → Farm Target Window**, and confirm Windows DPI scaling isn't overridden in Compatibility settings. |

### When a Roblox Update Breaks Multi-Instance or Launching

Roblox occasionally updates its client startup behavior:

- **Mutex name changed:** Update `MUTEX_NAME` in [`mutex.py`](mutex.py). You can inspect the active `Mutant` handle on `RobloxPlayerBeta.exe` using Sysinternals **Process Explorer** (*View → Lower Pane → Handles*).
- **Launch URL format changed:** Inspect `build_launch_url()` in [`launcher.py`](launcher.py) and compare it against a live `RobloxPlayerBeta.exe` command line (visible in Task Manager → *Details* → *Command line* column, or Process Explorer) when launching a game from the Roblox website.
- **Auth ticket endpoint/headers changed:** Check `get_csrf_token()` and `get_auth_ticket()` in [`roblox_api.py`](roblox_api.py) if Roblox rejects ticket requests.

---

## Project Structure

```text
Muti_Roblox/
├── bootstrap.py               # Thin .exe entry point & auto-rollback hot-patch loader
├── main.py                    # DPI setup, platform/install checks, mutex claim, storage load, UI boot
├── ui.py                      # Main CustomTkinter UI (Accounts, Join friends, Saved servers, Activity, Settings)
├── theme.py                   # Light/Dark/Christmas design tokens, Windows dark title bar, Pillow icons & smooth scroll
├── theme_xmas.py              # Procedural Pillow Christmas decorations (garland, snow caps, holly, Santa hats, candy bar)
├── farm_view.py               # Farm tab UI (Switch Hit, Fishing, Auto Mine, safety & live telemetry)
├── farm_controller.py         # Thread-safe adapter between Farm UI, FarmEngine, and global hotkeys
├── mutex.py                   # Win32 CreateMutexW / ReleaseMutex wrapper for ROBLOX_singletonMutex
├── roblox_api.py              # Pooled Roblox API client (CSRF cache, auth tickets, server probing, friends, games)
├── launcher.py                # Place ID parser, direct/URI launcher, Win32 PID & log session tracking
├── storage.py                 # Split storage: accounts.json + DPAPI cookies.vault + Credential Manager key
├── version.py                 # App & runtime semver metadata and GitHub release URLs
├── packaging/RobloxMultiManager.spec  # Thin-runtime PyInstaller build specification
├── requirements.txt           # Python dependencies (requests, pywin32, customtkinter, pillow, mss, numpy, opencv-python, pynput)
├── core/
│   ├── engine.py              # Multi-threaded FarmEngine orchestrator
│   ├── models.py              # Dataclasses & configs (SwitchHit, Fishing, AutoMine, FarmRule, AppSettings)
│   ├── navigation.py          # 160x90 ObstacleMap, MonsterDetector, WallStuckHelper, No-Go Landmark avoidance
│   ├── hunt.py                # Offline-testable Auto Monster HuntStateMachine
│   ├── mining.py              # Single-frame OreDetector & MineStateMachine
│   ├── fishing.py             # ClickFastDetector, failure banner & item detectors, Windows WinRT OCR worker
│   ├── hotbar.py              # Roblox bottom hotbar geometry scaling & slot-digit auto-detection
│   ├── matcher.py             # OpenCV template matching & RGB color blob matcher
│   ├── capture.py             # Fast thread-local mss screen capture with Pillow fallback
│   ├── input_controller.py    # Win32 SendInput DirectInput hardware scan-code keyboard & mouse controller
│   ├── window_manager.py      # Roblox HWND/PID detection, focus helpers & multi-monitor client rects
│   ├── hotkey_registry.py     # Central registry & persistence for all configurable hotkey actions
│   ├── hotkeys.py             # pynput global hotkey engine (press, tap, chord, double-press)
│   ├── keybinds.py            # Key normalization & automatic conflict/overlap validator
│   ├── respawn.py             # Fast Respawn service (Esc -> R -> Enter scan-code sequence)
│   ├── updater.py             # Hybrid in-app updater (HTTPS allowlist, SHA-256, Zip-Slip guard, rollback)
│   ├── storage.py             # Farm profile JSON load/save
│   └── paths.py               # Active app directory, asset & template path resolution
├── data/profiles/             # Persisted Farm profiles (farm_default.json)
├── scripts/build_patch.py     # Builds app_patch_<version>.zip and update_manifest.json
├── assets/                    # Application icons and logos (icon.ico, logo.png, header_logo.png)
├── .github/workflows/         # GitHub Actions CI/CD (publish-patch.yml, build-exe.yml)
└── tests/                     # 8 pytest suites + offline video/image detector replay harnesses & fixtures
```
