"""Entry point: clear running Roblox clients, acquire the singleton mutex, then run the UI."""
import atexit
import ctypes
import sys
import time
import tkinter as tk
from tkinter import messagebox

import launcher
from mutex import SingletonMutex
from storage import Storage
import theme
from ui import App


def _enable_dpi_awareness() -> None:
    """Enable per-monitor DPI awareness on Windows so fonts and icons render crisply."""
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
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


def _center_and_fade_in(root: tk.Tk) -> None:
    """Size for DPI, center on screen, and smoothly fade in to avoid startup flicker."""
    root.update_idletasks()
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    req_w, req_h = root.winfo_reqwidth(), root.winfo_reqheight()
    w = min(sw - 40, max(960, req_w + 20))
    h = min(sh - 60, max(760, req_h + 20))
    min_w = min(w, max(820, req_w))
    min_h = min(h, max(640, req_h))
    x = max(0, (sw - w) // 2)
    y = max(0, (sh - h) // 2)
    root.minsize(min_w, min_h)
    root.geometry(f"{w}x{h}+{x}+{y}")

    try:
        root.attributes("-alpha", 0.0)
        root.deiconify()
        root.update_idletasks()
        theme.dark_title_bar(root, dark=(theme.BG == theme.THEMES["dark"]["BG"]))

        def _step(alpha: float) -> None:
            if not root.winfo_exists():
                return
            nxt = min(1.0, alpha + 0.14)
            root.attributes("-alpha", nxt)
            if nxt < 1.0:
                root.after(14, _step, nxt)

        root.after(10, _step, 0.0)
    except tk.TclError:
        root.deiconify()


def main() -> int:
    if sys.platform != "win32":
        print("This app only runs on Windows.")
        return 1

    _enable_dpi_awareness()

    root = tk.Tk()
    root.withdraw()

    if not launcher.is_roblox_installed():
        messagebox.showwarning("Roblox not installed",
                               "The roblox-player: protocol is not registered.\n"
                               "Install Roblox, otherwise launching will fail.")

    # Confirm with the user before closing any running Roblox clients so we can take ownership of the mutex cleanly.
    if launcher.has_any_player_process():
        running = len(launcher.get_player_pids())
        if not messagebox.askyesno(
            "Roblox is running",
            f"{running} Roblox client(s) are currently running.\n\n"
            "They must be closed so multi-instance can work.\n"
            "Close them now?",
        ):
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
        messagebox.showerror("Load error", f"Could not read accounts.json:\n{e}")

    if storage.vault_error:
        messagebox.showwarning(
            "Cookie vault could not be decrypted",
            "Your saved accounts, recent places, and saved servers were loaded, "
            "but stored cookies in cookies.vault could not be decrypted:\n"
            f"{storage.vault_error}\n\n"
            "Please edit each account to re-enter its .ROBLOSECURITY cookie.",
        )

    app = App(root, storage, mutex_ok=not mutex.already_existed)
    if storage.vault_error:
        app.log(f"WARNING: cookies.vault could not be decrypted ({storage.vault_error}). Re-enter cookies via Edit.")
    if closed_count:
        app.log(f"Closed {closed_count} running Roblox client(s) before startup.")
    app.log("Holding ROBLOX_singletonMutex." if not mutex.already_existed
            else "WARNING: mutex was already held by another process.")

    def on_close():
        mutex.release()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    _center_and_fade_in(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
