"""tkinter (ttk) window for managing and launching Roblox accounts.

Worker threads never touch widgets; they push messages onto self.q, and the
Tk main loop drains it every 100 ms via root.after.
"""
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

import launcher
import roblox_api
import theme
from storage import Account, SavedServer, Storage

LAUNCH_DELAY = 10  # seconds between client starts
IDLE, LAUNCHING, RUNNING, ERROR = "Idle", "Launching", "Running", "Error"
MODE_AUTO = "Auto (Default)"
MODE_RANDOM = "Random Server"
MODE_LOWEST = "Lowest Players"
MODE_SAME = "Same Server"
SERVER_MODES = (MODE_AUTO, MODE_RANDOM, MODE_LOWEST, MODE_SAME)


def _select_all(widget: tk.Widget) -> None:
    """Select all text in an Entry or Combobox widget."""
    widget.focus_set()
    widget.select_range(0, "end")
    widget.icursor("end")


def _show_text_context_menu(event: tk.Event) -> str | None:
    """Show a Cut / Copy / Paste / Select All context menu for editable text inputs."""
    widget = event.widget
    if str(widget.cget("state")) in ("disabled", "readonly"):
        return None

    widget.focus_set()

    has_sel = bool(widget.selection_present())
    has_text = bool(widget.get())
    try:
        has_clip = bool(widget.clipboard_get())
    except tk.TclError:
        has_clip = False

    prev_menu = getattr(widget, "_text_ctx_menu", None)
    if prev_menu is not None:
        prev_menu.destroy()

    menu = tk.Menu(
        widget,
        tearoff=0,
        bg=theme.SURFACE_2,
        fg=theme.TEXT,
        activebackground=theme.BLUE,
        activeforeground="#FFFFFF",
        disabledforeground=theme.TEXT_DIM,
        borderwidth=0,
    )
    widget._text_ctx_menu = menu  # keep reference so Tcl menu stays alive until dismissed

    menu.add_command(
        label="Cut",
        state="normal" if has_sel else "disabled",
        command=lambda: widget.event_generate("<<Cut>>"),
    )
    menu.add_command(
        label="Copy",
        state="normal" if has_sel else "disabled",
        command=lambda: widget.event_generate("<<Copy>>"),
    )
    menu.add_command(
        label="Paste",
        state="normal" if has_clip else "disabled",
        command=lambda: widget.event_generate("<<Paste>>"),
    )
    menu.add_separator()
    menu.add_command(
        label="Select All",
        state="normal" if has_text else "disabled",
        command=lambda: _select_all(widget),
    )

    try:
        menu.tk_popup(event.x_root, event.y_root)
    finally:
        menu.grab_release()
    return "break"


def _bind_text_context_menus(root: tk.Tk) -> None:
    """Attach right-click Cut/Copy/Paste/Select All menu to all text input widgets."""
    for cls in ("Entry", "TEntry", "TCombobox"):
        root.bind_class(cls, "<Button-3>", _show_text_context_menu, add="+")


class AccountDialog(tk.Toplevel):
    def __init__(self, parent, title: str, account: Account | None = None):
        super().__init__(parent)
        self.title(title)
        self.resizable(False, False)
        self.transient(parent)
        self.configure(bg=theme.SURFACE)
        self.result: tuple[str, str] | None = None
        self._editing = account is not None

        frm = ttk.Frame(self, padding=20, style="Card.TFrame")
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, text="Label", style="Card.TLabel").grid(row=0, column=0, sticky="w")
        self.label_var = tk.StringVar(value=account.label if account else "")
        ttk.Entry(frm, textvariable=self.label_var, width=50).grid(row=1, column=0, pady=(4, 12), sticky="we")

        ttk.Label(frm, text=".ROBLOSECURITY cookie", style="Card.TLabel").grid(row=2, column=0, sticky="w")
        self.cookie_var = tk.StringVar()
        ttk.Entry(frm, textvariable=self.cookie_var, width=50, show="*").grid(row=3, column=0, pady=(4, 0), sticky="we")
        if self._editing:
            ttk.Label(frm, text="Leave cookie empty to keep the current one.", style="Dim.TLabel").grid(
                row=4, column=0, sticky="w", pady=(4, 0))

        btns = ttk.Frame(frm, style="Card.TFrame")
        btns.grid(row=5, column=0, pady=(18, 0), sticky="e")
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="left", padx=(0, 8))
        ttk.Button(btns, text="Save", style="Primary.TButton", command=self._ok).pack(side="left")
        self.bind("<Return>", lambda _e: self._ok())
        self.bind("<Escape>", lambda _e: self.destroy())
        theme.dark_title_bar(self, dark=(theme.BG == theme.THEMES["dark"]["BG"]))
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


