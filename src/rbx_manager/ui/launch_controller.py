"""LaunchController extracted from App shell."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import datetime
import math
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox
from typing import Any
import webbrowser

import customtkinter as ctk

from rbx_manager.app.version import APP_VERSION, RELEASES_PAGE_URL, get_runtime_version
from rbx_manager.farm.controller import FarmController
from rbx_manager.farm.respawn import RespawnService
from rbx_manager.platform.hotkey_registry import HOTKEY_ACTION_MAP, HOTKEY_ACTIONS, HotkeyConfig
from rbx_manager.platform.keybinds import (
    KeyConflict,
    MODIFIER_KEYS,
    display_binding,
    format_binding,
    normalize_binding,
    tk_event_modifiers,
    tk_keysym_to_name,
)
from rbx_manager.platform.window_manager import get_client_rect_screen, get_foreground_roblox_pid
from rbx_manager.roblox import api as roblox_api
from rbx_manager.roblox import launcher
from rbx_manager.storage.app_storage import Account, SavedGame, SavedServer, Storage
from rbx_manager.updater import updater as app_updater
from rbx_manager.ui.themes import base as theme
from .widgets import *


class LaunchController:
    def __init__(self, app: Any) -> None:
        self.app = app

    def _target_accounts(self) -> list[Account]:
        sel = self.app._selected_accounts()
        if sel:
            return sel
        running = [a for a in self.app.storage.accounts if self.app.status.get(a.id) == RUNNING]
        return running if running else list(self.app.storage.accounts)

    def launch_selected(self):
        accs = self.app._selected_accounts()
        if not accs:
            messagebox.showinfo("Launch", "Check one or more accounts first.", parent=self.app.root)
            return
        self._start_launch(accs, action="launch")

    def launch_all(self):
        if not self.app.storage.accounts:
            messagebox.showinfo("Launch", "Add some accounts first.", parent=self.app.root)
            return
        self._start_launch(list(self.app.storage.accounts), action="launch")

    def hop_server(self):
        if not self.app.storage.accounts:
            messagebox.showinfo("Server Hop", "Add some accounts first.", parent=self.app.root)
            return
        self._start_launch(self._target_accounts(), action="hop")

    def rejoin(self):
        if not self.app.storage.accounts:
            messagebox.showinfo("Rejoin", "Add some accounts first.", parent=self.app.root)
            return
        self._start_launch(self._target_accounts(), action="rejoin")

    def _on_server_mode_changed(self, _choice: str) -> None:
        """Warm standby server pool when the user switches Server Mode while clients are running."""
        theme.decorate(self.app, "server_seg_sync")
        running_id = next((a.id for a in self.app.storage.accounts if self.app.status.get(a.id) == RUNNING), None)
        place_id = launcher.parse_place_id(self.app.place_var.get())
        if running_id and place_id:
            self._schedule_hop_prefetch(place_id, running_id)

    def _schedule_hop_prefetch(self, place_id: str, acc_id: str | None = None) -> None:
        """Pre-warm TLS/CSRF and pre-verify 1 standby server in the background for instant hops."""
        if not place_id or self.app.busy:
            return
        acc = self.app._find(acc_id) if acc_id else None
        if acc is None:
            acc = next((a for a in self.app.storage.accounts if self.app.status.get(a.id) == RUNNING), None)
        if acc is None:
            return
        cookie = self._safe_cookie(acc)
        if not cookie:
            return
        mode = _SEG_TO_MODE.get(self.app.server_seg_var.get(), MODE_AUTO)
        eff_mode = MODE_RANDOM if mode == MODE_AUTO else mode
        hard_exclude = set(self.app.job_ids.values())

        def _bg_warm() -> None:
            try:
                roblox_api.warm_auth_session(cookie)
                if eff_mode in (MODE_RANDOM, MODE_LOWEST):
                    roblox_api.server_pool.prefetch_next_server(
                        place_id, eff_mode, cookie, hard_exclude=hard_exclude
                    )
            except Exception:
                pass

        threading.Thread(target=_bg_warm, name="HopPrefetch", daemon=True).start()

    def _start_launch(
        self,
        accs: list[Account],
        action: str = "launch",
        saved_server: SavedServer | None = None,
        friend: dict | None = None,
    ):
        if self.app.busy:
            return
        if action == "join_friend" and friend:
            place_id = str(friend.get("place_id") or "")
        else:
            place_id = saved_server.place_id if saved_server else launcher.parse_place_id(self.app.place_var.get())
            if not place_id:
                messagebox.showwarning(
                    "No game selected",
                    "Select a game using 'Change ▾' or add one in Settings first.",
                    parent=self.app.root,
                )
                return
        if not launcher.is_roblox_installed():
            messagebox.showerror("Roblox not installed", str(launcher.RobloxNotInstalledError()), parent=self.app.root)
            return
        if place_id:
            self.app.place_var.set(place_id)
            self.app.storage.add_recent_place(place_id)
        mode = _SEG_TO_MODE.get(self.app.server_seg_var.get(), MODE_AUTO)
        hard_exclude = set(self.app.job_ids.values()) if action == "hop" else set()
        if action == "hop" and place_id:
            for jid in hard_exclude:
                roblox_api.server_pool.mark_visited(place_id, jid)
        prev_job_ids = dict(self.app.job_ids)
        self.app._cancel.clear()
        self.app._set_busy(True)
        threading.Thread(
            target=self._launch_worker,
            args=(list(accs), place_id, mode, action, saved_server, hard_exclude, prev_job_ids, friend),
            daemon=True,
        ).start()

    def _launch_worker(
        self,
        accs: list[Account],
        place_id: str,
        mode: str,
        action: str,
        saved_server: SavedServer | None = None,
        hard_exclude: set[str] | None = None,
        prev_job_ids: dict[str, str] | None = None,
        friend: dict | None = None,
    ):
        try:
            effective_mode = mode
            if action == "hop" and mode == MODE_AUTO:
                effective_mode = MODE_RANDOM

            friend_name = (
                (friend.get("display_name") or friend.get("username") or str(friend.get("user_id", "")))
                if friend
                else ""
            )
            label_map = {
                "launch": f"Launching {len(accs)} account(s) into place {place_id} [{effective_mode}]...",
                "hop": f"Server hopping {len(accs)} account(s) in place {place_id} [{effective_mode}]...",
                "rejoin": f"Rejoining / resetting {len(accs)} account(s) in place {place_id}...",
                "join_saved": (
                    f"Joining saved server '{saved_server.name}' "
                    f"({saved_server.job_id[:8]}…) with {len(accs)} account(s)..."
                    if saved_server else ""
                ),
                "join_friend": (
                    f"Joining friend '{friend_name}' with {len(accs)} account(s)..."
                    if friend else ""
                ),
            }
            self.app.log(label_map.get(action, label_map["launch"]))

            hard_excl: set[str] = set(hard_exclude) if hard_exclude else set()
            soft_excl: set[str] = set()
            bad_ids: set[str] = set()
            prev_jobs: dict[str, str] = prev_job_ids or {}
            shared_job_id: str | None = None
            shared_follow_uid: int | None = None
            shared_srv_count: str | None = None
            prep_lock = threading.Lock()

            if action == "join_friend" and friend:
                f_pid = friend.get("place_id")
                f_gid = friend.get("game_id")
                if f_pid and f_gid:
                    cookie = self._safe_cookie(accs[0])
                    joinable = roblox_api.is_server_joinable(f_pid, f_gid, cookie)
                    if joinable is True:
                        shared_job_id = f_gid
                        self.app.log(
                            f"Friend '{friend_name}' is in public server {f_gid[:8]}… — joining directly."
                        )
                    else:
                        shared_follow_uid = int(friend["user_id"])
                        self.app.log(
                            f"Following friend '{friend_name}' via RequestFollowUser."
                        )
                else:
                    shared_follow_uid = int(friend["user_id"])
                    self.app.log(f"Following friend '{friend_name}' via RequestFollowUser.")
            elif action == "join_saved" and saved_server:
                cookie = self._safe_cookie(accs[0])
                joinable = roblox_api.is_server_joinable(saved_server.place_id, saved_server.job_id, cookie)
                if joinable is False:
                    self.app.log(
                        f"Saved server '{saved_server.name}' ({saved_server.job_id[:8]}…) "
                        "is closed or unreachable."
                    )
                    self.app.post("toast", f"Saved server '{saved_server.name}' is closed", "warn")
                    return
                if joinable is None:
                    self.app.log(
                        f"Warning: could not verify saved server '{saved_server.name}' "
                        "(network error); attempting to join anyway."
                    )
                shared_job_id = saved_server.job_id
            elif action != "rejoin" and effective_mode == MODE_SAME:
                cookie = self._safe_cookie(accs[0])
                srv = roblox_api.server_pool.pick_fast_server(
                    place_id,
                    mode=MODE_RANDOM,
                    cookie=cookie,
                    hard_exclude=hard_excl | bad_ids,
                    min_free_slots=len(accs),
                    use_standby=False,
                    bad_ids=bad_ids,
                )
                if srv:
                    shared_job_id = srv["id"]
                    shared_srv_count = f"{srv.get('playing', 0)} / {srv.get('maxPlayers', '?')}"
                    self.app.log(f"Picked shared server {shared_job_id[:8]}… ({shared_srv_count} players).")
                else:
                    self.app.log("No public server found with enough free slots; falling back to default join.")

            def _resolve_target(acc: Account) -> tuple[str | None, int | None, str | None]:
                if action == "join_friend":
                    return shared_job_id, shared_follow_uid, None
                if action == "join_saved":
                    return shared_job_id, None, None
                if action == "rejoin":
                    prev_jid = prev_jobs.get(acc.id)
                    if prev_jid:
                        joinable = roblox_api.is_server_joinable(place_id, prev_jid, self._safe_cookie(acc))
                        if joinable is False:
                            self.app.log(
                                f"'{acc.label}': previous server {prev_jid[:8]}… is closed/unreachable; joining a new server.",
                                acc_id=acc.id,
                            )
                        else:
                            return prev_jid, None, None
                    return None, None, None
                if effective_mode == MODE_SAME:
                    return shared_job_id, None, shared_srv_count
                if effective_mode in (MODE_RANDOM, MODE_LOWEST):
                    with prep_lock:
                        cur_soft = set(soft_excl)
                        cur_hard = hard_excl | bad_ids
                    srv = roblox_api.server_pool.pick_fast_server(
                        place_id,
                        mode=effective_mode,
                        cookie=self._safe_cookie(acc),
                        hard_exclude=cur_hard,
                        soft_exclude=cur_soft,
                        min_free_slots=1,
                        use_standby=True,
                        bad_ids=bad_ids,
                    )
                    if srv:
                        jid = srv["id"]
                        with prep_lock:
                            soft_excl.add(jid)
                        sc = f"{srv.get('playing', 0)} / {srv.get('maxPlayers', '?')}"
                        self.app.log(
                            f"'{acc.label}': picked server {jid[:8]}… ({sc} players).",
                            acc_id=acc.id,
                        )
                        return jid, None, sc
                    msg = (
                        f"'{acc.label}': no other server available, using default join."
                        if action == "hop"
                        else f"'{acc.label}': no matching server found, using default join."
                    )
                    self.app.log(msg, acc_id=acc.id)
                return None, None, None

            def _prepare_account(acc: Account) -> tuple[str | None, str | None, int | None, str | None, float, Exception | None]:
                """Fetch auth ticket and pick target server in parallel."""
                t0 = time.monotonic()
                ticket: str | None = None
                ticket_err: Exception | None = None
                target_job_id: str | None = None
                target_follow_uid: int | None = None
                srv_count: str | None = None
                needs_server_lookup = (
                    (action == "rejoin" and bool(prev_jobs.get(acc.id)))
                    or (action not in ("join_friend", "join_saved", "rejoin") and effective_mode in (MODE_RANDOM, MODE_LOWEST))
                )

                def _fetch_ticket() -> str:
                    return roblox_api.get_auth_ticket(acc.cookie)

                if needs_server_lookup:
                    with ThreadPoolExecutor(max_workers=2) as ex:
                        fut_ticket = ex.submit(_fetch_ticket)
                        fut_target = ex.submit(_resolve_target, acc)
                        try:
                            target_job_id, target_follow_uid, srv_count = fut_target.result()
                        except Exception as exc:
                            # Cancel ticket error handling so outer worker reports server lookup error
                            fut_ticket.cancel()
                            raise exc
                        try:
                            ticket = fut_ticket.result()
                        except Exception as exc:
                            ticket_err = exc
                else:
                    target_job_id, target_follow_uid, srv_count = _resolve_target(acc)
                    try:
                        ticket = _fetch_ticket()
                    except Exception as exc:
                        ticket_err = exc

                prep_ms = max(0.0, (time.monotonic() - t0) * 1000.0)
                return ticket, target_job_id, target_follow_uid, srv_count, prep_ms, ticket_err

            last_launch_started_at: float | None = None
            prefetch_exec = ThreadPoolExecutor(max_workers=1) if len(accs) > 1 else None
            next_prep_fut = None
            try:
                for i, acc in enumerate(accs):
                    if self.app._cancel.is_set():
                        self.app.log("Launch queue cancelled.")
                        break

                    if i > 0 and last_launch_started_at is not None:
                        elapsed = time.monotonic() - last_launch_started_at
                        remaining = max(1.5, LAUNCH_DELAY - elapsed)
                        # Prefetch account i's ticket & server concurrently during the spacing delay
                        if prefetch_exec is not None and next_prep_fut is None:
                            next_prep_fut = prefetch_exec.submit(_prepare_account, acc)
                        self.app.log(f"Waiting {remaining:.1f}s before next account...")
                        if self.app._cancel.wait(remaining):
                            self.app.log("Launch queue cancelled.")
                            break

                    if next_prep_fut is not None:
                        ticket, target_job_id, target_follow_uid, srv_count, prep_ms, ticket_err = next_prep_fut.result()
                        next_prep_fut = None
                    else:
                        ticket, target_job_id, target_follow_uid, srv_count, prep_ms, ticket_err = _prepare_account(acc)

                    if self.app._cancel.is_set():
                        self.app.log("Launch queue cancelled.")
                        break

                    last_launch_started_at = time.monotonic()
                    self._launch_one(
                        acc,
                        place_id,
                        job_id=target_job_id,
                        follow_user_id=target_follow_uid,
                        srv_count=srv_count,
                        friend_name=friend_name if action == "join_friend" else None,
                        pre_fetched_ticket=ticket,
                        ticket_error=ticket_err,
                        prep_ms=prep_ms,
                    )
            finally:
                if prefetch_exec is not None:
                    prefetch_exec.shutdown(wait=False, cancel_futures=True)
        except roblox_api.RobloxApiError as e:
            self.app.log(f"Server lookup error: {e}")
            self.app.post("toast", str(e), "err")
        except Exception as e:
            self.app.log(f"Unexpected error: {e.__class__.__name__}: {e}")
        finally:
            self.app.log("Queue finished.")
            self.app.post("done")

    @staticmethod
    def _safe_cookie(acc: Account) -> str | None:
        try:
            return acc.cookie
        except Exception:
            return None

    def _launch_one(
        self,
        acc: Account,
        place_id: str,
        job_id: str | None = None,
        follow_user_id: int | None = None,
        srv_count: str | None = None,
        friend_name: str | None = None,
        pre_fetched_ticket: str | None = None,
        ticket_error: Exception | None = None,
        prep_ms: float | None = None,
    ):
        if self.app._cancel.is_set():
            return
        self.app.post("status", acc.id, LAUNCHING)
        try:
            with self.app._pids_lock:
                old_pid = self.app.pids.get(acc.id)

            if ticket_error is not None:
                raise ticket_error
            if pre_fetched_ticket:
                ticket = pre_fetched_ticket
            else:
                self.app.log(f"'{acc.label}': requesting auth ticket...", acc_id=acc.id)
                ticket = roblox_api.get_auth_ticket(acc.cookie)

            if self.app._cancel.is_set():
                self.app.post("status", acc.id, IDLE)
                return

            if old_pid is not None:
                self.app.log(f"'{acc.label}': closing existing client (PID {old_pid})...", acc_id=acc.id)
                self.app.post("closing", acc.id)
                if not launcher.close_client(old_pid):
                    self.app.log(f"'{acc.label}': previous PID {old_pid} had already exited.", acc_id=acc.id)

            if self.app._cancel.is_set():
                self.app.post("status", acc.id, IDLE)
                return

            before = launcher.get_player_pids()
            hinted_pid = launcher.launch(ticket, place_id, job_id=job_id, follow_user_id=follow_user_id)
            self.app.log(f"'{acc.label}': new client starting...", acc_id=acc.id)
            pid = launcher.wait_for_new_pid(before, hinted_pid=hinted_pid)
            if self.app._cancel.is_set():
                self.app.post("status", acc.id, IDLE)
                return
            if pid is None:
                self.app.post("status", acc.id, ERROR)
                self.app.log(
                    f"'{acc.label}': no new Roblox client detected. "
                    "If only one client ever runs, the mutex trick may be broken (see README).",
                    acc_id=acc.id,
                )
                return
            self.app.post("started", acc.id, pid, job_id, place_id, srv_count)
            prep_tag = f", prep {prep_ms:.0f} ms" if prep_ms is not None else ""
            if friend_name:
                srv_info = f", joined {friend_name}"
                toast_msg = f"{acc.label} joined {friend_name}"
            elif job_id:
                srv_info = f", server {job_id[:8]}…"
                toast_msg = f"{acc.label} joined server {job_id[:8]}"
            else:
                srv_info = ""
                toast_msg = f"{acc.label} is running"
            self.app.log(f"'{acc.label}': running (PID {pid}{srv_info}{prep_tag}).", acc_id=acc.id)
            self.app.post("toast", toast_msg, "ok")
        except roblox_api.InvalidCookieError as e:
            self.app.post("status", acc.id, EXPIRED)
            self.app.log(f"'{acc.label}': {e}", acc_id=acc.id)
            self.app.post("toast", f"{acc.label}: cookie expired (401)", "err")
            self.app.post(
                "win_notify",
                "alerts_and_updates",
                "Cookie Expired",
                f"'{acc.label}': cookie expired (401).",
                "err",
            )
        except (roblox_api.RobloxApiError, launcher.RobloxNotInstalledError) as e:
            self.app.post("status", acc.id, ERROR)
            self.app.log(f"'{acc.label}': {e}", acc_id=acc.id)
            self.app.post("toast", f"{acc.label}: {e}", "err")
            self.app.post(
                "win_notify",
                "alerts_and_updates",
                "Launch Error",
                f"'{acc.label}': {e}",
                "err",
            )
        except Exception as e:
            self.app.post("status", acc.id, ERROR)
            self.app.log(f"'{acc.label}': unexpected error: {e.__class__.__name__}: {e}", acc_id=acc.id)

    def _close_single_account(self, acc: Account):
        with self.app._pids_lock:
            pid = self.app.pids.get(acc.id)
        if pid is None:
            return
        if not messagebox.askyesno("Close client", "Close client", parent=self.app.root):
            return
        with self.app._pids_lock:
            pid = self.app.pids.get(acc.id)
        if pid is None:
            return
        threading.Thread(target=self._close_single_worker, args=(acc, pid), daemon=True).start()

    def _close_single_worker(self, acc: Account, pid: int):
        self.app.post("closing", acc.id)
        closed = launcher.close_client(pid)
        self.app.post("status", acc.id, IDLE)
        if closed:
            self.app.log(f"'{acc.label}': closed client (PID {pid}).", acc_id=acc.id)
            self.app.post("toast", f"Closed {acc.label}", "info")
        else:
            self.app.log(f"'{acc.label}': client (PID {pid}) had already exited.", acc_id=acc.id)

    def close_all(self):
        if not messagebox.askyesno("Close all", "Force-close all running Roblox clients?", parent=self.app.root):
            return
        if self.app.farm.is_running() and hasattr(self.app, "set_farm_stop_reason"):
            self.app.set_farm_stop_reason("All Roblox clients were closed.", kind="warn")
        self.app.farm.stop()
        if self.app.farm.get_target_pid() is not None:
            self.app.farm.set_target_pid(None)
            if "farm" in self.app._views:
                self.app._views["farm"].refresh_targets()
        self.app._cancel.set()
        threading.Thread(target=self._close_worker, daemon=True).start()

    def _close_worker(self):
        n = launcher.close_all_clients()
        self.app.post("cleared")
        msg = f"Closed {n} Roblox client(s)." if n else "No Roblox clients were running."
        self.app.log(msg)
        self.app.post("toast", msg, "info")

    def _monitor_clients(self):
        while True:
            time.sleep(3)
            try:
                alive = launcher.get_player_pids()
                with self.app._pids_lock:
                    tracked = set(self.app.pids.values())
                for pid in tracked - alive:
                    if launcher.is_pid_running(pid):
                        alive.add(pid)
                self.app.post("alive", alive)
            except Exception:
                pass

    def _handle_client_closed(self, closed_pid: int | None) -> None:
        if closed_pid is not None and self.app.farm.get_target_pid() == closed_pid:
            if self.app.farm.is_running() and hasattr(self.app, "set_farm_stop_reason"):
                self.app.set_farm_stop_reason("Target Roblox client closed.", kind="warn")
            self.app.farm.stop()
            self.app.farm.set_target_pid(None)
            if "farm" in self.app._views:
                self.app._views["farm"].refresh_targets()
            self.app.show_toast("Target client closed. Farm stopped.", kind="warn")
        elif self.app._active_nav in ("farm", "settings") and "farm" in self.app._views:
            self.app._views["farm"].refresh_targets()

    def _update_alive(self, alive: set[int]):
        changed_ids: list[str] = []
        exited_pids: list[int] = []
        exited_entries: list[tuple[int, str]] = []
        with self.app._pids_lock:
            items = list(self.app.pids.items())
        for acc_id, pid in items:
            if self.app.status.get(acc_id) == LAUNCHING:
                continue
            if pid not in alive:
                with self.app._pids_lock:
                    removed_pid = self.app.pids.pop(acc_id, None)
                if removed_pid is not None:
                    exited_pids.append(removed_pid)
                self.app.job_ids.pop(acc_id, None)
                self.app.server_counts.pop(acc_id, None)
                self.app.place_ids.pop(acc_id, None)
                self.app.started_at.pop(acc_id, None)
                if self.app.status.get(acc_id) == RUNNING:
                    self.app.status[acc_id] = IDLE
                    changed_ids.append(acc_id)
                acc = self.app._find(acc_id)
                label = acc.label if acc else acc_id
                if removed_pid is not None:
                    exited_entries.append((removed_pid, label))
                self.app._append_log(f"'{label}': client exited.", acc_id=acc_id)
        if changed_ids:
            if self.app._in_drain:
                self.app._dirty_accounts.update(changed_ids)
                self.app._dirty_summary = True
            else:
                for aid in changed_ids:
                    self.app._update_account_row_by_id(aid, update_summary=False)
                self.app._update_summary()
        if exited_pids:
            target_closed = False
            target_pid = self.app.farm.get_target_pid()
            farm_was_running = self.app.farm.is_running()
            if target_pid is not None and target_pid in exited_pids:
                target_closed = True
                self._handle_client_closed(target_pid)
            if not target_closed and self.app._active_nav in ("farm", "settings") and "farm" in self.app._views:
                self.app._views["farm"].refresh_targets()
            if hasattr(self.app, "notify_windows") and exited_entries:
                # Avoid duplicate banner if farm_stopped already announces the same target client closing
                farm_notifies = (
                    target_closed
                    and farm_was_running
                    and self.app.storage.notifications.is_event_enabled("farm_stopped")
                )
                remaining_names = [
                    lbl for pid_val, lbl in exited_entries if not (farm_notifies and pid_val == target_pid)
                ]
                if len(remaining_names) == 1:
                    self.app.notify_windows(
                        "client_exited",
                        "Roblox Client Closed",
                        f"'{remaining_names[0]}' exited unexpectedly.",
                        kind="warn",
                    )
                elif len(remaining_names) > 1:
                    preview = ", ".join(remaining_names[:3])
                    extra = f" (+{len(remaining_names) - 3} more)" if len(remaining_names) > 3 else ""
                    self.app.notify_windows(
                        "client_exited",
                        "Roblox Clients Closed",
                        f"{len(remaining_names)} clients exited unexpectedly: {preview}{extra}.",
                        kind="warn",
                    )

    def show_ingame_hud(
        self,
        message: str,
        *,
        kind: str = "info",
        duration_ms: int = 2400,
    ) -> None:
        """Display a non-focus-stealing topmost HUD pill over the active Roblox window."""
        try:
            import ctypes

            u32 = ctypes.windll.user32
            fg_hwnd = int(u32.GetForegroundWindow() or 0)

            if self.app._hud_after_id is not None:
                try:
                    self.app.root.after_cancel(self.app._hud_after_id)
                except Exception:
                    pass
                self.app._hud_after_id = None
            if self.app._hud_win is not None:
                try:
                    self.app._hud_win.destroy()
                except Exception:
                    pass
                self.app._hud_win = None

            accent_map = {
                "ok": "#22C55E",
                "warn": "#F59E0B",
                "err": "#EF4444",
                "hop": "#8B5CF6",
                "info": "#3B82F6",
            }
            accent = accent_map.get(kind, "#3B82F6")

            hud = tk.Toplevel(self.app.root)
            hud.withdraw()
            hud.overrideredirect(True)
            border = tk.Frame(hud, bg=accent, padx=2, pady=2)
            border.pack(fill="both", expand=True)
            hud_bg = theme.resolve(theme.SIDE)
            hud_fg = theme.resolve(theme.TEXT)
            body = tk.Frame(border, bg=hud_bg, padx=14, pady=7)
            body.pack(fill="both", expand=True)
            tk.Label(
                body,
                text=message,
                bg=hud_bg,
                fg=hud_fg,
                font=(self.app.font, 11, "bold"),
            ).pack()

            hud.update_idletasks()
            w = max(180, hud.winfo_reqwidth())
            h = max(34, hud.winfo_reqheight())

            x = (self.app.root.winfo_screenwidth() - w) // 2
            y = 56
            if fg_hwnd:
                rect = get_client_rect_screen(fg_hwnd)
                if rect.is_valid():
                    x = rect.x + max(0, (rect.width - w) // 2)
                    y = rect.y + 48

            top_hwnd = int(u32.GetParent(hud.winfo_id()) or hud.winfo_id())
            GWL_EXSTYLE = -20
            WS_EX_TOPMOST = 0x00000008
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_TOOLWINDOW = 0x00000080
            WS_EX_NOACTIVATE = 0x08000000
            SW_SHOWNOACTIVATE = 4
            SWP_NOACTIVATE = 0x0010
            SWP_SHOWWINDOW = 0x0040

            get_long = getattr(u32, "GetWindowLongPtrW", u32.GetWindowLongW)
            set_long = getattr(u32, "SetWindowLongPtrW", u32.SetWindowLongW)
            cur_ex = int(get_long(top_hwnd, GWL_EXSTYLE))
            set_long(
                top_hwnd,
                GWL_EXSTYLE,
                cur_ex | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_TOPMOST,
            )
            hud.geometry(f"{w}x{h}+{max(8, x)}+{max(8, y)}")
            u32.ShowWindow(top_hwnd, SW_SHOWNOACTIVATE)
            u32.SetWindowPos(top_hwnd, -1, max(8, x), max(8, y), w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW)

            self.app._hud_win = hud
            self.app._hud_after_id = self.app.root.after(max(600, int(duration_ms)), self._hide_ingame_hud)
        except Exception:
            pass

    def _hide_ingame_hud(self) -> None:
        self.app._hud_after_id = None
        if self.app._hud_win is not None:
            try:
                self.app._hud_win.destroy()
            except Exception:
                pass
            self.app._hud_win = None

    def _account_for_pid(self, pid: int) -> Account | None:
        with self.app._pids_lock:
            acc_id = next((aid for aid, p in self.app.pids.items() if p == pid), None)
        return self.app._find(acc_id) if acc_id else None

    def _adopt_foreground_client(
        self,
        acc: Account,
        fg_pid: int,
        log_session: dict[str, object] | None,
    ) -> None:
        """Associate an untracked foreground Roblox PID and active server info with `acc`."""
        changed_ui = False
        with self.app._pids_lock:
            owned_by_other = any(p == fg_pid and aid != acc.id for aid, p in self.app.pids.items())
            cur_pid = self.app.pids.get(acc.id)
            if not owned_by_other and (cur_pid is None or not launcher.is_pid_running(cur_pid)):
                self.app.pids[acc.id] = fg_pid
                changed_ui = True
        if changed_ui and self.app.status.get(acc.id) != LAUNCHING:
            self.app.status[acc.id] = RUNNING
            self.app._dirty_accounts.add(acc.id)
            self.app._dirty_summary = True
        if log_session:
            jid = log_session.get("job_id")
            pid_val = log_session.get("place_id")
            if jid and not self.app.job_ids.get(acc.id):
                self.app.job_ids[acc.id] = str(jid)
            if pid_val and not self.app.place_ids.get(acc.id):
                self.app.place_ids[acc.id] = str(pid_val)

    def _resolve_focused_account(
        self,
        fg_pid: int,
        log_session: dict[str, object] | None,
    ) -> Account | None:
        """Resolve which Account owns `fg_pid`, self-healing PID tracking via Roblox logs or single-client fallback."""
        acc = self._account_for_pid(fg_pid)
        if acc is not None:
            self._adopt_foreground_client(acc, fg_pid, log_session)
            return acc

        with self.app._pids_lock:
            tracked_pids = dict(self.app.pids)

        # 1. Match active Roblox Player log userId against saved accounts
        if log_session and log_session.get("user_id"):
            log_uid = log_session["user_id"]
            matched = next((a for a in self.app.storage.accounts if a.user_id == log_uid), None)
            if matched is not None:
                self._adopt_foreground_client(matched, fg_pid, log_session)
                return matched

        # 2. Single running account when only 1 Roblox game process is alive
        running_accs = [a for a in self.app.storage.accounts if self.app.status.get(a.id) == RUNNING]
        if len(running_accs) == 1 and len(launcher.get_player_pids()) <= 1:
            self._adopt_foreground_client(running_accs[0], fg_pid, log_session)
            return running_accs[0]

        # 3. Single checked/selected account not currently tracked under another live PID
        selected = self.app._selected_accounts()
        if len(selected) == 1:
            sel_pid = tracked_pids.get(selected[0].id)
            if sel_pid is None or not launcher.is_pid_running(sel_pid):
                self._adopt_foreground_client(selected[0], fg_pid, log_session)
                return selected[0]

        # 4. Single configured account in total
        if len(self.app.storage.accounts) == 1:
            self._adopt_foreground_client(self.app.storage.accounts[0], fg_pid, log_session)
            return self.app.storage.accounts[0]

        return None

    def _hotkey_hop(self, action_id: str, phase: str) -> None:
        b = self.app.storage.hotkeys.get(action_id)
        if not b.enabled or not b.key or action_id in self.app._hotkey_conflicts:
            return

        fg_pid = get_foreground_roblox_pid()
        if fg_pid is None:
            return

        verb = "hop" if action_id == "hop_server" else "rejoin"
        adef = HOTKEY_ACTION_MAP[action_id]
        key_lbl = display_binding(b.key)

        if phase == "armed":
            msg = f"⇄ Press {key_lbl} again to {verb}"
            self.app.show_toast(msg, kind="info", duration_ms=1500)
            self.show_ingame_hud(msg, kind="hop", duration_ms=1400)
            return

        cooldown = float(b.options.get("cooldown_sec", 4.0))
        now = time.monotonic()
        last_at = self.app._last_hop_hotkey_at.get(action_id)
        if last_at is not None and (now - last_at) < cooldown:
            rem = int(math.ceil(cooldown - (now - last_at)))
            msg = f"{adef.label} cooldown ({rem}s remaining)"
            self.app.show_toast(msg, kind="warn")
            self.show_ingame_hud(f"⏳ {msg}", kind="warn", duration_ms=1800)
            return

        if self.app.busy:
            msg = "Busy — launch or hop already in progress."
            self.app.show_toast(msg, kind="warn")
            self.show_ingame_hud(f"⏳ {msg}", kind="warn", duration_ms=2000)
            return

        if not self.app.storage.accounts:
            msg = "Add an account in Manager first."
            self.app.show_toast(msg, kind="warn")
            self.show_ingame_hud(f"⚠ {msg}", kind="warn", duration_ms=2400)
            return

        log_session = launcher.detect_latest_roblox_session()
        target_mode = str(b.options.get("target", "focused"))

        if target_mode == "focused":
            acc = self._resolve_focused_account(fg_pid, log_session)
            if acc is None:
                msg = "Could not match this Roblox window to an account. Select an account first."
                self.app.show_toast(msg, kind="warn")
                self.show_ingame_hud(f"⚠ {msg}", kind="warn", duration_ms=2800)
                self.app._append_log(
                    f"[Hotkey] {adef.label} ignored: foreground Roblox PID {fg_pid} could not be matched to an account."
                )
                return
            accs = [acc]
        else:
            accs = self._target_accounts()
            if not accs:
                msg = "Add an account first."
                self.app.show_toast(msg, kind="warn")
                self.show_ingame_hud(f"⚠ {msg}", kind="warn", duration_ms=2200)
                return
            if len(accs) == 1:
                self._adopt_foreground_client(accs[0], fg_pid, log_session)

        # Ensure a valid Place ID is set without popping a modal messagebox behind Roblox
        place_id = launcher.parse_place_id(self.app.place_var.get())
        if not place_id:
            place_id = (
                self.app.place_ids.get(accs[0].id)
                or (str(log_session["place_id"]) if log_session and log_session.get("place_id") else "")
                or launcher.parse_place_id(self.app.storage.active_place_id or "")
                or (self.app.storage.saved_games[0].place_id if self.app.storage.saved_games else "")
                or (self.app.storage.recent_places[0] if self.app.storage.recent_places else "")
            )
            if place_id:
                self.app.place_var.set(place_id)
        if not place_id:
            msg = "No game selected — select a game in Manager first."
            self.app.show_toast(msg, kind="warn")
            self.show_ingame_hud(f"⚠ {msg}", kind="warn", duration_ms=2600)
            return

        with self.app._pids_lock:
            running_count = len(self.app.pids)
        if self.app.farm.is_running():
            farm_pid = self.app.farm.get_target_pid()
            if target_mode != "focused" or farm_pid is None or farm_pid == fg_pid or running_count <= 1:
                self.app.farm.stop()
                self.app._append_log(f"[Hotkey] Stopped farm before {verb}.")

        self.app._last_hop_hotkey_at[action_id] = now
        self._start_launch(accs, action=verb)

        if len(accs) == 1:
            acc_name = accs[0].label or accs[0].username or accs[0].id
            msg = (
                f"Hopping {acc_name} to a new server…"
                if verb == "hop"
                else f"Rejoining {acc_name}…"
            )
        else:
            msg = (
                f"Hopping {len(accs)} account(s) to a new server…"
                if verb == "hop"
                else f"Rejoining {len(accs)} account(s)…"
            )
        self.app.show_toast(msg, kind="info")
        self.show_ingame_hud(f"⇄ {msg}", kind="hop", duration_ms=3200)
