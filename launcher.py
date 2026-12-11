"""Builds roblox-player: launch URLs and manages RobloxPlayerBeta processes."""
import ctypes
from ctypes import wintypes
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
_TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * wintypes.MAX_PATH),
    ]


_kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_kernel32.Process32FirstW.restype = wintypes.BOOL
_kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_kernel32.Process32NextW.restype = wintypes.BOOL
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

_ntdll.NtQueryInformationProcess.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.ULONG,
    ctypes.POINTER(wintypes.ULONG),
]
_ntdll.NtQueryInformationProcess.restype = ctypes.c_long

_user32 = ctypes.WinDLL("user32", use_last_error=False)
_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
_user32.EnumWindows.restype = wintypes.BOOL
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.IsWindowVisible.restype = wintypes.BOOL
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD


def _list_all_player_pids() -> set[int]:
    """Lists all running RobloxPlayerBeta.exe PIDs via Win32 Toolhelp32 snapshot (no subprocess)."""
    snap = _kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snap or snap == _INVALID_HANDLE_VALUE:
        return set()
    pids: set[int] = set()
    target = PLAYER_EXE.lower()
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if _kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                if entry.szExeFile.lower() == target:
                    pids.add(int(entry.th32ProcessID))
                if not _kernel32.Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        _kernel32.CloseHandle(snap)
    return pids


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
        size = 8192
        ret = wintypes.ULONG()
        for _ in range(3):
            buf = ctypes.create_string_buffer(size)
            status = _ntdll.NtQueryInformationProcess(
                h, _ProcessCommandLineInformation, buf, size, ctypes.byref(ret)
            ) & 0xFFFFFFFF
            if status == 0:
                return _UNICODE_STRING.from_buffer(buf).Buffer or ""
            if status in (0xC0000004, 0x80000005, 0xC0000023):  # length mismatch / overflow / buffer too small
                size = max(ret.value, size * 2)
                continue
            return ""
        return ""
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
    found = False

    @_WNDENUMPROC
    def _cb(hwnd, _lparam):
        nonlocal found
        if _user32.IsWindowVisible(hwnd):
            owner = wintypes.DWORD()
            _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == pid:
                found = True
                return False
        return True

    _user32.EnumWindows(_cb, 0)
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


def build_launch_url(
    ticket: str,
    place_id: str = "",
    job_id: str | None = None,
    follow_user_id: int | None = None,
    locale: str = "en_us",
) -> str:
    tracker = str(random.randint(100_000_000_000, 999_999_999_999))
    if follow_user_id is not None:
        launcher_url = (
            f"{PLACE_LAUNCHER}?request=RequestFollowUser&browserTrackerId={tracker}"
            f"&userId={int(follow_user_id)}&isPlayTogetherGame=false"
            f"&joinAttemptId={uuid.uuid4()}&joinAttemptOrigin=JoinUser"
        )
    elif job_id:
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


def launch(
    ticket: str,
    place_id: str = "",
    job_id: str | None = None,
    follow_user_id: int | None = None,
) -> None:
    if not is_roblox_installed():
        raise RobloxNotInstalledError()
    os.startfile(build_launch_url(ticket, place_id, job_id=job_id, follow_user_id=follow_user_id))


def get_player_pids() -> set[int]:
    return {pid for pid in _list_all_player_pids() if _is_game_process(pid)}


def is_pid_running(pid: int) -> bool:
    """Returns True if `pid` is currently a running RobloxPlayerBeta.exe process."""
    return pid in _list_all_player_pids()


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


def get_all_player_pids() -> set[int]:
    """Returns all running RobloxPlayerBeta.exe PIDs (including tray/crashhandler)."""
    return _list_all_player_pids()


def has_any_player_process() -> bool:
    """Returns True if any RobloxPlayerBeta.exe process (including tray/crashhandler) is running."""
    return bool(_list_all_player_pids())


def close_all_clients() -> int:
    pids = get_player_pids()
    if pids or has_any_player_process():
        subprocess.run(["taskkill", "/IM", PLAYER_EXE, "/T", "/F"], capture_output=True, creationflags=_NO_WINDOW)
    return len(pids)


def close_all_clients_and_wait(timeout: float = 5.0) -> tuple[int, bool]:
    """Force-closes all Roblox clients and polls until they exit or `timeout` elapses.

    Returns (closed_game_client_count, all_closed).
    """
    closed = close_all_clients()
    if not closed and not has_any_player_process():
        return 0, True
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not has_any_player_process():
            return closed, True
        time.sleep(0.1)
    return closed, not has_any_player_process()
