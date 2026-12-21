# Roblox Multi-Account Manager

A lightweight Windows desktop application built with Python and `tkinter` for securely managing multiple Roblox accounts, launching simultaneous game clients, server-hopping, and joining shared or saved server instances.

![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0078D6?style=flat-square&logo=windows)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![UI](https://img.shields.io/badge/UI-Tkinter%20(Dark%20%2F%20Light)-232527?style=flat-square)

---

## Table of Contents

- [Features](#features)
- [How It Works](#how-it-works)
- [Prerequisites](#prerequisites)
- [Installation & Running](#installation--running)
  - [Run from Source](#run-from-source)
  - [Build Standalone Executable (`.exe`)](#build-standalone-executable-exe)
- [Usage Guide](#usage-guide)
  - [1. Startup & Mutex Acquisition](#1-startup--mutex-acquisition)
  - [2. Adding & Managing Accounts](#2-adding--managing-accounts)
  - [3. Launching & Server Modes](#3-launching--server-modes)
  - [4. Server Hop, Rejoin & Saved Servers](#4-server-hop-rejoin--saved-servers)
  - [5. Hotkey Config](#5-hotkey-config)
  - [6. In-App Updates & Releasing](#6-in-app-updates--releasing)
- [Security & Data Storage](#security--data-storage)
- [Troubleshooting](#troubleshooting)
  - [Common Issues](#common-issues)
  - [When a Roblox Update Breaks Multi-Instance or Launching](#when-a-roblox-update-breaks-multi-instance-or-launching)
- [Project Structure](#project-structure)

---

## Features

- **True Multi-Instance Launching** — Acquires `ROBLOX_singletonMutex` before any client starts so multiple `RobloxPlayerBeta.exe` processes can run side by side.
- **Smart Server Modes** — Join via **Auto (Default)**, **Random Server**, **Lowest Players**, or **Same Server** (places all launched accounts into one shared public server with enough free slots).
- **Fast Server Hop & Rejoin** — Hop running/selected accounts to a new non-full public server using persistent HTTP keep-alive sessions, cached `x-csrf-token` 1-POST tickets, parallel ticket + 3-wide `gamejoin` probing, background standby pre-verification, a 20-server anti-bounce visited history, direct Win32 process termination, and direct `RobloxPlayerBeta.exe` launching.
- **Saved Servers** — Bookmark a `Place ID` + `Server Job ID` (auto-filled from an active account or entered manually) and join it later in one click.
- **Server Joinability Verification** — Pre-checks candidate public servers via Roblox's `gamejoin` API (`UdmuxEndpoints` check) to avoid dead servers and Error Code `279`.
- **Encrypted Credential Vault** — `.ROBLOSECURITY` cookies are encrypted with Windows DPAPI and a per-user random 32-byte key stored in Windows Credential Manager—never saved in plaintext or in `accounts.json`.
- **Live Process Tracking** — Detects newly spawned `RobloxPlayerBeta.exe` PIDs, ignores background tray/crash-handler processes, monitors running clients, and provides a one-click **Close all** action.
- **Hotkey Config Center** — Manage and rebind all global shortcuts in **Settings → Hotkey Config** (Start/Stop Farm, Emergency Stop, Fast Respawn, Hop Server, and Rejoin Server) with modifier chord support (`Ctrl+H`, `Alt+F5`), double-press safety for server hops, and automatic overlap detection.
- **Hybrid In-App Updates (No `.exe` Rebuild)** — Check for and apply fast `~150 KB` Python/asset patches in **Settings → App Update** with SHA-256 verification and automatic crash rollback, while seamlessly supporting full `.exe` upgrades only when new binary dependencies are added.
- **Modern UI** — Dark and Light themes (with Windows dark title bar support), account context menu (right-click), masked cookie display (`****abcd`), and a timestamped activity log.

---

## How It Works

1. **Singleton Mutex (`mutex.py`)**: On startup, Roblox checks whether the named Windows mutex `ROBLOX_singletonMutex` already exists. By creating and holding this mutex first, every Roblox client launched afterward sees an existing owner and stays open instead of terminating older instances.
2. **Authentication Ticket (`roblox_api.py`)**: For each account launch, the app fetches an `x-csrf-token` and requests a one-time `rbx-authentication-ticket` using the account's `.ROBLOSECURITY` cookie. The raw cookie is never passed on the command line or written to URLs.
3. **Protocol Launch (`launcher.py`)**: Builds a `roblox-player:` URI (with either `RequestGame` or `RequestGameJob` when targeting a specific `jobId`) and launches it via `os.startfile`, spacing sequential launches ~10 seconds apart so each client initializes cleanly.
4. **Process Correlation (`launcher.py`)**: Tracks `RobloxPlayerBeta.exe` PIDs before and after launch (filtering out `--launch-to-tray` and `--crashhandler` via `NtQueryInformationProcess`) and verifies the window appears.

---

## Prerequisites

- **OS:** Windows 10 or Windows 11 (`win32` only; relies on Windows DPAPI, Credential Manager, Registry, and Win32 APIs).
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

> **Tip:** Always run with the virtual environment's interpreter (`.venv\Scripts\python.exe main.py`) so `requests` and `pywin32` resolve correctly.

### Build Standalone Executable (`.exe`)

The repository includes [`RobloxMultiManager.spec`](RobloxMultiManager.spec), configured with the app icon, bundled `assets/`, and required `pywin32` hidden imports:

```powershell
.venv\Scripts\pip.exe install pyinstaller
.venv\Scripts\pyinstaller.exe --noconfirm --clean RobloxMultiManager.spec
```

The compiled executable is output to `dist\RobloxMultiManager.exe`.

---

## Usage Guide

### 1. Startup & Mutex Acquisition

- **Close all Roblox windows** before opening the app. If `RobloxPlayerBeta.exe` is already running, the app prompts to close existing clients so it can claim `ROBLOX_singletonMutex` first.
- Check the status pill in the top-right corner:
  - **`Mutex Active`** — Multi-instance is ready.
  - **`Mutex Warning`** — Another process already holds the mutex; close all Roblox clients/managers and restart the app.
- **Keep the app open while playing.** Closing it releases the mutex, which causes newly launched Roblox clients to close existing ones.

### 2. Adding & Managing Accounts

1. Click **`+ Add account`** and enter a display **Label** and your **`.ROBLOSECURITY`** cookie (found in browser DevTools → *Application* → *Cookies* → `https://www.roblox.com`).
2. The app immediately validates the cookie against `users.roblox.com` and populates your Roblox username.
3. Use the toolbar buttons or **right-click any row** in the Accounts table to:
   - **Launch** / **Server Hop** / **Rejoin**
   - **Save Current Server**
   - **Validate** (re-check cookie validity)
   - **Edit** (double-click a row; leave the cookie field blank to keep the existing cookie)
   - **Remove**

### 3. Launching & Server Modes

Paste either a numeric **Place ID** (e.g., `2753915549`) or a full **`roblox.com/games/<placeId>/...` URL**. Recent places are saved automatically in the dropdown.

Choose a **Server Mode** before clicking **`Launch all`** or **`Launch selected`**:

| Mode | Behavior |
|---|---|
| **Auto (Default)** | Uses Roblox's default matchmaking (`RequestGame`). |
| **Random Server** | Picks a random joinable, non-full public server for each account. |
| **Lowest Players** | Picks from the least-populated joinable public servers (spreads accounts into quieter servers). |
| **Same Server** | Finds one joinable public server with enough open slots for all accounts in the launch queue and places every account into that same `jobId`. |

Account statuses transition through: `Idle` → `Launching` → `Running` (or `Error`, with details printed in the **Activity** log).

### 4. Server Hop, Rejoin & Saved Servers

- **Server Hop**: Moves selected (or running/all) accounts to a different joinable public server for the current Place ID, excluding each account's current `jobId`.
- **Rejoin**: Relaunches selected (or running/all) accounts back into their last recorded `jobId`.
- **Saved Servers**: Click **`Save Server`** to bookmark a server name, Place ID, and Job ID (auto-filled from a selected/running account when available). Select a bookmark from **SAVED SERVERS** and click **`Join Saved`** to send accounts straight to that instance.

### 5. Hotkey Config

Open **Settings → Hotkey Config** (the top card in Settings) to configure every global keyboard shortcut in one place. Changes apply live with no restart.

| Action | Default | Trigger | Scope | Notes |
|---|---|---|---|---|
| **Start / Stop Farm** | `F6` | Press | Global | Toggles the Farm engine; button labels update dynamically |
| **Emergency Stop** | `F8` | Press | Global | Always enabled for safety (cannot be disabled or unbound) |
| **Fast Respawn** | `Shift` | Tap alone (≤ 350 ms) | Roblox focused | Sends `Esc → R → Enter` hardware scan codes; pauses/resumes Farm |
| **Hop Server** | `F5` | Press (optional Double-press) | Roblox focused | Hops the focused Roblox window's account (or selected/running accounts) |
| **Rejoin Server** | *(unbound)* | Press (optional Double-press) | Roblox focused | Rejoins the focused Roblox window's account back into its last server |

- **Rebinding & Chords**: Click any key chip (or `✎`) and press a key or modifier combo (e.g. `Ctrl+H`, `Alt+F5`). Press `Esc` to cancel, or `Backspace`/`Delete` to unbind. Click **Reset all** to restore defaults.
- **In-game HUD & Optional Double-press**: Pressing the Hop/Rejoin hotkey inside Roblox displays a non-focus-stealing topmost HUD banner over Roblox so you get immediate confirmation while the new server is fetched. You can optionally check **Double-press** on the row to require two presses within 750 ms, or expand `▸` to switch the hop target (**Focused window** vs **Selected / running**) and adjust the cooldown (default 4 s).
- **Automatic overlap protection**: Duplicate bindings between enabled actions, system shortcuts (`Alt+F4`, `Alt+Tab`, `Ctrl+Esc`, `Ctrl+Alt+Del`, `Win+*`), bare Roblox reserved/movement keys (`W`/`A`/`S`/`D`/`Space`/arrows/`I`/`O`/`/`/`Tab`/`F9`/`F11`/`Backspace`/`` ` ``/`Shift+WASD`), bare respawn keys (`Esc`/`R`/`Enter`), Farm hotbar slots (`1`–`0`), and Farm Anti-AFK / screen-rule keys are blocked. Any conflicting hotkey is highlighted in red and automatically disabled until changed.
- **Notes**:
  - If the Roblox `Esc` menu is already open when triggering Fast Respawn, `Esc` closes the menu instead of respawning.
  - When using `Shift` for Fast Respawn, disable **Shift Lock Switch** in Roblox settings or rebind to another key.
  - If Farm is running on the window you hop from, Farm stops automatically before the hop begins.

### 6. In-App Updates & Releasing

Open **Settings → App Update** to check your current App & Runtime versions, toggle **Auto-check for updates on startup**, or click **Check for updates** and **Update & Restart**.

- **Fast Python patches (no `.exe` rebuild):** Most updates only ship a `~150 KB` `app_patch_<version>.zip` verified by SHA-256 and loaded by the thin `.exe` bootstrapper (`bootstrap.py`) from `%LOCALAPPDATA%\RobloxMultiManager\updates\`. Your `accounts.json` and `cookies.vault` are never touched, and any patch that fails to start automatically rolls back to the previous working version.
- **Publishing a new Python update (developer):**
  1. Bump `APP_VERSION` in `version.py` (e.g. `"1.1.0"`).
  2. Commit and push a `v*` tag: `git tag v1.1.0 && git push origin main --tags`.
  3. GitHub Actions (`.github/workflows/publish-patch.yml`) builds `app_patch_1.1.0.zip` + `update_manifest.json` in ~15 seconds and publishes the GitHub Release (or run `python scripts/build_patch.py` locally).
- **Publishing a new Runtime `.exe` (only when `requirements.txt` changes):**
  1. Bump both `RUNTIME_VERSION` (in `version.py` and `bootstrap.py`) and `APP_VERSION`.
  2. Push a `runtime-v*` tag to trigger `.github/workflows/build-exe.yml` (or run PyInstaller locally with `RobloxMultiManager.spec`).

---

## Security & Data Storage

Sensitive credentials and non-sensitive configuration are strictly separated under `%LOCALAPPDATA%\RobloxMultiManager\`:

| Artifact | Location | Contents & Protection |
|---|---|---|
| **Metadata** | `%LOCALAPPDATA%\RobloxMultiManager\accounts.json` | Labels, usernames, recent places, saved servers, and UI theme. Contains **zero** cookie data. |
| **Cookie Vault** | `%LOCALAPPDATA%\RobloxMultiManager\cookies.vault` | Opaque binary vault encrypted with **Windows DPAPI** (`CryptProtectData`). |
| **Vault Entropy Key** | Windows Credential Manager (`RobloxMultiManager::VaultKey`) | Per-user random 32-byte key generated on first run; never hardcoded in source or written to disk. |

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

### When a Roblox Update Breaks Multi-Instance or Launching

Roblox occasionally updates its client startup behavior:

- **Mutex name changed:** Update `MUTEX_NAME` in [`mutex.py`](mutex.py). You can inspect the active `Mutant` handle on `RobloxPlayerBeta.exe` using Sysinternals **Process Explorer** (*View → Lower Pane → Handles*).
- **Launch URL format changed:** Inspect `build_launch_url()` in [`launcher.py`](launcher.py) and compare it against a live `RobloxPlayerBeta.exe` command line (visible in Task Manager → *Details* → *Command line* column, or Process Explorer) when launching a game from the Roblox website.
- **Auth ticket endpoint/headers changed:** Check `get_csrf_token()` and `get_auth_ticket()` in [`roblox_api.py`](roblox_api.py) if Roblox rejects ticket requests.

---

## Project Structure

```text
Muti_Roblox/
├── main.py                   # Entry point: platform/install checks, mutex acquisition, UI boot
├── ui.py                     # Tkinter UI, worker thread queue, account/server dialogs, activity log
├── theme.py                  # Dark & Light theme palettes, ttk styling, Windows dark title bar
├── mutex.py                  # Win32 CreateMutexW / ReleaseMutex wrapper for ROBLOX_singletonMutex
├── roblox_api.py             # Roblox web API client (CSRF, auth tickets, user info, public servers, gamejoin)
├── launcher.py               # Place ID parser, roblox-player: URL builder, Win32 process & window tracking
├── storage.py                # Split storage: accounts.json + DPAPI cookies.vault + Credential Manager key
├── RobloxMultiManager.spec   # PyInstaller build specification
├── requirements.txt          # Python dependencies (requests, pywin32)
└── assets/                   # Application icons and logos (icon.ico, logo.png, header_logo.png)
```
