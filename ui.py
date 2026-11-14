"""tkinter (ttk) window for managing and launching Roblox accounts.

Worker threads never touch widgets; they push messages onto self.q, and the
Tk main loop drains it every 100 ms via root.after.
"""
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

import launcher
import roblox_api
from storage import Account, Storage

LAUNCH_DELAY = 10  # seconds between client starts
IDLE, LAUNCHING, RUNNING, ERROR = "Idle", "Launching", "Running", "Error"


class AccountDialog(tk.Toplevel):
    def __init__(self, parent, title: str, account: Account | None = None):
        super().__init__(parent)
        self.title(title)
        self.resizable(False, False)
        self.transient(parent)
        self.result: tuple[str, str] | None = None
        self._editing = account is not None

        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, text="Label:").grid(row=0, column=0, sticky="w")
        self.label_var = tk.StringVar(value=account.label if account else "")
        ttk.Entry(frm, textvariable=self.label_var, width=50).grid(row=0, column=1, pady=4)

        ttk.Label(frm, text=".ROBLOSECURITY:").grid(row=1, column=0, sticky="w")
        self.cookie_var = tk.StringVar()
        ttk.Entry(frm, textvariable=self.cookie_var, width=50, show="*").grid(row=1, column=1, pady=4)
        if self._editing:
            ttk.Label(frm, text="Leave cookie empty to keep the current one.", foreground="gray").grid(
                row=2, column=1, sticky="w")

        btns = ttk.Frame(frm)
        btns.grid(row=3, column=0, columnspan=2, pady=(10, 0), sticky="e")
        ttk.Button(btns, text="Save", command=self._ok).pack(side="left", padx=4)
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="left")
        self.bind("<Return>", lambda _e: self._ok())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.grab_set()
        self.wait_window()

    def _ok(self):
        label, cookie = self.label_var.get().strip(), self.cookie_var.get().strip()
        if not label:
            messagebox.showwarning("Missing label", "Please enter a label.", parent=self)
            return
        if not cookie and not self._editing:
            messagebox.showwarning("Missing cookie", "Please paste the .ROBLOSECURITY cookie.", parent=self)
            return
        self.result = (label, cookie)
        self.destroy()


