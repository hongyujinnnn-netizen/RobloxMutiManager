"""Builds roblox-player: launch URLs and manages RobloxPlayerBeta processes."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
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
_PROCESS_TERMINATE = 0x0001
_SYNCHRONIZE = 0x00100000
_WAIT_OBJECT_0 = 0x00000000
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
_kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
_kernel32.TerminateProcess.restype = wintypes.BOOL
_kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel32.WaitForSingleObject.restype = wintypes.DWORD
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


_CACHED_PLAYER_EXE: Path | None = None


def _parse_registry_exe(cmd_str: str) -> Path | None:
    s = (cmd_str or "").strip()
    if not s:
        return None
    if s.startswith('"'):
        end = s.find('"', 1)
        exe_str = s[1:end] if end > 1 else ""
    else:
        exe_str = s.split()[0]
    if not exe_str:
        return None
    p = Path(exe_str)
    if p.name.lower() != PLAYER_EXE.lower():
        return None
    return p


def get_roblox_player_exe(*, refresh: bool = False) -> Path | None:
    """Resolve the direct RobloxPlayerBeta.exe path from the roblox-player: Registry handler."""
    global _CACHED_PLAYER_EXE
    if not refresh and _CACHED_PLAYER_EXE is not None and _CACHED_PLAYER_EXE.is_file():
        return _CACHED_PLAYER_EXE
    _CACHED_PLAYER_EXE = None
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"roblox-player\shell\open\command") as k:
            val, _ = winreg.QueryValueEx(k, "")
    except OSError:
        return None
    exe = _parse_registry_exe(str(val or ""))
    if exe is not None and exe.is_file():
        _CACHED_PLAYER_EXE = exe
        return exe
    return None


def launch(
    ticket: str,
    place_id: str = "",
    job_id: str | None = None,
    follow_user_id: int | None = None,
) -> int | None:
    """Launch RobloxPlayerBeta directly via Popen (returns exact PID) with os.startfile fallback."""
    url = build_launch_url(ticket, place_id, job_id=job_id, follow_user_id=follow_user_id)
    exe = get_roblox_player_exe()
    if exe is not None:
        try:
            proc = subprocess.Popen([str(exe), url], close_fds=True)
            return int(proc.pid)
        except OSError:
            # Roblox may have updated its version folder; re-read registry once, else fall back
            exe2 = get_roblox_player_exe(refresh=True)
            if exe2 is not None and exe2 != exe:
                try:
                    proc = subprocess.Popen([str(exe2), url], close_fds=True)
                    return int(proc.pid)
                except OSError:
                    pass
    if not is_roblox_installed():
        raise RobloxNotInstalledError()
    os.startfile(url)
    return None


def get_player_pids() -> set[int]:
    return {pid for pid in _list_all_player_pids() if _is_game_process(pid)}


def is_pid_running(pid: int) -> bool:
    """Returns True if `pid` is currently a running RobloxPlayerBeta.exe process."""
    return pid in _list_all_player_pids()


def wait_for_new_pid(
    before: set[int],
    timeout: float = 25.0,
    hinted_pid: int | None = None,
) -> int | None:
    """Returns the PID of the new Roblox game client that appeared after `before`.

    Uses fast 50 ms polling initially and returns quickly when `hinted_pid` (from direct
    Popen launch) is alive and verified, falling back to bootstrapper handoff detection.
    """
    start_t = time.monotonic()
    deadline = start_t + timeout
    first_seen_at: float | None = None
    hint_alive_since: float | None = None

    while time.monotonic() < deadline:
        now = time.monotonic()
        new = get_player_pids() - before

        # Check for any newly appeared PID that already owns a visible window
        if new:
            for pid in sorted(new, reverse=True):
                if _pid_has_window(pid):
                    return pid

        # Fast-path for direct Popen launch when hinted_pid stays alive as a game process
        if hinted_pid is not None and hinted_pid in new:
            if hint_alive_since is None:
                hint_alive_since = now
            elif (now - hint_alive_since) >= 0.6:
                return hinted_pid
        else:
            hint_alive_since = None

        if new:
            if first_seen_at is None:
                first_seen_at = now
            elif (now - first_seen_at) >= 4.0:
                return max(new)
        else:
            first_seen_at = None

        step = 0.05 if (now - start_t) < 3.0 else 0.15
        time.sleep(step)

    new = get_player_pids() - before
    if hinted_pid is not None and hinted_pid in new:
        return hinted_pid
    return max(new) if new else None


_JOINING_GAME_RE = re.compile(
    r"Joining game '([0-9a-fA-F-]{32,40})' place (\d+)",
    re.IGNORECASE,
)
_LOG_USERID_RE = re.compile(r"(?:userid|\"UserId\")\s*:\s*(\d+)", re.IGNORECASE)
_LOG_PLACEID_RE = re.compile(r"placeid\s*:\s*(\d+)", re.IGNORECASE)


def detect_latest_roblox_session(max_age_sec: float = 14400.0) -> dict[str, object] | None:
    """Inspect the most recent Roblox Player log to recover (user_id, place_id, job_id).

    Helps associate an active Roblox window with its Account and current server jobId
    even if the client PID changed or was started prior to tracking.
    """
    candidates_dirs: list[Path] = []
    # Check real user AppData\Local first (bypasses Windows Store Python LocalCache redirection)
    real_local = Path.home() / "AppData" / "Local" / "Roblox" / "logs"
    candidates_dirs.append(real_local)
    env_local = os.environ.get("LOCALAPPDATA")
    if env_local:
        p = Path(env_local) / "Roblox" / "logs"
        if p not in candidates_dirs:
            candidates_dirs.append(p)

    now = time.time()
    latest_file: Path | None = None
    latest_mtime: float = 0.0
    for d in candidates_dirs:
        try:
            if not d.is_dir():
                continue
            for entry in os.scandir(d):
                name_low = entry.name.lower()
                if not name_low.endswith(".log") or "_player_" not in name_low or "crashhandler" in name_low:
                    continue
                st = entry.stat()
                if (now - st.st_mtime) <= max_age_sec and st.st_mtime > latest_mtime:
                    latest_mtime = st.st_mtime
                    latest_file = Path(entry.path)
        except OSError:
            continue

    if latest_file is None:
        return None

    try:
        raw = latest_file.read_bytes()
        # Read up to first 256 KB + last 256 KB so large long-session logs remain fast
        if len(raw) > 524288:
            text = (
                raw[:262144].decode("utf-8", errors="ignore")
                + "\n"
                + raw[-262144:].decode("utf-8", errors="ignore")
            )
        else:
            text = raw.decode("utf-8", errors="ignore")
    except OSError:
        return None

    job_id: str | None = None
    place_id: str | None = None
    user_id: int | None = None

    join_matches = list(_JOINING_GAME_RE.finditer(text))
    if join_matches:
        last_join = join_matches[-1]
        job_id = last_join.group(1)
        place_id = last_join.group(2)

    uid_matches = list(_LOG_USERID_RE.finditer(text))
    if uid_matches:
        try:
            val = int(uid_matches[-1].group(1))
            if val > 0:
                user_id = val
        except ValueError:
            pass

    if not place_id:
        pid_matches = list(_LOG_PLACEID_RE.finditer(text))
        if pid_matches:
            place_id = pid_matches[-1].group(1)

    if not (user_id or place_id or job_id):
        return None
    return {"user_id": user_id, "place_id": place_id, "job_id": job_id}


def _list_descendant_pids(root_pid: int) -> list[int]:
    """Return child/descendant PIDs of `root_pid` (bottom-up) via a single Win32 process snapshot."""
    snap = _kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snap or snap == _INVALID_HANDLE_VALUE:
        return []
    children_by_parent: dict[int, list[int]] = {}
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if _kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                ppid = int(entry.th32ParentProcessID)
                cpid = int(entry.th32ProcessID)
                if cpid != ppid:
                    children_by_parent.setdefault(ppid, []).append(cpid)
                if not _kernel32.Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        _kernel32.CloseHandle(snap)

    descendants: list[int] = []
    queue_pids = list(children_by_parent.get(root_pid, ()))
    seen = {root_pid}
    while queue_pids:
        cur = queue_pids.pop(0)
        if cur in seen:
            continue
        seen.add(cur)
        descendants.append(cur)
        queue_pids.extend(children_by_parent.get(cur, ()))
    descendants.reverse()
    return descendants


def _terminate_pid_win32(pid: int, wait_ms: int = 2000) -> bool | None:
    """Terminate a process directly via Win32 TerminateProcess + WaitForSingleObject (~15 ms).

    Returns True if terminated/exited, False if timed out, or None if OpenProcess failed.
    """
    h = _kernel32.OpenProcess(_PROCESS_TERMINATE | _SYNCHRONIZE, False, int(pid))
    if not h:
        return None
    try:
        _kernel32.TerminateProcess(h, 0)
        res = _kernel32.WaitForSingleObject(h, int(wait_ms))
        return res == _WAIT_OBJECT_0
    except Exception:
        return None
    finally:
        _kernel32.CloseHandle(h)


def close_client(pid: int) -> bool:
    """Force-closes a single Roblox client (and child processes) via fast Win32 kernel termination."""
    if not is_pid_running(pid):
        return False

    # Close child processes (e.g. crash handler / helpers) first, then the main client directly
    for child_pid in _list_descendant_pids(pid):
        _terminate_pid_win32(child_pid, wait_ms=500)

    terminated = _terminate_pid_win32(pid, wait_ms=2000)
    if terminated is True:
        return True

    # Rare fallback (e.g. elevated client where OpenProcess was denied)
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=_NO_WINDOW)
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if not is_pid_running(pid):
            return True
        time.sleep(0.05)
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
