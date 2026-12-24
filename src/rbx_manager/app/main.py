"""Entry point: clear running Roblox clients, acquire the singleton mutex, then run the UI."""
import atexit
import ctypes
import os
import sys
import time
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

from rbx_manager.roblox import launcher
from rbx_manager.app.single_instance import SingletonMutex
from rbx_manager.storage.app_storage import Storage
import theme
from rbx_manager.ui.app_shell import App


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


def _acquire_mutex_with_retry(timeout: float = 1.5) -> SingletonMutex:
    """Acquire ROBLOX_singletonMutex, briefly retrying if Windows is still freeing a closed client's handle."""
    deadline = time.time() + timeout
    while True:
        mutex = SingletonMutex()
        mutex.acquire()
        if not mutex.already_existed or time.time() >= deadline:
            return mutex
        mutex.release()
        time.sleep(0.1)


def _center_and_fade_in(root: ctk.CTk) -> None:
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
            theme.dark_title_bar(root, dark=(theme.CURRENT_MODE == "dark"))

            def _step(alpha: float) -> None:
                if not root.winfo_exists():
                    return
                nxt = min(1.0, alpha + 0.16)
                root.attributes("-alpha", nxt)
                if nxt < 1.0:
                    root.after(14, _step, nxt)

            root.after(10, _step, 0.0)

        root.after(10, _show_and_fade)
    except tk.TclError:
        root.deiconify()


def main() -> int:
    if sys.platform != "win32":
        print("This app only runs on Windows.")
        return 1

    _enable_dpi_awareness()

    ctk.set_default_color_theme("blue")
    root = ctk.CTk()

    if not launcher.is_roblox_installed():
        messagebox.showwarning("Roblox not installed",
                               "The roblox-player: protocol is not registered.\n"
                               "Install Roblox, otherwise launching will fail.")

    # Confirm with the user before closing any running Roblox clients so we can take ownership of the mutex cleanly.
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
        if not messagebox.askyesno("Roblox is running", prompt):
            root.destroy()
            return 0
    closed_count, all_closed = launcher.close_all_clients_and_wait(timeout=5.0)
    if not all_closed:
        messagebox.showerror(
            "Could not close Roblox",
            "Some Roblox client(s) could not be closed automatically.\n"
            "Please close them manually and reopen this app.",
        )
        root.destroy()
        return 1

    mutex = _acquire_mutex_with_retry(timeout=1.5)
    atexit.register(mutex.release)
    if mutex.already_existed:
        mutex.release()
        messagebox.showerror(
            "Mutex already held",
            "ROBLOX_singletonMutex is already owned by another process "
            "(another RobloxMultiManager window or another multi-instance tool).\n\n"
            "Please close that process and reopen this app.",
        )
        root.destroy()
        return 1

    storage = Storage()
    try:
        storage.load()
    except Exception as e:
        backup = storage.path.with_name(f"accounts.json.bad-{int(time.time())}")
        try:
            if storage.path.exists():
                os.replace(storage.path, backup)
            messagebox.showerror(
                "Load error",
                f"Could not read accounts.json:\n{e}\n\n"
                f"The unreadable file was backed up to:\n{backup}",
            )
        except OSError:
            storage.read_only = True
            messagebox.showerror(
                "Load error",
                f"Could not read accounts.json:\n{e}\n\n"
                "Could not back up the file, so saving is disabled to prevent data loss.",
            )

    if storage.vault_error:
        messagebox.showwarning(
            "Cookie vault could not be decrypted",
            "Your saved accounts, recent places, and saved servers were loaded, "
            "but stored cookies in cookies.vault could not be decrypted:\n"
            f"{storage.vault_error}\n\n"
            "Please edit each account to re-enter its .ROBLOSECURITY cookie.",
        )

    if storage.skin == "christmas":
        theme.apply_skin("christmas")
        theme.apply_theme(root, "dark")
    else:
        theme.apply_skin("default")

    app = App(root, storage)
    try:
        from rbx_manager.updater.updater import mark_boot_healthy

        mark_boot_healthy()
    except Exception:
        pass
    for warn in storage.load_warnings:
        app.log(f"WARNING: {warn}")
    if storage.vault_error:
        app.log(f"WARNING: cookies.vault could not be decrypted ({storage.vault_error}). Re-enter cookies via Edit.")
    if storage.read_only:
        app.log("WARNING: Storage is read-only because accounts.json could not be loaded or backed up.")
    if closed_count:
        app.log(f"Closed {closed_count} running Roblox client(s) before startup.")
    app.log("Holding ROBLOX_singletonMutex.")

    closed = False

    def on_close():
        nonlocal closed
        if closed:
            return
        closed = True
        try:
            app.farm.shutdown()
        except Exception:
            pass
        try:
            mutex.release()
        except Exception:
            pass
        try:
            root.destroy()
        except Exception:
            pass

    app.set_close_handler(on_close)
    root.protocol("WM_DELETE_WINDOW", on_close)
    _center_and_fade_in(root)
    try:
        root.mainloop()
    except KeyboardInterrupt:
        on_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
