"""Entry point: show theme-aware splash instantly, load heavy modules & startup tasks off-thread."""

from __future__ import annotations

import atexit
import ctypes
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox
from typing import Any, Callable, TypeVar

import customtkinter as ctk

from rbx_manager.app.single_instance import SingletonMutex
from rbx_manager.app.version import APP_VERSION
from rbx_manager.ui.splash_screen import SplashScreen
from rbx_manager.ui.themes import base as theme, registry as theme_registry

_T = TypeVar("_T")


def _peek_saved_theme_fast(path: Path | None = None) -> tuple[str, str]:
    """Pure-stdlib read of saved (theme, skin) from accounts.json (<1 ms, zero pywin32 import)."""
    if path is None:
        local_app = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        src = local_app / "RobloxMultiManager" / "accounts.json"
        if not src.exists():
            # Legacy v1 location next to .exe or repo root
            if getattr(sys, "frozen", False):
                legacy = Path(sys.executable).resolve().parent / "accounts.json"
            else:
                pkg_parent = Path(__file__).resolve().parents[2]
                root_dir = pkg_parent.parent if pkg_parent.name == "src" else pkg_parent
                legacy = root_dir / "accounts.json"
            if legacy.exists():
                src = legacy
    else:
        src = path

    if not src.exists():
        return ("light", "default")
    try:
        data = json.loads(src.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return ("light", "default")
        t = data.get("theme", "light")
        theme_val = t if t in ("dark", "light") else "light"
        raw_skin = str(data.get("skin", "default") or "default").strip().lower()
        return (theme_val, raw_skin or "default")
    except Exception:
        return ("light", "default")


def _enable_dpi_awareness() -> None:
    """Enable per-monitor DPI awareness on Windows so fonts and icons render crisply."""
    try:
        if not ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            raise OSError("SetProcessDpiAwarenessContext returned FALSE")
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass


def _acquire_mutex_with_retry(
    timeout: float = 1.5,
    *,
    run_on_main: Callable[[Callable[[], _T]], _T] | None = None,
    aborted: threading.Event | None = None,
) -> SingletonMutex:
    """Acquire ROBLOX_singletonMutex on the owning UI thread, retrying off-thread if busy."""
    deadline = time.time() + timeout
    while True:
        def _try_once() -> SingletonMutex:
            m = SingletonMutex()
            m.acquire()
            return m

        mutex = run_on_main(_try_once) if run_on_main is not None else _try_once()
        if not mutex.already_existed or time.time() >= deadline:
            return mutex
        if run_on_main is not None:
            run_on_main(mutex.release)
        else:
            mutex.release()
        if aborted is not None and aborted.is_set():
            return mutex
        time.sleep(0.1)


def _prefetch_game_info_bounded(place_id: str, timeout: float = 2.0) -> tuple[dict | None, str | None]:
    """Fetch initial game metadata with a strict time cap so slow/offline networks never hang startup."""
    from rbx_manager.roblox import api as roblox_api

    box: dict[str, Any] = {"info": None, "error": None}
    done = threading.Event()

    def _worker() -> None:
        try:
            box["info"] = roblox_api.get_game_info(place_id)
        except Exception as exc:
            box["error"] = f"{exc.__class__.__name__}: {exc}"
        finally:
            done.set()

    threading.Thread(target=_worker, daemon=True, name="startup-game-meta").start()
    if not done.wait(timeout=max(0.1, float(timeout))):
        return None, f"Initial game metadata timed out after {timeout:.1f}s (continuing launch)."
    if box["error"]:
        return None, f"Initial game metadata failed: {box['error']}"
    return box["info"], None


def _center_and_fade_in(
    root: ctk.CTk,
    *,
    on_shown: Callable[[], None] | None = None,
) -> None:
    """Size for DPI, center on screen, and smoothly fade in to avoid startup flicker."""
    root.update_idletasks()
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    w = min(sw - 60, 1140)
    h = min(sh - 80, 740)
    min_w = min(w, 940)
    min_h = min(h, 640)
    x = max(0, (sw - w) // 2)
    y = max(0, (sh - h) // 2)
    root.minsize(min_w, min_h)
    root.geometry(f"{w}x{h}+{x}+{y}")

    try:
        root.attributes("-alpha", 0.0)

        def _show_and_fade() -> None:
            if not root.winfo_exists():
                return
            root.deiconify()
            root.lift()
            try:
                root.focus_force()
            except tk.TclError:
                pass
            theme.dark_title_bar(root, dark=(theme.CURRENT_MODE == "dark"))

            def _step(alpha: float) -> None:
                if not root.winfo_exists():
                    return
                nxt = min(1.0, alpha + 0.16)
                root.attributes("-alpha", nxt)
                if nxt < 1.0:
                    root.after(14, _step, nxt)
                elif on_shown is not None:
                    root.after(30, on_shown)

            root.after(10, _step, 0.0)

        root.after(10, _show_and_fade)
    except tk.TclError:
        root.deiconify()
        root.lift()
        try:
            root.focus_force()
        except tk.TclError:
            pass
        if on_shown is not None:
            root.after(30, on_shown)


@dataclass
class _StartupState:
    exit_code: int = 0
    roblox_installed: bool = True
    closed_count: int = 0
    mutex: SingletonMutex | None = None
    storage: Any = None
    app_cls: Any = None
    initial_game_cache: dict[str, dict] = field(default_factory=dict)
    startup_warnings: list[str] = field(default_factory=list)
    deferred_dialogs: list[tuple[str, str, str]] = field(default_factory=list)  # (kind, title, msg)


def main() -> int:
    if sys.platform != "win32":
        print("This app only runs on Windows.")
        return 1

    _enable_dpi_awareness()

    ctk.set_default_color_theme("blue")
    root = ctk.CTk()
    # Keep the main window hidden immediately so Windows never flashes an unstyled frame.
    root.withdraw()

    # Pure-stdlib peek of saved theme/skin (< 1 ms, zero pywin32/cv2/App import) before showing splash.
    peek_mode, peek_skin = _peek_saved_theme_fast()
    peek_spec = theme_registry.resolve_saved_theme(peek_mode, peek_skin)
    theme.apply_skin(peek_spec.id if peek_spec.is_seasonal else "default")
    theme.apply_theme(root, peek_spec.appearance_mode)

    splash = SplashScreen(root, version=APP_VERSION, min_display_ms=650)
    splash.update()

    state = _StartupState()
    aborted = threading.Event()
    app_ref: dict[str, Any] = {"app": None}
    closed = False

    def on_close() -> None:
        nonlocal closed
        if closed:
            return
        closed = True
        aborted.set()
        try:
            splash.close_immediately()
        except Exception:
            pass
        app_inst = app_ref.get("app")
        if app_inst is not None:
            try:
                app_inst.shutdown_notifier()
            except Exception:
                pass
            try:
                app_inst.farm.shutdown()
            except Exception:
                pass
        if state.mutex is not None:
            try:
                state.mutex.release()
            except Exception:
                pass
        try:
            if root.winfo_exists():
                root.destroy()
        except Exception:
            pass

    def _run_on_main(fn: Callable[[], _T]) -> _T:
        """Synchronously execute `fn` on the Tk main thread from the startup worker thread."""
        done = threading.Event()
        holder: dict[str, Any] = {"value": None, "exc": None}

        def _invoke() -> None:
            try:
                if aborted.is_set() or not root.winfo_exists():
                    holder["exc"] = RuntimeError("Startup aborted")
                else:
                    holder["value"] = fn()
            except BaseException as exc:
                holder["exc"] = exc
            finally:
                done.set()

        if aborted.is_set():
            raise RuntimeError("Startup aborted")
        try:
            root.after(0, _invoke)
        except tk.TclError as exc:
            raise RuntimeError("Tk main loop unavailable") from exc

        while not done.wait(timeout=0.05):
            if aborted.is_set():
                raise RuntimeError("Startup aborted")
        if holder["exc"] is not None:
            raise holder["exc"]
        return holder["value"]

    def _abort_with_dialog(exit_code: int, kind: str | None = None, title: str = "", msg: str = "") -> None:
        state.exit_code = exit_code

        def _do_abort() -> None:
            aborted.set()
            splash.close_immediately()
            if kind == "error":
                messagebox.showerror(title, msg)
            elif kind == "warning":
                messagebox.showwarning(title, msg)
            on_close()

        try:
            root.after(0, _do_abort)
        except tk.TclError:
            aborted.set()

    def _finalize_on_main() -> None:
        if aborted.is_set() or not root.winfo_exists():
            return
        storage = state.storage
        assert storage is not None
        app_cls = state.app_cls
        if app_cls is None:
            from rbx_manager.ui.app_shell import App as app_cls

        # Reconcile theme in case accounts.json was migrated from legacy location
        actual_spec = theme_registry.resolve_saved_theme(storage.theme, storage.skin)
        if actual_spec.id != peek_spec.id or actual_spec.appearance_mode != theme.CURRENT_MODE:
            theme_registry.apply_saved_theme(root, storage)

        splash.flush_now(0.92, "Preparing workspace...")
        app = app_cls(root, storage, initial_game_cache=state.initial_game_cache)
        app_ref["app"] = app

        try:
            from rbx_manager.updater.updater import mark_boot_healthy

            mark_boot_healthy()
        except Exception:
            pass

        for warn in storage.load_warnings:
            app.log(f"WARNING: {warn}")
        for warn in state.startup_warnings:
            app.log(f"WARNING: {warn}")
        if storage.vault_error:
            app.log(
                f"WARNING: cookies.vault could not be decrypted ({storage.vault_error}). "
                "Re-enter cookies via Edit."
            )
        if storage.read_only:
            app.log("WARNING: Storage is read-only because accounts.json could not be loaded or backed up.")
        if state.closed_count:
            app.log(f"Closed {state.closed_count} running Roblox client(s) before startup.")
        app.log("Holding ROBLOX_singletonMutex.")

        app.set_close_handler(on_close)
        root.protocol("WM_DELETE_WINDOW", on_close)

        def _show_deferred_dialogs() -> None:
            if not root.winfo_exists():
                return
            for kind, title, msg in state.deferred_dialogs:
                if kind == "error":
                    messagebox.showerror(title, msg, parent=root)
                else:
                    messagebox.showwarning(title, msg, parent=root)

        def _reveal_main() -> None:
            if aborted.is_set() or not root.winfo_exists():
                return
            _center_and_fade_in(root, on_shown=_show_deferred_dialogs if state.deferred_dialogs else None)

        splash.finish(on_complete=_reveal_main)

    def _startup_worker() -> None:
        try:
            # Stage 1: Import launcher & check environment off the UI thread
            splash.update_progress(0.08, "Initializing configuration...")
            from rbx_manager.roblox import launcher

            state.roblox_installed = launcher.is_roblox_installed()
            if not state.roblox_installed:
                state.deferred_dialogs.append(
                    (
                        "warning",
                        "Roblox not installed",
                        "The roblox-player: protocol is not registered.\n"
                        "Install Roblox, otherwise launching will fail.",
                    )
                )

            all_pids = launcher.get_all_player_pids()
            if all_pids:
                game_count = len(launcher.get_player_pids())
                if game_count:
                    prompt = (
                        f"{game_count} Roblox client(s) are currently running.\n\n"
                        "They must be closed so multi-instance can work.\n"
                        "Close them now?"
                    )
                else:
                    prompt = (
                        f"{len(all_pids)} Roblox background process(es) are currently running.\n\n"
                        "They must be closed so multi-instance can work.\n"
                        "Close them now?"
                    )
                splash.set_topmost(False)
                should_close = _run_on_main(lambda: messagebox.askyesno("Roblox is running", prompt))
                if not should_close:
                    _abort_with_dialog(0)
                    return
                splash.set_topmost(True)
                splash.update_progress(0.18, "Closing running Roblox clients...")
                closed_count, all_closed = launcher.close_all_clients_and_wait(timeout=5.0)
                state.closed_count = closed_count
                if not all_closed:
                    _abort_with_dialog(
                        1,
                        "error",
                        "Could not close Roblox",
                        "Some Roblox client(s) could not be closed automatically.\n"
                        "Please close them manually and reopen this app.",
                    )
                    return

            splash.update_progress(0.25, "Configuration ready")

            # Stage 2: Acquire Roblox multi-instance mutex (owned by main thread, retries off-thread)
            splash.update_progress(0.32, "Acquiring Roblox mutex...")
            mutex = _acquire_mutex_with_retry(timeout=1.5, run_on_main=_run_on_main, aborted=aborted)
            state.mutex = mutex
            atexit.register(mutex.release)
            if mutex.already_existed:
                _run_on_main(mutex.release)
                state.mutex = None
                _abort_with_dialog(
                    1,
                    "error",
                    "Mutex already held",
                    "ROBLOX_singletonMutex is already owned by another process "
                    "(another RobloxMultiManager window or another multi-instance tool).\n\n"
                    "Please close that process and reopen this app.",
                )
                return
            splash.update_progress(0.50, "Roblox mutex acquired")

            # Stage 3: Import storage/pywin32 & load account profiles + DPAPI cookie vault
            splash.update_progress(0.56, "Loading account profiles...")
            from rbx_manager.storage.app_storage import Storage

            storage = Storage()
            try:
                storage.load()
            except Exception as e:
                backup = storage.path.with_name(f"accounts.json.bad-{int(time.time())}")
                try:
                    if storage.path.exists():
                        os.replace(storage.path, backup)
                    state.deferred_dialogs.append(
                        (
                            "error",
                            "Load error",
                            f"Could not read accounts.json:\n{e}\n\n"
                            f"The unreadable file was backed up to:\n{backup}",
                        )
                    )
                except OSError:
                    storage.read_only = True
                    state.deferred_dialogs.append(
                        (
                            "error",
                            "Load error",
                            f"Could not read accounts.json:\n{e}\n\n"
                            "Could not back up the file, so saving is disabled to prevent data loss.",
                        )
                    )

            if storage.vault_error:
                state.deferred_dialogs.append(
                    (
                        "warning",
                        "Cookie vault could not be decrypted",
                        "Your saved accounts, recent places, and saved servers were loaded, "
                        "but stored cookies in cookies.vault could not be decrypted:\n"
                        f"{storage.vault_error}\n\n"
                        "Please edit each account to re-enter its .ROBLOSECURITY cookie.",
                    )
                )

            state.storage = storage
            acc_count = len(storage.accounts)
            splash.update_progress(
                0.72,
                f"Loaded {acc_count} account profile{'s' if acc_count != 1 else ''}",
            )

            # Stage 4: Pre-fetch initial game metadata + load heavy UI/vision modules in parallel
            active_pid = (
                storage.active_place_id
                or (storage.saved_games[0].place_id if storage.saved_games else "")
                or (storage.recent_places[0] if storage.recent_places else "")
            )
            splash.update_progress(0.78, "Connecting to game data...")

            # Kick off game metadata fetch concurrently while importing App/FarmController/cv2!
            meta_box: dict[str, Any] = {"info": None, "warn": None}
            meta_done = threading.Event()
            if active_pid:
                def _fetch_meta() -> None:
                    try:
                        info, warn = _prefetch_game_info_bounded(active_pid, timeout=1.8)
                        meta_box["info"] = info
                        meta_box["warn"] = warn
                    finally:
                        meta_done.set()

                threading.Thread(target=_fetch_meta, daemon=True, name="startup-meta-bg").start()
            else:
                meta_done.set()

            # Load App shell + prewarm pure-Pillow seasonal caches off-thread while meta fetches
            from rbx_manager.ui.app_shell import App

            state.app_cls = App
            try:
                theme.decorate(None, "splash_prewarm")
            except Exception:
                pass

            # Wait briefly for game metadata if still in flight (already overlaps with imports above)
            meta_done.wait(timeout=1.2)
            if active_pid:
                if meta_box["info"] is not None:
                    state.initial_game_cache[active_pid] = meta_box["info"]
                elif meta_box["warn"]:
                    state.startup_warnings.append(meta_box["warn"])

            splash.update_progress(0.92, "Preparing workspace...")
            if not aborted.is_set():
                root.after(0, _finalize_on_main)
        except Exception as exc:
            if aborted.is_set():
                return
            _abort_with_dialog(
                1,
                "error",
                "Startup error",
                f"An unexpected error occurred during startup:\n{exc.__class__.__name__}: {exc}",
            )

    root.protocol("WM_DELETE_WINDOW", on_close)
    threading.Thread(target=_startup_worker, daemon=True, name="startup-worker").start()

    try:
        root.mainloop()
    except KeyboardInterrupt:
        on_close()
    return state.exit_code


if __name__ == "__main__":
    sys.exit(main())
