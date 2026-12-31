"""Native Windows toast/balloon notifications using Win32 Shell_NotifyIconW.

Uses pure Python stdlib + ctypes (no extra third-party packages required), so it
works identically in dev mode, frozen PyInstaller builds, and hot-patch updates.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
from dataclasses import dataclass
import os
from pathlib import Path
import queue
import sys
import threading
import time
from typing import Any, Callable


# ---------------------------------------------------------------------------
# Event registry & persisted configuration
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class NotificationEventDef:
    """Metadata describing a toggleable Windows notification event."""

    id: str
    label: str
    description: str
    default_enabled: bool


NOTIFICATION_EVENTS: tuple[NotificationEventDef, ...] = (
    NotificationEventDef(
        id="farm_stopped",
        label="Farm stopped / closed",
        description="Notify when farm stops manually, via emergency stop, or when the target client closes.",
        default_enabled=True,
    ),
    NotificationEventDef(
        id="eggs_reset",
        label="All eggs reset",
        description="Notify when the event countdown hits 0:00 and a new cycle begins.",
        default_enabled=True,
    ),
    NotificationEventDef(
        id="eggs_reset_soon",
        label="All eggs reset heads-up (30s)",
        description="Notify 30 seconds before the egg countdown finishes.",
        default_enabled=False,
    ),
    NotificationEventDef(
        id="client_exited",
        label="Roblox client closed unexpectedly",
        description="Notify when a running Roblox client exits or crashes outside the manager.",
        default_enabled=False,
    ),
    NotificationEventDef(
        id="alerts_and_updates",
        label="Errors & app updates",
        description="Notify on expired cookies (401), launch errors, and available app updates.",
        default_enabled=False,
    ),
)

NOTIFICATION_EVENT_MAP: dict[str, NotificationEventDef] = {
    ev.id: ev for ev in NOTIFICATION_EVENTS
}


@dataclass
class NotificationConfig:
    """User preferences for Windows notifications (stored in accounts.json)."""

    enabled: bool = True
    only_when_background: bool = False
    sound: bool = True
    events: dict[str, bool] | None = None

    def __post_init__(self) -> None:
        base = {ev.id: ev.default_enabled for ev in NOTIFICATION_EVENTS}
        if isinstance(self.events, dict):
            for ev_id in base:
                if ev_id in self.events:
                    base[ev_id] = bool(self.events[ev_id])
        self.events = base

    @classmethod
    def defaults(cls) -> "NotificationConfig":
        return cls()

    def is_event_enabled(self, event_id: str) -> bool:
        if not self.enabled:
            return False
        if self.events is None:
            return False
        ev_def = NOTIFICATION_EVENT_MAP.get(event_id)
        if ev_def is None:
            return True
        return bool(self.events.get(event_id, ev_def.default_enabled))

    def set_event_enabled(self, event_id: str, value: bool) -> None:
        if self.events is None:
            self.events = {ev.id: ev.default_enabled for ev in NOTIFICATION_EVENTS}
        if event_id in NOTIFICATION_EVENT_MAP:
            self.events[event_id] = bool(value)

    def to_dict(self) -> dict[str, Any]:
        ev_map = self.events or {ev.id: ev.default_enabled for ev in NOTIFICATION_EVENTS}
        return {
            "enabled": bool(self.enabled),
            "only_when_background": bool(self.only_when_background),
            "sound": bool(self.sound),
            "events": {ev.id: bool(ev_map.get(ev.id, ev.default_enabled)) for ev in NOTIFICATION_EVENTS},
        }

    @classmethod
    def from_dict(cls, data: Any) -> "NotificationConfig":
        if not isinstance(data, dict):
            return cls.defaults()
        raw_events = data.get("events")
        events: dict[str, bool] = {}
        if isinstance(raw_events, dict):
            for ev in NOTIFICATION_EVENTS:
                if ev.id in raw_events:
                    events[ev.id] = bool(raw_events[ev.id])
                else:
                    events[ev.id] = ev.default_enabled
        else:
            events = {ev.id: ev.default_enabled for ev in NOTIFICATION_EVENTS}
        return cls(
            enabled=bool(data.get("enabled", True)),
            only_when_background=bool(data.get("only_when_background", False)),
            sound=bool(data.get("sound", True)),
            events=events,
        )


# ---------------------------------------------------------------------------
# Foreground check helper
# ---------------------------------------------------------------------------


def is_current_process_foreground() -> bool:
    """Return True if a non-minimized window owned by this process is in the foreground."""
    if sys.platform != "win32":
        return False
    try:
        u32 = ctypes.windll.user32
        fg_hwnd = int(u32.GetForegroundWindow() or 0)
        if not fg_hwnd or u32.IsIconic(fg_hwnd):
            return False
        pid = wintypes.DWORD(0)
        u32.GetWindowThreadProcessId(fg_hwnd, ctypes.byref(pid))
        return int(pid.value) == os.getpid()
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Win32 Shell_NotifyIconW backend (pure ctypes)
# ---------------------------------------------------------------------------

_NIM_ADD = 0x00000000
_NIM_MODIFY = 0x00000001
_NIM_DELETE = 0x00000002

_NIF_MESSAGE = 0x00000001
_NIF_ICON = 0x00000002
_NIF_TIP = 0x00000004
_NIF_INFO = 0x00000010

_NIIF_NONE = 0x00000000
_NIIF_INFO = 0x00000001
_NIIF_WARNING = 0x00000002
_NIIF_ERROR = 0x00000003
_NIIF_USER = 0x00000004
_NIIF_NOSOUND = 0x00000010
_NIIF_LARGE_ICON = 0x00000020

_WM_DESTROY = 0x0002
_WM_LBUTTONDBLCLK = 0x0203
_WM_USER = 0x0400
_NIN_BALLOONUSERCLICK = _WM_USER + 5
_WM_APP = 0x8000
_WM_TRAY_CALLBACK = _WM_APP + 1
_WM_NOTIFY_DRAIN = _WM_APP + 2
_WM_NOTIFY_SHUTDOWN = _WM_APP + 3

_IMAGE_ICON = 1
_LR_LOADFROMFILE = 0x00000010
_LR_DEFAULTSIZE = 0x00000040
_IDI_APPLICATION = 32512

_LRESULT = ctypes.c_ssize_t
_WPARAM = ctypes.c_size_t
_LPARAM = ctypes.c_ssize_t
_WNDPROC = ctypes.WINFUNCTYPE(_LRESULT, wintypes.HWND, wintypes.UINT, _WPARAM, _LPARAM)


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", _GUID),
        ("hBalloonIcon", wintypes.HICON),
    ]


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", _WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


@dataclass(frozen=True)
class _QueuedNotification:
    title: str
    message: str
    kind: str
    sound: bool


def _truncate_text(text: str, max_len: int) -> str:
    clean = " ".join(str(text or "").split())
    if len(clean) <= max_len:
        return clean
    if max_len <= 1:
        return clean[:max_len]
    return clean[: max_len - 1].rstrip() + "…"


class _TrayNotificationWorker:
    """Dedicated hidden Win32 window + message loop owning a Shell_NotifyIconW entry."""

    def __init__(
        self,
        *,
        app_name: str,
        icon_path: Path | None,
        on_click: Callable[[], None] | None,
    ) -> None:
        self._app_name = _truncate_text(app_name, 127)
        self._icon_path = icon_path
        self._on_click = on_click

        self._lock = threading.Lock()
        self._queue: queue.Queue[_QueuedNotification] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._hwnd: int = 0
        self._failed: bool = False
        self._icon_added: bool = False
        self._hicon_small: int = 0
        self._hicon_large: int = 0
        self._owns_hicon_small: bool = False
        self._owns_hicon_large: bool = False
        self._taskbar_created_msg: int = 0
        self._wndproc_ref: Any = None
        self._class_name: str = ""
        self._icon_id: int = 1

    def _ensure_started(self) -> bool:
        if sys.platform != "win32":
            return False
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self._hwnd != 0 and not self._failed
            self._ready.clear()
            self._failed = False
            self._hwnd = 0
            th = threading.Thread(
                target=self._run_loop,
                name="win-notifier-tray",
                daemon=True,
            )
            self._thread = th
            th.start()
        self._ready.wait(timeout=2.0)
        return self._hwnd != 0 and not self._failed

    def post(self, title: str, message: str, *, kind: str = "info", sound: bool = True) -> bool:
        if not self._ensure_started():
            return False
        self._queue.put(_QueuedNotification(title=title, message=message, kind=kind, sound=sound))
        hwnd = self._hwnd
        if not hwnd:
            return False
        try:
            ctypes.windll.user32.PostMessageW(wintypes.HWND(hwnd), _WM_NOTIFY_DRAIN, 0, 0)
            return True
        except Exception:
            return False

    def stop(self) -> None:
        with self._lock:
            th = self._thread
            hwnd = self._hwnd
        if hwnd:
            try:
                ctypes.windll.user32.PostMessageW(wintypes.HWND(hwnd), _WM_NOTIFY_SHUTDOWN, 0, 0)
            except Exception:
                pass
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=1.5)
        with self._lock:
            self._thread = None
            self._hwnd = 0
            self._icon_added = False

    def _setup_win32_signatures(self) -> tuple[Any, Any, Any]:
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        s32 = ctypes.windll.shell32

        k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        k32.GetModuleHandleW.restype = wintypes.HMODULE

        u32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, _WPARAM, _LPARAM]
        u32.DefWindowProcW.restype = _LRESULT

        u32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
        u32.RegisterClassExW.restype = wintypes.ATOM

        u32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        u32.UnregisterClassW.restype = wintypes.BOOL

        u32.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            wintypes.HMENU,
            wintypes.HINSTANCE,
            wintypes.LPVOID,
        ]
        u32.CreateWindowExW.restype = wintypes.HWND

        u32.DestroyWindow.argtypes = [wintypes.HWND]
        u32.DestroyWindow.restype = wintypes.BOOL

        u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, _WPARAM, _LPARAM]
        u32.PostMessageW.restype = wintypes.BOOL

        u32.GetMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
        ]
        u32.GetMessageW.restype = ctypes.c_int

        u32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u32.TranslateMessage.restype = wintypes.BOOL

        u32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u32.DispatchMessageW.restype = _LRESULT

        u32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
        u32.RegisterWindowMessageW.restype = wintypes.UINT

        u32.LoadImageW.argtypes = [
            wintypes.HINSTANCE,
            wintypes.LPCWSTR,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        u32.LoadImageW.restype = wintypes.HANDLE

        u32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
        u32.LoadIconW.restype = wintypes.HICON

        u32.DestroyIcon.argtypes = [wintypes.HICON]
        u32.DestroyIcon.restype = wintypes.BOOL

        s32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
        s32.Shell_NotifyIconW.restype = wintypes.BOOL

        return u32, k32, s32

    def _load_icons(self, u32: Any) -> None:
        self._hicon_small = 0
        self._hicon_large = 0
        self._owns_hicon_small = False
        self._owns_hicon_large = False
        ico = self._icon_path
        if ico is not None and ico.is_file():
            try:
                small = u32.LoadImageW(None, str(ico), _IMAGE_ICON, 16, 16, _LR_LOADFROMFILE)
                if small:
                    self._hicon_small = int(small)
                    self._owns_hicon_small = True
                large = u32.LoadImageW(None, str(ico), _IMAGE_ICON, 48, 48, _LR_LOADFROMFILE)
                if large:
                    self._hicon_large = int(large)
                    self._owns_hicon_large = True
            except Exception:
                pass
        if not self._hicon_small:
            try:
                fallback = u32.LoadIconW(None, ctypes.cast(_IDI_APPLICATION, wintypes.LPCWSTR))
                self._hicon_small = int(fallback or 0)
            except Exception:
                self._hicon_small = 0

    def _destroy_icons(self, u32: Any) -> None:
        if self._owns_hicon_small and self._hicon_small:
            try:
                u32.DestroyIcon(wintypes.HICON(self._hicon_small))
            except Exception:
                pass
        if self._owns_hicon_large and self._hicon_large:
            try:
                u32.DestroyIcon(wintypes.HICON(self._hicon_large))
            except Exception:
                pass
        self._hicon_small = 0
        self._hicon_large = 0
        self._owns_hicon_small = False
        self._owns_hicon_large = False

    def _build_nid(self, hwnd: int) -> _NOTIFYICONDATAW:
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = self._icon_id
        nid.uCallbackMessage = _WM_TRAY_CALLBACK
        nid.hIcon = self._hicon_small
        nid.szTip = self._app_name
        return nid

    def _add_tray_icon(self, s32: Any, hwnd: int) -> bool:
        nid = self._build_nid(hwnd)
        nid.uFlags = _NIF_MESSAGE | _NIF_ICON | _NIF_TIP
        ok = bool(s32.Shell_NotifyIconW(_NIM_ADD, ctypes.byref(nid)))
        self._icon_added = ok
        return ok

    def _delete_tray_icon(self, s32: Any, hwnd: int) -> None:
        if not self._icon_added or not hwnd:
            return
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = self._icon_id
        try:
            s32.Shell_NotifyIconW(_NIM_DELETE, ctypes.byref(nid))
        except Exception:
            pass
        self._icon_added = False

    def _show_balloon(self, s32: Any, hwnd: int, item: _QueuedNotification) -> None:
        if not self._icon_added:
            self._add_tray_icon(s32, hwnd)
        nid = self._build_nid(hwnd)
        nid.uFlags = _NIF_MESSAGE | _NIF_ICON | _NIF_TIP | _NIF_INFO
        nid.szInfoTitle = _truncate_text(item.title, 63)
        nid.szInfo = _truncate_text(item.message or item.title, 255)
        nid.uTimeoutOrVersion = 6000

        if item.kind == "warn":
            flags = _NIIF_WARNING
        elif item.kind == "err":
            flags = _NIIF_ERROR
        elif self._hicon_large:
            flags = _NIIF_USER | _NIIF_LARGE_ICON
            nid.hBalloonIcon = self._hicon_large
        else:
            flags = _NIIF_INFO

        if not item.sound:
            flags |= _NIIF_NOSOUND
        nid.dwInfoFlags = flags
        s32.Shell_NotifyIconW(_NIM_MODIFY, ctypes.byref(nid))

    def _run_loop(self) -> None:
        u32, k32, s32 = self._setup_win32_signatures()
        hinst = k32.GetModuleHandleW(None)
        self._class_name = f"RbxMultiMgrNotify_{os.getpid()}_{int(time.monotonic() * 1000)}"
        self._taskbar_created_msg = int(u32.RegisterWindowMessageW("TaskbarCreated") or 0)
        self._load_icons(u32)

        def _wnd_proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            if msg == _WM_NOTIFY_DRAIN:
                while True:
                    try:
                        item = self._queue.get_nowait()
                    except queue.Empty:
                        break
                    try:
                        self._show_balloon(s32, hwnd, item)
                    except Exception:
                        pass
                return 0
            if msg == _WM_NOTIFY_SHUTDOWN:
                self._delete_tray_icon(s32, hwnd)
                u32.DestroyWindow(wintypes.HWND(hwnd))
                return 0
            if msg == _WM_TRAY_CALLBACK:
                ev = int(lparam) & 0xFFFF
                if ev in (_NIN_BALLOONUSERCLICK, _WM_LBUTTONDBLCLK) and self._on_click is not None:
                    try:
                        self._on_click()
                    except Exception:
                        pass
                return 0
            if self._taskbar_created_msg and msg == self._taskbar_created_msg:
                self._add_tray_icon(s32, hwnd)
                return 0
            if msg == _WM_DESTROY:
                self._delete_tray_icon(s32, hwnd)
                u32.PostQuitMessage(0)
                return 0
            return int(u32.DefWindowProcW(hwnd, msg, wparam, lparam))

        self._wndproc_ref = _WNDPROC(_wnd_proc)
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = self._class_name
        wc.hIcon = self._hicon_small
        wc.hIconSm = self._hicon_small

        atom = u32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            self._failed = True
            self._destroy_icons(u32)
            self._ready.set()
            return

        hwnd = u32.CreateWindowExW(
            0,
            self._class_name,
            self._app_name,
            0,
            0,
            0,
            0,
            0,
            None,
            None,
            hinst,
            None,
        )
        if not hwnd:
            self._failed = True
            u32.UnregisterClassW(self._class_name, hinst)
            self._destroy_icons(u32)
            self._ready.set()
            return

        self._hwnd = int(hwnd)
        self._add_tray_icon(s32, self._hwnd)
        self._ready.set()

        msg = wintypes.MSG()
        try:
            while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                u32.TranslateMessage(ctypes.byref(msg))
                u32.DispatchMessageW(ctypes.byref(msg))
        finally:
            self._delete_tray_icon(s32, self._hwnd)
            self._hwnd = 0
            try:
                u32.UnregisterClassW(self._class_name, hinst)
            except Exception:
                pass
            self._destroy_icons(u32)


# ---------------------------------------------------------------------------
# High-level WindowsNotifier service
# ---------------------------------------------------------------------------


class WindowsNotifier:
    """Routes app events to Windows notifications respecting NotificationConfig."""

    def __init__(
        self,
        config: NotificationConfig | None = None,
        *,
        app_name: str = "Roblox Multi-Account Manager",
        icon_path: Path | None = None,
        on_click: Callable[[], None] | None = None,
        is_foreground_fn: Callable[[], bool] | None = None,
        backend: Callable[[str, str, str, bool], bool] | None = None,
    ) -> None:
        self._config = config if config is not None else NotificationConfig.defaults()
        self._is_foreground_fn = (
            is_foreground_fn if is_foreground_fn is not None else is_current_process_foreground
        )
        self._backend = backend
        self._worker: _TrayNotificationWorker | None = (
            None
            if backend is not None
            else _TrayNotificationWorker(
                app_name=app_name,
                icon_path=icon_path,
                on_click=on_click,
            )
        )
        self._closed = False

    @property
    def config(self) -> NotificationConfig:
        return self._config

    def update_config(self, config: NotificationConfig) -> None:
        self._config = config
        if not config.enabled and self._worker is not None:
            self._worker.stop()

    def notify(
        self,
        event_id: str,
        title: str,
        message: str,
        *,
        kind: str = "info",
        force: bool = False,
    ) -> bool:
        """Send a Windows notification if allowed by config (or when `force=True` for tests)."""
        if self._closed:
            return False
        if not force:
            if not self._config.is_event_enabled(event_id):
                return False
            if self._config.only_when_background:
                try:
                    if self._is_foreground_fn():
                        return False
                except Exception:
                    pass

        sound = bool(self._config.sound)
        clean_title = _truncate_text(title, 63) or "Roblox Multi-Account Manager"
        clean_msg = _truncate_text(message, 255) or clean_title

        if self._backend is not None:
            try:
                return bool(self._backend(clean_title, clean_msg, kind, sound))
            except Exception:
                return False

        if self._worker is None:
            return False
        return self._worker.post(clean_title, clean_msg, kind=kind, sound=sound)

    def send_test(self) -> bool:
        """Send an immediate test notification bypassing event/background filters."""
        return self.notify(
            "test",
            "Roblox Multi-Account Manager",
            "Windows notifications are working!",
            kind="info",
            force=True,
        )

    def shutdown(self) -> None:
        self._closed = True
        if self._worker is not None:
            self._worker.stop()
