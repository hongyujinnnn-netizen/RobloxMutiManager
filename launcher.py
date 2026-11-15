"""Builds roblox-player: launch URLs and manages RobloxPlayerBeta processes."""
import csv
import ctypes
from ctypes import wintypes
import io
import os
import random
import re
import subprocess
import time
import uuid
import winreg
from urllib.parse import quote

PLAYER_EXE = "RobloxPlayerBeta.exe"
PLACE_LAUNCHER = "https://www.roblox.com/Game/PlaceLauncher.ashx"
_NO_WINDOW = subprocess.CREATE_NO_WINDOW
_GAME_URL_RE = re.compile(r"roblox\.com/(?:[a-z]{2}/)?games/(\d+)", re.IGNORECASE)

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_ntdll = ctypes.WinDLL("ntdll")
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_ProcessCommandLineInformation = 60


class _UNICODE_STRING(ctypes.Structure):
    _fields_ = [
        ("Length", wintypes.USHORT),
        ("MaximumLength", wintypes.USHORT),
        ("Buffer", wintypes.LPWSTR),
    ]


def _get_process_cmdline(pid: int) -> str:
    """Reads the command line of `pid` via NtQueryInformationProcess (returns '' on failure)."""
    h = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_string_buffer(8192)
        ret = wintypes.ULONG()
        status = _ntdll.NtQueryInformationProcess(
            h, _ProcessCommandLineInformation, buf, len(buf), ctypes.byref(ret)
        )
        if status != 0:
            return ""
        return _UNICODE_STRING.from_buffer(buf).Buffer or ""
    except Exception:
        return ""
    finally:
        _kernel32.CloseHandle(h)


def _is_game_process(pid: int) -> bool:
    """Excludes background Roblox tray (--launch-to-tray) and crash handlers."""
    cmd = _get_process_cmdline(pid).lower()
    if not cmd:
        # Command line can be transiently unreadable while starting; treat as candidate
        # rather than falsely dropping a running client.
        return True
    return "--launch-to-tray" not in cmd and "--crashhandler" not in cmd


def _pid_has_window(pid: int) -> bool:
    """Returns True if `pid` owns at least one visible top-level window."""
    user32 = ctypes.WinDLL("user32", use_last_error=False)
    found = False

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, _lparam):
        nonlocal found
        if user32.IsWindowVisible(hwnd):
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == pid:
                found = True
                return False
        return True

    user32.EnumWindows(_cb, 0)
    return found


class RobloxNotInstalledError(Exception):
    def __init__(self):
        super().__init__("Roblox is not installed (roblox-player: protocol not registered). Install Roblox and try again.")


def parse_place_id(raw: str) -> str | None:
    """Extracts a numeric Place ID from either a raw number or a roblox.com/games/<id> URL."""
    s = raw.strip()
    if s.isdigit():
        return s
    m = _GAME_URL_RE.search(s)
    return m.group(1) if m else None


def is_roblox_installed() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"roblox-player\shell\open\command"):
            return True
    except OSError:
        return False


def build_launch_url(ticket: str, place_id: str, job_id: str | None = None, locale: str = "en_us") -> str:
    tracker = str(random.randint(100_000_000_000, 999_999_999_999))
    if job_id:
        launcher_url = (
            f"{PLACE_LAUNCHER}?request=RequestGameJob&browserTrackerId={tracker}"
            f"&placeId={place_id}&gameId={job_id}&isPlayTogetherGame=false"
            f"&joinAttemptId={uuid.uuid4()}&joinAttemptOrigin=PlayButton"
        )
    else:
        launcher_url = (
            f"{PLACE_LAUNCHER}?request=RequestGame&browserTrackerId={tracker}"
            f"&placeId={place_id}&isPlayTogetherGame=false"
            f"&joinAttemptId={uuid.uuid4()}&joinAttemptOrigin=PlayButton"
        )
    # The URL is a '+'-separated list of key:value pairs; placelauncherurl must be fully encoded.
    parts = [
        "roblox-player:1",
        "launchmode:play",
        f"gameinfo:{ticket}",
        f"launchtime:{int(time.time() * 1000)}",
        f"placelauncherurl:{quote(launcher_url, safe='')}",
        f"browsertrackerid:{tracker}",
        f"robloxLocale:{locale}",
        f"gameLocale:{locale}",
        "channel:",
    ]
    return "+".join(parts)


def launch(ticket: str, place_id: str, job_id: str | None = None) -> None:
    if not is_roblox_installed():
        raise RobloxNotInstalledError()
    os.startfile(build_launch_url(ticket, place_id, job_id=job_id))


def get_player_pids() -> set[int]:
    out = subprocess.run(
        ["tasklist", "/FI", f"IMAGENAME eq {PLAYER_EXE}", "/FO", "CSV", "/NH"],
        capture_output=True, text=True, creationflags=_NO_WINDOW,
    ).stdout
    pids = set()
    for row in csv.reader(io.StringIO(out)):
        # When nothing matches, tasklist prints an "INFO: ..." line instead of CSV rows.
        if len(row) >= 2 and row[0].lower() == PLAYER_EXE.lower():
            pid = int(row[1])
            if _is_game_process(pid):
                pids.add(pid)
    return pids


def is_pid_running(pid: int) -> bool:
    """Returns True if `pid` is currently a running RobloxPlayerBeta.exe process."""
    out = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
        capture_output=True, text=True, creationflags=_NO_WINDOW,
    ).stdout
    for row in csv.reader(io.StringIO(out)):
        if len(row) >= 2 and row[0].lower() == PLAYER_EXE.lower() and int(row[1]) == pid:
            return True
    return False


def wait_for_new_pid(before: set[int], timeout: float = 25.0) -> int | None:
    """Returns the PID of the new Roblox game client that appeared after `before`.

    Waits briefly if a short-lived launcher/bootstrapper spawns the real game
    process and exits, preferring a surviving PID that owns a visible window.
    """
    deadline = time.time() + timeout
    first_seen_at: float | None = None
    while time.time() < deadline:
        new = get_player_pids() - before
        if new:
            for pid in sorted(new, reverse=True):
                if _pid_has_window(pid):
                    return pid
            if first_seen_at is None:
                first_seen_at = time.time()
            elif time.time() - first_seen_at >= 1.5:
                return max(new)
        else:
            first_seen_at = None
        time.sleep(0.25)
    new = get_player_pids() - before
    return max(new) if new else None


def close_client(pid: int) -> bool:
    """Force-closes a single Roblox client (and any child processes) by PID."""
    if not is_pid_running(pid):
        return False
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=_NO_WINDOW)
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if not is_pid_running(pid):
            return True
        time.sleep(0.2)
    return not is_pid_running(pid)


def close_all_clients() -> int:
    pids = get_player_pids()
    if pids:
        subprocess.run(["taskkill", "/IM", PLAYER_EXE, "/F"], capture_output=True, creationflags=_NO_WINDOW)
    return len(pids)