class App:
    def __init__(self, root: tk.Tk, storage: Storage):
        self.root = root
        self.storage = storage
        self.q: queue.Queue = queue.Queue()
        self.status: dict[str, str] = {a.id: IDLE for a in storage.accounts}
        self.pids: dict[str, int] = {}
        self.busy = False

        root.title("Roblox Multi-Account Manager")
        root.geometry("760x560")
        root.minsize(640, 460)
        self._build()
        self._refresh_tree()
        self.root.after(100, self._drain_queue)
        threading.Thread(target=self._monitor_clients, daemon=True).start()

    # ---------- layout ----------
    def _build(self):
        main = ttk.Frame(self.root, padding=8)
        main.pack(fill="both", expand=True)

        cols = ("label", "username", "cookie", "status")
        self.tree = ttk.Treeview(main, columns=cols, show="headings", height=8, selectmode="extended")
        for col, text, w in zip(cols, ("Label", "Username", "Cookie", "Status"), (180, 180, 140, 100)):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=w, anchor="w")
        self.tree.pack(fill="x")
        self.tree.bind("<Double-1>", lambda _e: self.edit_account())

        acc_btns = ttk.Frame(main)
        acc_btns.pack(fill="x", pady=6)
        for text, cmd in (("Add", self.add_account), ("Edit", self.edit_account),
                          ("Remove", self.remove_account), ("Validate", self.validate_selected)):
            ttk.Button(acc_btns, text=text, command=cmd).pack(side="left", padx=(0, 4))

        launch = ttk.LabelFrame(main, text="Launch", padding=8)
        launch.pack(fill="x", pady=4)
        ttk.Label(launch, text="Place ID:").pack(side="left")
        self.place_var = tk.StringVar(value=self.storage.recent_places[0] if self.storage.recent_places else "")
        self.place_box = ttk.Combobox(launch, textvariable=self.place_var, width=16,
                                      values=self.storage.recent_places)
        self.place_box.pack(side="left", padx=(4, 12))
        self.btn_launch_sel = ttk.Button(launch, text="Launch selected", command=self.launch_selected)
        self.btn_launch_all = ttk.Button(launch, text="Launch all", command=self.launch_all)
        self.btn_close = ttk.Button(launch, text="Close all Roblox clients", command=self.close_all)
        for b in (self.btn_launch_sel, self.btn_launch_all, self.btn_close):
            b.pack(side="left", padx=(0, 4))

        ttk.Label(main, text="Log").pack(anchor="w", pady=(6, 0))
        self.log_box = ScrolledText(main, height=12, state="disabled", font=("Consolas", 9))
        self.log_box.pack(fill="both", expand=True)

    # ---------- thread-safe messaging ----------
    def post(self, kind: str, *args):
        self.q.put((kind, *args))

    def log(self, msg: str):
        self.post("log", msg)

    def _drain_queue(self):
        try:
            while True:
                kind, *args = self.q.get_nowait()
                if kind == "log":
                    self._append_log(args[0])
                elif kind == "status":
                    self.status[args[0]] = args[1]
                    self._refresh_tree()
                elif kind == "username":
                    self._set_username(*args)
                elif kind == "alive":
                    self._update_alive(args[0])
                elif kind == "done":
                    self._set_busy(False)
        except queue.Empty:
            pass
        self.root.after(100, self._drain_queue)

    def _append_log(self, msg: str):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", f"[{time.strftime('%H:%M:%S')}] {msg}\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _refresh_tree(self):
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        for a in self.storage.accounts:
            self.tree.insert("", "end", iid=a.id, values=(
                a.label, a.username or "-", a.masked_cookie, self.status.get(a.id, IDLE)))
        self.tree.selection_set([s for s in selected if self.tree.exists(s)])

    def _set_busy(self, busy: bool):
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.btn_launch_sel.configure(state=state)
        self.btn_launch_all.configure(state=state)

    def _find(self, acc_id: str) -> Account | None:
        return next((a for a in self.storage.accounts if a.id == acc_id), None)

    def _selected_accounts(self) -> list[Account]:
        return [a for a in self.storage.accounts if a.id in self.tree.selection()]

    # ---------- account CRUD ----------
    def add_account(self):
        dlg = AccountDialog(self.root, "Add account")
        if not dlg.result:
            return
        acc = Account.create(*dlg.result)
        self.storage.accounts.append(acc)
        self.status[acc.id] = IDLE
        self.storage.save()
        self._refresh_tree()
        self.log(f"Added account '{acc.label}'. Validating...")
        self._start_validate([acc])

    def edit_account(self):
        accs = self._selected_accounts()
        if len(accs) != 1:
            messagebox.showinfo("Edit", "Select exactly one account to edit.")
            return
        acc = accs[0]
        dlg = AccountDialog(self.root, "Edit account", acc)
        if not dlg.result:
            return
        label, cookie = dlg.result
        acc.label = label
        if cookie:
            acc.set_cookie(cookie)
            acc.username = ""
        self.storage.save()
        self._refresh_tree()
        self.log(f"Updated account '{acc.label}'.")
        if cookie:
            self._start_validate([acc])

    def remove_account(self):
        accs = self._selected_accounts()
        if not accs:
            return
        names = ", ".join(a.label for a in accs)
        if not messagebox.askyesno("Remove", f"Remove {names}?"):
            return
        for a in accs:
            self.storage.accounts.remove(a)
            self.status.pop(a.id, None)
            self.pids.pop(a.id, None)
        self.storage.save()
        self._refresh_tree()
        self.log(f"Removed: {names}")

    # ---------- validation ----------
    def validate_selected(self):
        accs = self._selected_accounts() or self.storage.accounts
        if accs:
            self._start_validate(accs)

    def _start_validate(self, accs: list[Account]):
        threading.Thread(target=self._validate_worker, args=(accs,), daemon=True).start()

    def _validate_worker(self, accs: list[Account]):
        for acc in accs:
            try:
                user = roblox_api.get_authenticated_user(acc.cookie)
                self.post("username", acc.id, user.get("name", ""))
                self.log(f"'{acc.label}' is valid: {user.get('name')} (id {user.get('id')})")
            except roblox_api.RobloxApiError as e:
                self.post("status", acc.id, ERROR)
                self.log(f"'{acc.label}': {e}")
            except Exception as e:  # e.g. DPAPI decrypt failure on another PC/user
                self.post("status", acc.id, ERROR)
                self.log(f"'{acc.label}': unexpected error: {e.__class__.__name__}: {e}")

    def _set_username(self, acc_id: str, name: str):
        acc = self._find(acc_id)
        if acc:
            acc.username = name
            if self.status.get(acc_id) == ERROR:
                self.status[acc_id] = IDLE
            self.storage.save()
            self._refresh_tree()

    # ---------- launching ----------
    def launch_selected(self):
        accs = self._selected_accounts()
        if not accs:
            messagebox.showinfo("Launch", "Select one or more accounts first.")
            return
        self._start_launch(accs)

    def launch_all(self):
        if not self.storage.accounts:
            messagebox.showinfo("Launch", "Add some accounts first.")
            return
        self._start_launch(list(self.storage.accounts))

    def _start_launch(self, accs: list[Account]):
        if self.busy:
            return
        place_id = self.place_var.get().strip()
        if not place_id.isdigit():
            messagebox.showwarning("Place ID", "Enter a numeric Place ID.")
            return
        if not launcher.is_roblox_installed():
            messagebox.showerror("Roblox not installed", str(launcher.RobloxNotInstalledError()))
            return
        self.storage.add_recent_place(place_id)
        self.storage.save()
        self.place_box.configure(values=self.storage.recent_places)
        self._set_busy(True)
        threading.Thread(target=self._launch_worker, args=(accs, place_id), daemon=True).start()

    def _launch_worker(self, accs: list[Account], place_id: str):
        self.log(f"Launching {len(accs)} account(s) into place {place_id}...")
        try:
            for i, acc in enumerate(accs):
                if i > 0:
                    self.log(f"Waiting {LAUNCH_DELAY}s before next launch...")
                    time.sleep(LAUNCH_DELAY)
                self._launch_one(acc, place_id)
        finally:
            self.log("Launch queue finished.")
            self.post("done")

    def _launch_one(self, acc: Account, place_id: str):
        self.post("status", acc.id, LAUNCHING)
        try:
            self.log(f"'{acc.label}': requesting auth ticket...")
            ticket = roblox_api.get_auth_ticket(acc.cookie)
            before = launcher.get_player_pids()
            launcher.launch(ticket, place_id)
            self.log(f"'{acc.label}': client starting...")
            pid = launcher.wait_for_new_pid(before)
            if pid is None:
                self.post("status", acc.id, ERROR)
                self.log(f"'{acc.label}': no new Roblox client detected. "
                         "If only one client ever runs, the mutex trick may be broken (see README).")
                return
            self.pids[acc.id] = pid
            self.post("status", acc.id, RUNNING)
            self.log(f"'{acc.label}': running (PID {pid}).")
        except (roblox_api.RobloxApiError, launcher.RobloxNotInstalledError) as e:
            self.post("status", acc.id, ERROR)
            self.log(f"'{acc.label}': {e}")
        except Exception as e:
            self.post("status", acc.id, ERROR)
            self.log(f"'{acc.label}': unexpected error: {e.__class__.__name__}: {e}")

    def close_all(self):
        if not messagebox.askyesno("Close all", "Force-close all running Roblox clients?"):
            return
        threading.Thread(target=self._close_worker, daemon=True).start()

    def _close_worker(self):
        n = launcher.close_all_clients()
        self.log(f"Closed {n} Roblox client(s)." if n else "No Roblox clients were running.")

    # ---------- process monitoring ----------
    def _monitor_clients(self):
        while True:
            time.sleep(3)
            try:
                self.post("alive", launcher.get_player_pids())
            except Exception:
                pass

    def _update_alive(self, alive: set[int]):
        changed = False
        for acc_id, pid in list(self.pids.items()):
            if pid not in alive:
                del self.pids[acc_id]
                if self.status.get(acc_id) == RUNNING:
                    self.status[acc_id] = IDLE
                    changed = True
                acc = self._find(acc_id)
                self._append_log(f"'{acc.label if acc else acc_id}': client exited.")
        if changed:
            self._refresh_tree()