class SaveServerDialog(tk.Toplevel):
    def __init__(self, parent, place_id: str = "", job_id: str = "", default_name: str = ""):
        super().__init__(parent)
        self.title("Save Server")
        self.resizable(False, False)
        self.transient(parent)
        self.configure(bg=theme.SURFACE)
        self.result: tuple[str, str, str] | None = None

        frm = ttk.Frame(self, padding=20, style="Card.TFrame")
        frm.pack(fill="both", expand=True)

        ttk.Label(frm, text="Server Name", style="Card.TLabel").grid(row=0, column=0, sticky="w")
        self.name_var = tk.StringVar(value=default_name)
        ttk.Entry(frm, textvariable=self.name_var, width=48).grid(row=1, column=0, pady=(4, 12), sticky="we")

        ttk.Label(frm, text="Place ID", style="Card.TLabel").grid(row=2, column=0, sticky="w")
        self.place_var = tk.StringVar(value=place_id)
        ttk.Entry(frm, textvariable=self.place_var, width=48).grid(row=3, column=0, pady=(4, 12), sticky="we")

        ttk.Label(frm, text="Server Job ID", style="Card.TLabel").grid(row=4, column=0, sticky="w")
        self.job_var = tk.StringVar(value=job_id)
        ttk.Entry(frm, textvariable=self.job_var, width=48).grid(row=5, column=0, pady=(4, 0), sticky="we")
        if not job_id:
            ttk.Label(
                frm,
                text="Tip: Join using Random / Lowest / Same / Hop to auto-fill Job ID.",
                style="Dim.TLabel",
            ).grid(row=6, column=0, sticky="w", pady=(6, 0))

        btns = ttk.Frame(frm, style="Card.TFrame")
        btns.grid(row=7, column=0, pady=(18, 0), sticky="e")
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="left", padx=(0, 8))
        ttk.Button(btns, text="Save", style="Primary.TButton", command=self._ok).pack(side="left")
        self.bind("<Return>", lambda _e: self._ok())
        self.bind("<Escape>", lambda _e: self.destroy())
        theme.dark_title_bar(self, dark=(theme.BG == theme.THEMES["dark"]["BG"]))
        self.grab_set()
        self.wait_window()

    def _ok(self):
        name = self.name_var.get().strip()
        place_id = launcher.parse_place_id(self.place_var.get())
        job_id = self.job_var.get().strip()
        if not name:
            messagebox.showwarning("Missing name", "Please enter a name for this server.", parent=self)
            return
        if not place_id:
            messagebox.showwarning("Invalid Place ID", "Enter a numeric Place ID or game URL.", parent=self)
            return
        if not job_id:
            messagebox.showwarning("Missing Job ID", "Enter a Server Job ID.", parent=self)
            return
        self.result = (name, place_id, job_id)
        self.destroy()


