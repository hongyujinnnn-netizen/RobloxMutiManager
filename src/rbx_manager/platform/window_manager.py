"""Windows Roblox window detection, client rect geometry, and DPI utilities."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import os
from dataclasses import dataclass

from rbx_manager.models import Rect

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SW_RESTORE = 9

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
SM_CXSCREEN = 0
SM_CYSCREEN = 1

ROBLOX_PROCESS_NAMES = {
    "robloxplayerbeta.exe",
    "windows10universal.exe",
    "robloxplayer.exe",
}

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

_TARGET_PID: int | None = None


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    process_name: str
    client_rect: Rect
    is_minimized: bool
    is_focused: bool
    pid: int = 0


def set_target_pid(pid: int | None) -> None:
    """Restrict Roblox window lookup to a specific process ID, or None for any."""
    global _TARGET_PID
    _TARGET_PID = int(pid) if pid is not None else None


def get_target_pid() -> int | None:
    """Return the currently targeted Roblox process ID, or None if untargeted."""
    return _TARGET_PID


def enable_dpi_awareness() -> None:
    """Enable Per-Monitor V2 DPI awareness so screen, Tk, and mouse coords match 1:1."""
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


def set_windows_app_id(app_id: str = "EggFarmVision.App") -> None:
    """Set explicit Windows AppUserModelID so the taskbar displays the custom app icon."""
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def get_primary_screen_rect() -> Rect:
    return Rect(
        x=0,
        y=0,
        width=int(user32.GetSystemMetrics(SM_CXSCREEN)),
        height=int(user32.GetSystemMetrics(SM_CYSCREEN)),
    )


def get_virtual_screen_rect() -> Rect:
    """Return bounding rectangle spanning all connected monitors."""
    return Rect(
        x=int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN)),
        y=int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN)),
        width=int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)),
        height=int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)),
    )


def _get_window_title(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def _get_process_name(hwnd: int) -> tuple[int, str]:
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return 0, ""

    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not handle:
        return pid.value, ""
    try:
        size = wintypes.DWORD(512)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return pid.value, os.path.basename(buf.value).lower()
    finally:
        kernel32.CloseHandle(handle)
    return pid.value, ""


def get_client_rect_screen(hwnd: int) -> Rect:
    """Return a window's drawable client area in screen coordinates."""
    rect = wintypes.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
        return Rect(0, 0, 0, 0)
    pt = wintypes.POINT(0, 0)
    if not user32.ClientToScreen(hwnd, ctypes.byref(pt)):
        return Rect(0, 0, 0, 0)
    width = max(0, int(rect.right - rect.left))
    height = max(0, int(rect.bottom - rect.top))
    return Rect(x=int(pt.x), y=int(pt.y), width=width, height=height)


def list_roblox_windows() -> list[WindowInfo]:
    """Enumerate all visible Windows Roblox Player windows."""
    current_pid = os.getpid()
    foreground_hwnd = int(user32.GetForegroundWindow() or 0)
    windows: list[WindowInfo] = []

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        title = _get_window_title(hwnd).strip()
        if not title:
            return True

        pid, proc_name = _get_process_name(hwnd)
        if pid == current_pid:
            return True

        is_roblox_proc = proc_name in ROBLOX_PROCESS_NAMES
        is_roblox_title = title.lower() == "roblox"

        if not (is_roblox_proc or is_roblox_title):
            return True

        # Avoid matching UWP background host unless title is literally Roblox
        if proc_name == "applicationframehost.exe" and not is_roblox_title:
            return True

        is_minimized = bool(user32.IsIconic(hwnd))
        client_rect = get_client_rect_screen(hwnd)
        is_focused = int(hwnd) == foreground_hwnd

        windows.append(
            WindowInfo(
                hwnd=int(hwnd),
                title=title,
                process_name=proc_name or "unknown",
                client_rect=client_rect,
                is_minimized=is_minimized,
                is_focused=is_focused,
                pid=int(pid),
            )
        )
        return True

    user32.EnumWindows(WNDENUMPROC(_callback), 0)
    return windows


def find_roblox_window() -> WindowInfo | None:
    """Locate the active Windows Roblox Player window (filtered by target PID if set)."""
    target_pid = _TARGET_PID
    windows = list_roblox_windows()
    if target_pid is not None:
        windows = [w for w in windows if w.pid == target_pid]
    if not windows:
        return None

    candidates: list[tuple[int, WindowInfo]] = []
    for info in windows:
        is_roblox_proc = info.process_name in ROBLOX_PROCESS_NAMES
        is_roblox_title = info.title.lower() == "roblox"

        # Rank actual RobloxPlayerBeta.exe highest, then exact "Roblox" title
        score = 0
        if info.process_name == "robloxplayerbeta.exe":
            score += 100
        elif is_roblox_proc:
            score += 70
        if is_roblox_title:
            score += 40
        if info.client_rect.is_valid():
            score += 20
        if info.is_focused:
            score += 10
        candidates.append((score, info))

    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def is_roblox_focused() -> bool:
    """Check whether the targeted Roblox Player currently holds keyboard/mouse focus."""
    info = find_roblox_window()
    return bool(info and info.is_focused and not info.is_minimized)


def get_foreground_roblox_pid() -> int | None:
    """Return the PID of the foreground window if it is a visible Roblox Player, else None."""
    fg_hwnd = int(user32.GetForegroundWindow() or 0)
    if not fg_hwnd or not user32.IsWindowVisible(fg_hwnd) or user32.IsIconic(fg_hwnd):
        return None
    pid, proc_name = _get_process_name(fg_hwnd)
    if not pid or pid == os.getpid():
        return None
    if proc_name in ROBLOX_PROCESS_NAMES:
        return int(pid)
    title = _get_window_title(fg_hwnd).strip().lower()
    return int(pid) if title == "roblox" else None


def is_any_roblox_focused() -> bool:
    """Check whether any visible Roblox Player window is currently in the foreground."""
    return get_foreground_roblox_pid() is not None


def focus_window(hwnd: int) -> bool:
    """Restore (if minimized) and bring a window to foreground."""
    if not hwnd or not user32.IsWindow(hwnd):
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    # Already focused and not minimized
    fg_hwnd = user32.GetForegroundWindow()
    if int(fg_hwnd or 0) == int(hwnd):
        return True
    # AttachThreadInput workaround helps Windows allow foreground focus cleanly
    fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
    target_tid = user32.GetWindowThreadProcessId(hwnd, None)
    cur_tid = kernel32.GetCurrentThreadId()
    attached_fg = False
    attached_target = False
    try:
        if fg_tid and fg_tid != cur_tid:
            attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        if target_tid and target_tid != cur_tid and target_tid != fg_tid:
            attached_target = bool(user32.AttachThreadInput(cur_tid, target_tid, True))
        user32.BringWindowToTop(hwnd)
        ok = bool(user32.SetForegroundWindow(hwnd))
        if not ok:
            # Windows foreground lock fallback: brief Alt tap allows SetForegroundWindow
            VK_MENU = 0x12
            KEYEVENTF_KEYUP = 0x0002
            user32.keybd_event(VK_MENU, 0, 0, 0)
            user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
            user32.BringWindowToTop(hwnd)
            ok = bool(user32.SetForegroundWindow(hwnd))
        return ok
    finally:
        if attached_target:
            user32.AttachThreadInput(cur_tid, target_tid, False)
        if attached_fg:
            user32.AttachThreadInput(cur_tid, fg_tid, False)
