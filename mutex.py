"""Holds Roblox's singleton mutex so multiple clients can run at once.

Roblox checks for a named mutex on startup; if it already exists the new client
assumes another instance is running. By creating and owning it ourselves before
any client starts, every client sees "someone else owns it" and keeps running
instead of closing older instances.
"""
import ctypes
from ctypes import wintypes

MUTEX_NAME = "ROBLOX_singletonMutex"
ERROR_ALREADY_EXISTS = 183

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


class MutexError(RuntimeError):
    pass


class SingletonMutex:
    def __init__(self, name: str = MUTEX_NAME):
        self.name = name
        self._handle = None
        self.already_existed = False

    def acquire(self) -> None:
        handle = _kernel32.CreateMutexW(None, True, self.name)
        if not handle:
            raise MutexError(f"CreateMutexW failed (error {ctypes.get_last_error()})")
        # If it already existed, a running Roblox client (or another manager) owns it,
        # so we did NOT get ownership and multi-instance may not work.
        self.already_existed = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
        self._handle = handle

    @property
    def held(self) -> bool:
        return self._handle is not None

    def release(self) -> None:
        if self._handle is None:
            return
        if not self.already_existed:
            _kernel32.ReleaseMutex(self._handle)
        _kernel32.CloseHandle(self._handle)
        self._handle = None

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()