class App:
    def __init__(self, root: tk.Tk, storage: Storage, mutex_ok: bool = True):
        self.root = root
        self.storage = storage
        self.mutex_ok = mutex_ok
        self.q: queue.Queue = queue.Queue()
        self.status: dict[str, str] = {a.id: IDLE for a in storage.accounts}
        self.pids: dict[str, int] = {}
        self.job_ids: dict[str, str] = {}
        self.place_ids: dict[str, str] = {}
        self.busy = False

        root.title("Roblox Multi-Account Manager")
        root.geometry("960x760")
        root.minsize(820, 640)
        self.font = theme.apply_theme(root, self.storage.theme)
        theme.apply_window_icon(root)
        _bind_text_context_menus(root)
        self._build()
        self._refresh_tree()
        self.root.after(100, self._drain_queue)
        threading.Thread(target=self._monitor_clients, daemon=True).start()

    # ---------- layout ----------
    def _build(self):
        main = ttk.Frame(self.root, padding=(24, 14))
        main.pack(fill="both", expand=True)

        # Header: Logo + Title on left, Theme Toggle + Live Status Pill on right.
        header = ttk.Frame(main)
        header.pack(fill="x", pady=(0, 12))
        self.logo_widget = theme.draw_logo(header)
        self.logo_widget.pack(side="left", padx=(0, 12))
        titles = ttk.Frame(header)
        titles.pack(side="left")
        ttk.Label(titles, text="Multi-Account Manager", style="Title.TLabel").pack(anchor="w")
        ttk.Label(titles, text="Launch & server-hop multiple Roblox accounts", style="Subtitle.TLabel").pack(anchor="w")

        right_hdr = ttk.Frame(header)
        right_hdr.pack(side="right", anchor="e")

        self.theme_btn = ttk.Button(
            right_hdr,
            text="☀  Light" if self.storage.theme == "dark" else "🌙  Dark",
            style="Small.TButton",
            command=self.toggle_theme,
        )
        self.theme_btn.pack(side="right", padx=(10, 0))

        pill_outer, pill = theme.make_card(right_hdr, padding=(12, 6))
        pill_outer.pack(side="right")
        self.mutex_lbl = tk.Label(
            pill,
            text="●  Mutex Active" if self.mutex_ok else "●  Mutex Warning",
            bg=theme.SURFACE,
            fg=theme.GREEN if self.mutex_ok else theme.YELLOW,
            font=(self.font, 9, "bold"),
        )
        self.mutex_lbl.pack(side="left")
        ttk.Label(pill, text="  |  ", style="Dim.TLabel").pack(side="left")
        self.running_lbl = tk.Label(
            pill, text="0 Running", bg=theme.SURFACE, fg=theme.TEXT_DIM, font=(self.font, 9, "bold")
        )
        self.running_lbl.pack(side="left")

        # Launch Card: Row 1 = Place ID & Server Mode with micro-labels; Row 2 = Action buttons.
        launch_outer, launch = theme.make_card(main, padding=14)
        launch_outer.pack(fill="x", pady=(0, 12))

        row_top = ttk.Frame(launch, style="Card.TFrame")
        row_top.pack(fill="x", pady=(0, 14))
        row_top.columnconfigure(0, weight=1)

        place_col = ttk.Frame(row_top, style="Card.TFrame")
        place_col.grid(row=0, column=0, sticky="we", padx=(0, 16))
        ttk.Label(place_col, text="PLACE ID OR GAME URL", style="Micro.TLabel").pack(anchor="w", pady=(0, 4))
        self.place_var = tk.StringVar(value=self.storage.recent_places[0] if self.storage.recent_places else "")
        self.place_box = ttk.Combobox(place_col, textvariable=self.place_var,
                                      values=self.storage.recent_places, font=(self.font, 11))
        self.place_box.pack(fill="x")

        mode_col = ttk.Frame(row_top, style="Card.TFrame")
        mode_col.grid(row=0, column=1, sticky="e")
        ttk.Label(mode_col, text="SERVER MODE", style="Micro.TLabel").pack(anchor="w", pady=(0, 4))
        self.server_mode_var = tk.StringVar(value=MODE_AUTO)
        self.server_mode_box = ttk.Combobox(mode_col, textvariable=self.server_mode_var, width=18,
                                            values=SERVER_MODES, state="readonly", font=(self.font, 10))
        self.server_mode_box.pack(fill="x")

        row_btns = ttk.Frame(launch, style="Card.TFrame")
        row_btns.pack(fill="x")
        self.btn_launch_all = ttk.Button(row_btns, text="▶  Launch all", style="Play.TButton", command=self.launch_all)
        self.btn_launch_sel = ttk.Button(row_btns, text="Launch selected", style="Primary.TButton",
                                         command=self.launch_selected)
        self.btn_hop = ttk.Button(row_btns, text="⇄  Server Hop", style="Hop.TButton", command=self.hop_server)
        self.btn_rejoin = ttk.Button(row_btns, text="↻  Rejoin", style="TButton", command=self.rejoin)
        self.btn_close = ttk.Button(row_btns, text="✕  Close all", style="Danger.TButton", command=self.close_all)
        self.btn_launch_all.pack(side="left", padx=(0, 8))
        self.btn_launch_sel.pack(side="left", padx=(0, 8))
        self.btn_hop.pack(side="left", padx=(0, 8))
        self.btn_rejoin.pack(side="left")
        self.btn_close.pack(side="right")

        row_saved = ttk.Frame(launch, style="Card.TFrame")
        row_saved.pack(fill="x", pady=(12, 0))
        ttk.Label(row_saved, text="SAVED SERVERS", style="Micro.TLabel").pack(anchor="w", pady=(0, 4))
        saved_ctrl = ttk.Frame(row_saved, style="Card.TFrame")
        saved_ctrl.pack(fill="x")
        self.saved_srv_var = tk.StringVar()
        self.saved_srv_box = ttk.Combobox(
            saved_ctrl, textvariable=self.saved_srv_var, state="readonly", font=(self.font, 10)
        )
        self.saved_srv_box.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.btn_join_saved = ttk.Button(
            saved_ctrl, text="▶  Join Saved", style="Primary.TButton", command=self.join_saved_server
        )
        self.btn_join_saved.pack(side="left", padx=(0, 6))
        ttk.Button(
            saved_ctrl, text="★  Save Server", style="Small.TButton", command=self.save_current_server
        ).pack(side="left", padx=(0, 6))
        ttk.Button(
            saved_ctrl, text="✕", style="Small.TButton", command=self.remove_saved_server
        ).pack(side="left")
        self._refresh_saved_servers()

        # Accounts Section
        acc_head = ttk.Frame(main)
        acc_head.pack(fill="x", pady=(0, 8))
        ttk.Label(acc_head, text="Accounts", style="Section.TLabel").pack(side="left")
        self.acc_count_lbl = ttk.Label(acc_head, text="", style="Count.TLabel")
        self.acc_count_lbl.pack(side="left", padx=(8, 0))
        for text, cmd, style in (("Validate", self.validate_selected, "Small.TButton"),
                                 ("Remove", self.remove_account, "Small.TButton"),
                                 ("Edit", self.edit_account, "Small.TButton"),
                                 ("+  Add account", self.add_account, "Primary.TButton")):
            ttk.Button(acc_head, text=text, style=style, command=cmd).pack(side="right", padx=(8, 0))

        tree_outer, tree_card = theme.make_card(main, padding=0)
        tree_outer.pack(fill="x")
        cols = ("label", "username", "cookie", "server", "status")
        self.tree = ttk.Treeview(tree_card, columns=cols, show="headings", height=4, selectmode="extended")
        col_defs = (
            ("label", "LABEL", 170, True),
            ("username", "USERNAME", 190, True),
            ("cookie", "COOKIE", 130, False),
            ("server", "SERVER", 130, False),
            ("status", "STATUS", 120, False),
        )
        for col, text, w, stretch in col_defs:
            self.tree.heading(col, text=text, anchor="w")
            self.tree.column(col, width=w, minwidth=80, stretch=stretch, anchor="w")
        for status, color in theme.STATUS_COLORS.items():
            self.tree.tag_configure(status, foreground=color)
        tree_scroll = ttk.Scrollbar(tree_card, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=tree_scroll.set)
        tree_scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="x", expand=True)
        self.tree.bind("<Double-1>", lambda _e: self.edit_account())
        self.tree.bind("<Button-3>", self._show_context_menu)

        self.ctx_menu = tk.Menu(
            self.root, tearoff=0, bg=theme.SURFACE_2, fg=theme.TEXT,
            activebackground=theme.BLUE, activeforeground="#FFFFFF", borderwidth=0,
        )
        self.ctx_menu.add_command(label="▶  Launch", command=self.launch_selected)
        self.ctx_menu.add_command(label="⇄  Server Hop", command=self.hop_server)
        self.ctx_menu.add_command(label="↻  Rejoin", command=self.rejoin)
        self.ctx_menu.add_separator()
        self.ctx_menu.add_command(label="★  Save Current Server", command=self.save_current_server)
        self.ctx_menu.add_separator()
        self.ctx_menu.add_command(label="Validate", command=self.validate_selected)
        self.ctx_menu.add_command(label="Edit", command=self.edit_account)
        self.ctx_menu.add_command(label="Remove", command=self.remove_account)

        # Activity Log Section
        log_head = ttk.Frame(main)
        log_head.pack(fill="x", pady=(12, 6))
        ttk.Label(log_head, text="Activity", style="Section.TLabel").pack(side="left")
        ttk.Button(log_head, text="Clear", style="Small.TButton", command=self._clear_log).pack(side="right")

        log_outer, log_frame = theme.make_card(main, padding=0)
        log_outer.pack(fill="both", expand=True)
        self.log_box = tk.Text(log_frame, height=7, state="disabled", font=("Consolas", 9),
                               bg=theme.SURFACE, fg=theme.TEXT_DIM, insertbackground=theme.TEXT,
                               relief="flat", borderwidth=0, padx=12, pady=10, wrap="word")
        self.log_box.tag_configure("time", foreground=theme.TIME_TEXT)
        self.log_box.tag_configure("ok", foreground=theme.GREEN)
        self.log_box.tag_configure("warn", foreground=theme.YELLOW)
        self.log_box.tag_configure("err", foreground=theme.RED)
        self.log_box.tag_configure("info", foreground=theme.TEXT_DIM)
        scroll = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_box.yview)
        self.log_box.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log_box.pack(side="left", fill="both", expand=True)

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
                elif kind == "closing":
                    acc_id = args[0]
                    self.pids.pop(acc_id, None)
                    self.job_ids.pop(acc_id, None)
                    self.place_ids.pop(acc_id, None)
                elif kind == "started":
                    acc_id, pid, job_id, place_id = args
                    self.pids[acc_id] = pid
                    self.place_ids[acc_id] = place_id
                    if job_id:
                        self.job_ids[acc_id] = job_id
                    else:
                        self.job_ids.pop(acc_id, None)
                    self.status[acc_id] = RUNNING
                    self._refresh_tree()
                elif kind == "cleared":
                    self.pids.clear()
                    self.job_ids.clear()
                    self.place_ids.clear()
                    for a in self.storage.accounts:
                        if self.status.get(a.id) == RUNNING:
                            self.status[a.id] = IDLE
                    self._refresh_tree()
                elif kind == "alive":
                    self._update_alive(args[0])
                elif kind == "done":
                    self._set_busy(False)
        except queue.Empty:
            pass
        self.root.after(100, self._drain_queue)

    def _append_log(self, msg: str):
        low = msg.lower()
        if any(k in low for k in ("error", "failed", "invalid", "no new roblox", "rate limited")):
            tag = "err"
        elif any(k in low for k in ("warning", "waiting", "closed/unreachable")):
            tag = "warn"
        elif any(k in low for k in ("running (pid", "is valid:", "holding roblox_singletonmutex")):
            tag = "ok"
        else:
            tag = "info"

        self.log_box.configure(state="normal")
        self.log_box.insert("end", f"[{time.strftime('%H:%M:%S')}] ", "time")
        self.log_box.insert("end", f"{msg}\n", tag)
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def toggle_theme(self):
        self.storage.theme = "light" if self.storage.theme == "dark" else "dark"
        self.storage.save()
        theme.apply_theme(self.root, self.storage.theme)
        self.theme_btn.configure(text="☀  Light" if self.storage.theme == "dark" else "🌙  Dark")
        self.logo_widget.configure(bg=theme.BG)
        self.mutex_lbl.configure(bg=theme.SURFACE)
        self.running_lbl.configure(bg=theme.SURFACE)
        self.ctx_menu.configure(bg=theme.SURFACE_2, fg=theme.TEXT, activeforeground="#FFFFFF")
        self.log_box.configure(bg=theme.SURFACE, fg=theme.TEXT_DIM, insertbackground=theme.TEXT)
        self.log_box.tag_configure("time", foreground=theme.TIME_TEXT)
        self.log_box.tag_configure("info", foreground=theme.TEXT_DIM)
        self.tree.tag_configure(IDLE, foreground=theme.STATUS_COLORS[IDLE])
        self._refresh_tree()

    def _clear_log(self):
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def _show_context_menu(self, event):
        row = self.tree.identify_row(event.y)
        if row:
            if row not in self.tree.selection():
                self.tree.selection_set(row)
            self.ctx_menu.tk_popup(event.x_root, event.y_root)

    def _refresh_tree(self):
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        running_cnt = 0
        for a in self.storage.accounts:
            status = self.status.get(a.id, IDLE)
            if status == RUNNING:
                running_cnt += 1
            jid = self.job_ids.get(a.id)
            srv_text = (jid[:8] + "…" if jid else ("Auto" if status == RUNNING else "-"))
            self.tree.insert("", "end", iid=a.id, tags=(status,), values=(
                a.label, a.username or "-", a.masked_cookie, srv_text, f"●  {status}"))
        self.tree.selection_set([s for s in selected if self.tree.exists(s)])
        total = len(self.storage.accounts)
        self.acc_count_lbl.configure(text=f"({total})")
        self.running_lbl.configure(
            text=f"{running_cnt} / {total} Running",
            fg=theme.GREEN if running_cnt else theme.TEXT_DIM,
        )

    def _set_busy(self, busy: bool):
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.btn_launch_sel.configure(state=state)
        self.btn_launch_all.configure(state=state)
        self.btn_hop.configure(state=state)
        self.btn_rejoin.configure(state=state)
        self.btn_join_saved.configure(state=state)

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
            self.job_ids.pop(a.id, None)
            self.place_ids.pop(a.id, None)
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

    # ---------- launching / server hop / rejoin ----------
    def _target_accounts(self) -> list[Account]:
        """Returns selected accounts, or running accounts if none selected, or all accounts."""
        sel = self._selected_accounts()
        if sel:
            return sel
        running = [a for a in self.storage.accounts if self.status.get(a.id) == RUNNING]
        return running if running else list(self.storage.accounts)

    def launch_selected(self):
        accs = self._selected_accounts()
        if not accs:
            messagebox.showinfo("Launch", "Select one or more accounts first.")
            return
        self._start_launch(accs, action="launch")

    def launch_all(self):
        if not self.storage.accounts:
            messagebox.showinfo("Launch", "Add some accounts first.")
            return
        self._start_launch(list(self.storage.accounts), action="launch")

    def hop_server(self):
        if not self.storage.accounts:
            messagebox.showinfo("Server Hop", "Add some accounts first.")
            return
        self._start_launch(self._target_accounts(), action="hop")

    def rejoin(self):
        if not self.storage.accounts:
            messagebox.showinfo("Rejoin", "Add some accounts first.")
            return
        self._start_launch(self._target_accounts(), action="rejoin")

    # ---------- saved servers ----------
    def _refresh_saved_servers(self, select_id: str | None = None):
        labels = [s.display_label() for s in self.storage.saved_servers]
        self.saved_srv_box.configure(values=labels)
        if not labels:
            self.saved_srv_var.set("(No saved servers)")
            return
        if select_id:
            for idx, s in enumerate(self.storage.saved_servers):
                if s.id == select_id:
                    self.saved_srv_box.current(idx)
                    return
        cur = self.saved_srv_var.get()
        if cur not in labels:
            self.saved_srv_box.current(0)

    def _selected_saved_server(self) -> SavedServer | None:
        idx = self.saved_srv_box.current()
        if 0 <= idx < len(self.storage.saved_servers):
            return self.storage.saved_servers[idx]
        return None

    def save_current_server(self):
        # Prefer selected running account with a known job_id, else any running account with a job_id.
        candidates = self._selected_accounts() or list(self.storage.accounts)
        acc_with_job = next((a for a in candidates if self.job_ids.get(a.id)), None)
        place_id = (
            self.place_ids.get(acc_with_job.id, "") if acc_with_job else ""
        ) or (launcher.parse_place_id(self.place_var.get()) or "")
        job_id = self.job_ids.get(acc_with_job.id, "") if acc_with_job else ""
        default_name = f"Server {job_id[:8]}" if job_id else ""

        dlg = SaveServerDialog(self.root, place_id=place_id, job_id=job_id, default_name=default_name)
        if not dlg.result:
            return
        name, pid_val, jid_val = dlg.result
        # Update existing entry if same place_id + job_id, otherwise add new.
        existing = next(
            (s for s in self.storage.saved_servers if s.place_id == pid_val and s.job_id == jid_val),
            None,
        )
        if existing:
            existing.name = name
            saved = existing
        else:
            saved = SavedServer(name=name, place_id=pid_val, job_id=jid_val)
            self.storage.saved_servers.insert(0, saved)
        self.storage.save()
        self._refresh_saved_servers(select_id=saved.id)
        self.log(f"Saved server '{saved.name}' (Place {saved.place_id}, {saved.job_id[:8]}…).")

    def remove_saved_server(self):
        saved = self._selected_saved_server()
        if not saved:
            return
        if not messagebox.askyesno("Remove Saved Server", f"Remove saved server '{saved.name}'?"):
            return
        self.storage.saved_servers.remove(saved)
        self.storage.save()
        self._refresh_saved_servers()
        self.log(f"Removed saved server '{saved.name}'.")

    def join_saved_server(self):
        if not self.storage.accounts:
            messagebox.showinfo("Join Saved", "Add some accounts first.")
            return
        saved = self._selected_saved_server()
        if not saved:
            messagebox.showinfo("Join Saved", "No saved server selected. Click '★ Save Server' first.")
            return
        self.place_var.set(saved.place_id)
        self._start_launch(self._target_accounts(), action="join_saved", saved_server=saved)

    def _start_launch(
        self, accs: list[Account], action: str = "launch", saved_server: SavedServer | None = None
    ):
        if self.busy:
            return
        place_id = saved_server.place_id if saved_server else launcher.parse_place_id(self.place_var.get())
        if not place_id:
            messagebox.showwarning("Place ID", "Enter a numeric Place ID or a valid roblox.com/games/<id> URL.")
            return
        if not launcher.is_roblox_installed():
            messagebox.showerror("Roblox not installed", str(launcher.RobloxNotInstalledError()))
            return
        self.place_var.set(place_id)
        self.storage.add_recent_place(place_id)
        self.storage.save()
        self.place_box.configure(values=self.storage.recent_places)
        mode = self.server_mode_var.get()
        self._set_busy(True)
        threading.Thread(
            target=self._launch_worker, args=(accs, place_id, mode, action, saved_server), daemon=True
        ).start()

    def _launch_worker(
        self, accs: list[Account], place_id: str, mode: str, action: str, saved_server: SavedServer | None = None
    ):
        effective_mode = mode
        if action == "hop" and mode == MODE_AUTO:
            effective_mode = MODE_RANDOM

        label_map = {
            "launch": f"Launching {len(accs)} account(s) into place {place_id} [{effective_mode}]...",
            "hop": f"Server hopping {len(accs)} account(s) in place {place_id} [{effective_mode}]...",
            "rejoin": f"Rejoining / resetting {len(accs)} account(s) in place {place_id}...",
            "join_saved": (
                f"Joining saved server '{saved_server.name}' "
                f"({saved_server.job_id[:8]}…) with {len(accs)} account(s)..."
                if saved_server else ""
            ),
        }
        self.log(label_map.get(action, label_map["launch"]))

        exclude_ids: set[str] = set(self.job_ids.values()) if action == "hop" else set()
        shared_job_id: str | None = None
        batch_servers: list[dict] | None = None

        try:
            if action == "join_saved" and saved_server:
                cookie = self._safe_cookie(accs[0])
                if not roblox_api.is_server_joinable(saved_server.place_id, saved_server.job_id, cookie):
                    self.log(
                        f"Saved server '{saved_server.name}' ({saved_server.job_id[:8]}…) "
                        "is closed or unreachable."
                    )
                    return
                shared_job_id = saved_server.job_id
            elif action != "rejoin" and effective_mode == MODE_SAME:
                cookie = self._safe_cookie(accs[0])
                srv = roblox_api.pick_server(
                    place_id, mode=MODE_RANDOM, exclude_ids=exclude_ids,
                    min_free_slots=len(accs), cookie=cookie,
                )
                if srv:
                    shared_job_id = srv["id"]
                    self.log(f"Picked shared server {shared_job_id[:8]}… "
                             f"({srv.get('playing', 0)}/{srv.get('maxPlayers', '?')} players).")
                else:
                    self.log("No public server found with enough free slots; falling back to default join.")
            elif action != "rejoin" and effective_mode in (MODE_RANDOM, MODE_LOWEST):
                sort_order = "Asc" if effective_mode == MODE_LOWEST else "Desc"
                batch_servers = roblox_api.get_public_servers(
                    place_id, sort_order=sort_order, cookie=self._safe_cookie(accs[0])
                )

            for i, acc in enumerate(accs):
                if i > 0:
                    self.log(f"Waiting {LAUNCH_DELAY}s before next account...")
                    time.sleep(LAUNCH_DELAY)

                target_job_id: str | None = None
                if action == "join_saved":
                    target_job_id = shared_job_id
                elif action == "rejoin":
                    prev_jid = self.job_ids.get(acc.id)
                    if prev_jid and roblox_api.is_server_joinable(place_id, prev_jid, self._safe_cookie(acc)):
                        target_job_id = prev_jid
                    elif prev_jid:
                        self.log(f"'{acc.label}': previous server {prev_jid[:8]}… is closed/unreachable; joining a new server.")
                elif effective_mode == MODE_SAME:
                    target_job_id = shared_job_id
                elif effective_mode in (MODE_RANDOM, MODE_LOWEST):
                    srv = roblox_api.pick_server(
                        place_id, mode=effective_mode, exclude_ids=exclude_ids,
                        min_free_slots=1, cookie=self._safe_cookie(acc), servers=batch_servers,
                    )
                    if srv:
                        target_job_id = srv["id"]
                        exclude_ids.add(target_job_id)
                        self.log(f"'{acc.label}': picked server {target_job_id[:8]}… "
                                 f"({srv.get('playing', 0)}/{srv.get('maxPlayers', '?')} players).")
                    else:
                        self.log(f"'{acc.label}': no matching server found, using default join.")

                self._launch_one(acc, place_id, job_id=target_job_id)
        except roblox_api.RobloxApiError as e:
            self.log(f"Server lookup error: {e}")
        except Exception as e:
            self.log(f"Unexpected error: {e.__class__.__name__}: {e}")
        finally:
            self.log("Queue finished.")
            self.post("done")

    @staticmethod
    def _safe_cookie(acc: Account) -> str | None:
        try:
            return acc.cookie
        except Exception:
            return None

    def _launch_one(self, acc: Account, place_id: str, job_id: str | None = None):
        self.post("status", acc.id, LAUNCHING)
        try:
            old_pid = self.pids.get(acc.id)
            self.log(f"'{acc.label}': requesting auth ticket...")
            ticket = roblox_api.get_auth_ticket(acc.cookie)

            if old_pid is not None:
                self.log(f"'{acc.label}': closing existing client (PID {old_pid})...")
                self.post("closing", acc.id)
                if launcher.close_client(old_pid):
                    time.sleep(0.5)
                else:
                    self.log(f"'{acc.label}': previous PID {old_pid} had already exited.")

            before = launcher.get_player_pids()
            launcher.launch(ticket, place_id, job_id=job_id)
            self.log(f"'{acc.label}': new client starting...")
            pid = launcher.wait_for_new_pid(before)
            if pid is None:
                self.post("status", acc.id, ERROR)
                self.log(f"'{acc.label}': no new Roblox client detected. "
                         "If only one client ever runs, the mutex trick may be broken (see README).")
                return
            self.post("started", acc.id, pid, job_id, place_id)
            srv_info = f", server {job_id[:8]}…" if job_id else ""
            self.log(f"'{acc.label}': running (PID {pid}{srv_info}).")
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
        self.post("cleared")
        self.log(f"Closed {n} Roblox client(s)." if n else "No Roblox clients were running.")

    # ---------- process monitoring ----------
    def _monitor_clients(self):
        while True:
            time.sleep(3)
            try:
                alive = launcher.get_player_pids()
                tracked = set(list(self.pids.values()))
                for pid in tracked - alive:
                    if launcher.is_pid_running(pid):
                        alive.add(pid)
                self.post("alive", alive)
            except Exception:
                pass

    def _update_alive(self, alive: set[int]):
        changed = False
        for acc_id, pid in list(self.pids.items()):
            if self.status.get(acc_id) == LAUNCHING:
                continue
            if pid not in alive:
                del self.pids[acc_id]
                self.job_ids.pop(acc_id, None)
                self.place_ids.pop(acc_id, None)
                if self.status.get(acc_id) == RUNNING:
                    self.status[acc_id] = IDLE
                    changed = True
                acc = self._find(acc_id)
                self._append_log(f"'{acc.label if acc else acc_id}': client exited.")
        if changed:
            self._refresh_tree()
