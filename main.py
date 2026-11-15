"""Entry point: acquire the Roblox singleton mutex, then run the UI."""
import atexit
import sys
import tkinter as tk
from tkinter import messagebox

import launcher
from mutex import SingletonMutex
from storage import Storage
from ui import App


def main() -> int:
    if sys.platform != "win32":
        print("This app only runs on Windows.")
        return 1

    root = tk.Tk()
    root.withdraw()

    if not launcher.is_roblox_installed():
        messagebox.showwarning("Roblox not installed",
                               "The roblox-player: protocol is not registered.\n"
                               "Install Roblox, otherwise launching will fail.")

    # A running client already owns the mutex, so we must close it before we can take ownership.
    running = launcher.get_player_pids()
    if running and messagebox.askyesno(
            "Roblox already running",
            f"{len(running)} Roblox client(s) are already open.\n"
            "Multi-instance only works if this app grabs the mutex first.\n\n"
            "Close them now?"):
        launcher.close_all_clients()
        root.after(1500)  # give Windows a moment to free the mutex

    mutex = SingletonMutex()
    mutex.acquire()
    atexit.register(mutex.release)
    if mutex.already_existed:
        messagebox.showwarning("Mutex already held",
                               "ROBLOX_singletonMutex is already owned by another process "
                               "(an open Roblox client or another multi-instance tool).\n"
                               "Only one client may run until that process is closed and this app restarted.")

    storage = Storage()
    try:
        storage.load()
    except Exception as e:
        messagebox.showerror("Load error", f"Could not read accounts.json:\n{e}")

    app = App(root, storage, mutex_ok=not mutex.already_existed)
    app.log("Holding ROBLOX_singletonMutex." if not mutex.already_existed
            else "WARNING: mutex was already held by another process.")

    def on_close():
        mutex.release()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.deiconify()
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
