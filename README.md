# Roblox Multi-Account Manager

A small Windows desktop app (Python + tkinter) to store several Roblox accounts
and launch 2–3 of them at the same time, each in its own Roblox client.

## Setup

Requirements: Windows 10/11, Python 3.10+, Roblox installed (open any game once from the website so the `roblox-player:` protocol is registered).

```powershell
cd d:\App-EXE\Muti_Roblox
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Always use the venv's Python (`.venv\Scripts\python.exe main.py`) so the right packages are used.

### Run or build the standalone `.exe`

A packaged executable is built at `dist\RobloxMultiManager.exe` (or `RobloxMultiManager.exe` in the project root). It stores `accounts.json` in the same folder as the `.exe`.

To rebuild it yourself:

```powershell
.venv\Scripts\pip.exe install pyinstaller
.venv\Scripts\pyinstaller.exe --noconfirm --clean --onefile --windowed --name "RobloxMultiManager" --icon "assets\icon.ico" --add-data "assets;assets" --hidden-import "win32crypt" main.py
```

## Usage

1. **Close all Roblox windows** before starting the app. If clients are open, the app offers to close them, because it must create `ROBLOX_singletonMutex` *before* any client does.
2. **Add** an account: a label plus the `.ROBLOSECURITY` cookie (browser DevTools → Application → Cookies → `https://www.roblox.com`). The app validates it right away and shows the username.
3. Enter a **Place ID** (the number in `roblox.com/games/<placeId>/...`). Recent IDs are remembered in the dropdown.
4. Click **Launch selected** or **Launch all**. Accounts start one by one, ~10 s apart.
5. Status per account: `Idle` → `Launching` → `Running` (or `Error`, with the reason in the log).
6. **Close all Roblox clients** force-closes every `RobloxPlayerBeta.exe`.
7. Keep the app open while playing — closing it releases the mutex, and newly started clients will close the others.

## Security

- Cookies are encrypted with **Windows DPAPI** (`CryptProtectData`, plus an app-specific entropy value). `accounts.json` only holds the encrypted blobs.
- Cookies are never logged and are shown masked (`****abcd`) in the UI.
- `accounts.json` is in `.gitignore`. Never share it.

DPAPI limits to be aware of:
- Tied to your **Windows user and PC**. Copying `accounts.json` to another PC/user, or reinstalling Windows, makes it unreadable — re-add the accounts.
- Other programs running **as your user** could still decrypt it. It protects against file theft, not malware on your account.
- A `.ROBLOSECURITY` cookie is full account access. Anyone who has it can log in as you. Log out of the browser session ("Log out of all other sessions") to invalidate a leaked cookie.

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| "Invalid or expired cookie (401)" | Cookie was logged out or rotated. Get a fresh one and **Edit** the account. |
| "Rate limited (429)" | Too many requests. Wait a minute; avoid validating/launching repeatedly. |
| "Network error" | No internet, firewall, or proxy blocking `*.roblox.com`. |
| "Roblox is not installed" | Install Roblox, then launch any game from the website once. Check `HKEY_CLASSES_ROOT\roblox-player\shell\open\command` exists. |
| "Mutex already held" warning at startup | A Roblox client (or another multi-instance tool) was running before the app. Close everything Roblox, then restart the app. |
| Only one client stays open; launching a new one closes the previous | Mutex trick not working — see below. |
| Status goes `Running` then `Idle` immediately | Roblox sometimes restarts itself during an update. Wait until the update finishes and launch again. |
| Client opens but shows the home page / not logged in | Launch URL format changed — see below. |

### When a Roblox update breaks multi-instance

Roblox can change the single-instance check at any time.

- **Mutex name changed:** edit `MUTEX_NAME` in [`mutex.py`](mutex.py). Find the current name with Sysinternals **Process Explorer**: select `RobloxPlayerBeta.exe` → View → Lower Pane → Handles, look for a `Mutant` handle containing `singleton`.
- **Roblox now uses a different mechanism** (e.g. checks other handles/events): the mutex trick alone will no longer work; check community multi-instance projects for the current method.

### When the launch format changes

The URL is built in `build_launch_url()` in [`launcher.py`](launcher.py):

```
roblox-player:1+launchmode:play+gameinfo:<ticket>+launchtime:<ms>
  +placelauncherurl:<url-encoded PlaceLauncher.ashx?request=RequestGame&placeId=...>
  +browsertrackerid:<id>+robloxLocale:en_us+gameLocale:en_us+channel:
```

To see the current format, start a game from the website with Process Explorer (or Task Manager → Details → "Command line" column) open and compare the `RobloxPlayerBeta.exe` command line with the code. Update the keys / `PLACE_LAUNCHER` URL accordingly.

If the auth ticket step fails (`No rbx-authentication-ticket`), check the endpoint/headers in [`roblox_api.py`](roblox_api.py) — Roblox may require new headers (e.g. `RBXAuthenticationNegotiation`).

## Project structure

| File | Purpose |
|---|---|
| `main.py` | Entry point: startup checks, mutex, UI |
| `ui.py` | tkinter window, threaded actions, log |
| `theme.py` | Roblox-style dark theme (colours, ttk styles, dark title bar) |
| `mutex.py` | Create/hold/release `ROBLOX_singletonMutex` |
| `roblox_api.py` | CSRF token, auth ticket, user check |
| `launcher.py` | Launch URL, start client, list/close clients |
| `storage.py` | DPAPI-encrypted `accounts.json` |
