"""Farm Live Status & Stats sidebar card."""

from __future__ import annotations

import time
import tkinter as tk
from typing import Any

import customtkinter as ctk

from rbx_manager.ui.themes import base as theme
from rbx_manager.features import registry as feature_registry


class FarmStatusPanel:
    """Builds and updates the Live Status panel for registered farm features."""

    def __init__(self, view: Any) -> None:
        self.view = view

    def _build_status_panel(self) -> None:
        """Build Live Status & Stats inside `self.status_panel` (T7)."""
        self.view._st_built = True
        self.view._st_shown_group: str | None = None
        self.view._runtime_after_id: str | None = None
        self.view._runtime_fallback_start: float | None = None

        # Cancel any active runtime timer cleanly when widget is destroyed
        def _on_status_destroy(event: Any) -> None:
            if event.widget in (self.view, self.view.status_panel):
                self._stop_runtime_timer()

        tk.Frame.bind(self.view.status_panel, "<Destroy>", _on_status_destroy, add="+")
        tk.Frame.bind(self.view, "<Destroy>", _on_status_destroy, add="+")

        self.view.status_panel.grid_columnconfigure(0, weight=1)

        # Row 0: Header / State + Runtime
        hdr = ctk.CTkFrame(self.view.status_panel, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 0))

        hdr_top = ctk.CTkFrame(hdr, fg_color="transparent")
        hdr_top.pack(fill="x")
        ctk.CTkLabel(
            hdr_top,
            text="LIVE STATUS",
            height=14,
            font=(self.view.font, 11, "bold"),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(side="left")
        self.view._st_sync_badge_lbl = ctk.CTkLabel(
            hdr_top,
            text="● Saved",
            height=14,
            font=(self.view.font, 10, "bold"),
            text_color=theme.TEXT_DIM,
            anchor="e",
        )
        self.view._st_sync_badge_lbl.pack(side="right")

        self.view._st_state_lbl = ctk.CTkLabel(
            hdr,
            text="Idle",
            height=18,
            font=(self.view.font, 13, "bold"),
            text_color=theme.TEXT,
            wraplength=248,
            justify="left",
            anchor="w",
        )
        self.view._st_state_lbl.pack(fill="x", anchor="w", pady=(1, 0))

        rt_row = ctk.CTkFrame(hdr, fg_color="transparent")
        rt_row.pack(fill="x", pady=(3, 0))
        ctk.CTkLabel(
            rt_row,
            text="Total runtime",
            height=17,
            font=(self.view.font, 12),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(side="left")
        self.view._st_runtime_lbl = ctk.CTkLabel(
            rt_row,
            text="00:00:00",
            height=17,
            font=("Consolas", 12, "bold"),
            text_color=theme.TEXT,
            anchor="e",
        )
        self.view._st_runtime_lbl.pack(side="right")

        # Shown while running right beneath Total runtime
        self.view._st_session_row = ctk.CTkFrame(hdr, fg_color="transparent")
        ctk.CTkLabel(
            self.view._st_session_row,
            text="Session",
            height=16,
            font=(self.view.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(side="left")
        self.view._st_session_lbl = ctk.CTkLabel(
            self.view._st_session_row,
            text="00:00:00",
            height=16,
            font=("Consolas", 11, "bold"),
            text_color=theme.CHIP_RUN_FG,
            anchor="e",
        )
        self.view._st_session_lbl.pack(side="right")

        # Row 1: Divider
        ctk.CTkFrame(
            self.view.status_panel,
            height=1,
            fg_color=theme.BORDER,
            corner_radius=0,
        ).grid(row=1, column=0, sticky="ew", padx=14, pady=(8, 8))

        # Row 2: Task-specific stat groups container
        self.view._st_stats_container = ctk.CTkFrame(
            self.view.status_panel, fg_color="transparent"
        )
        self.view._st_stats_container.grid(row=2, column=0, sticky="ew", padx=14)
        self.view._st_stats_container.grid_columnconfigure(0, weight=1)

        # -- Registered feature status groups --
        for feat in feature_registry.get_features():
            builder = getattr(feat, "build_status_group", None)
            if callable(builder):
                self.view._feature_status_groups[feat.id] = builder(
                    self.view._st_stats_container, self.view._make_panel_context(feat.id)
                )

        # Row 3: Divider
        ctk.CTkFrame(
            self.view.status_panel,
            height=1,
            fg_color=theme.BORDER,
            corner_radius=0,
        ).grid(row=3, column=0, sticky="ew", padx=14, pady=(8, 8))

        # Row 4: Scoped Reset stats buttons (active task + reset all)
        reset_row = ctk.CTkFrame(self.view.status_panel, fg_color="transparent")
        reset_row.grid(row=4, column=0, sticky="ew", padx=14, pady=(0, 14))
        reset_row.grid_columnconfigure(0, weight=1)
        reset_row.grid_columnconfigure(1, weight=0)

        self.view._st_reset_btn = ctk.CTkButton(
            reset_row,
            text=f"Reset {self.view._task_label()}",
            height=30,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.view.font, 12, "bold"),
            command=self._on_reset_stats,
        )
        self.view._st_reset_btn.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        self.view._st_reset_all_btn = ctk.CTkButton(
            reset_row,
            text="All",
            width=54,
            height=30,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT_DIM,
            font=(self.view.font, 11, "bold"),
            command=self._on_reset_all_stats,
        )
        self.view._st_reset_all_btn.grid(row=0, column=1, sticky="e")

    def _st_make_stat_row(
        self,
        parent: tk.Misc,
        label: str,
        initial_value: str,
        pady: tuple[int, int] = (1, 0),
    ) -> ctk.CTkLabel:
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", pady=pady)
        ctk.CTkLabel(
            row,
            text=label,
            height=17,
            font=(self.view.font, 12),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(side="left")
        val_lbl = ctk.CTkLabel(
            row,
            text=initial_value,
            height=17,
            font=(self.view.font, 12, "bold"),
            text_color=theme.TEXT,
            anchor="e",
        )
        val_lbl.pack(side="right")
        return val_lbl

    @staticmethod
    def _st_format_duration(seconds: float) -> str:
        total = max(0, int(seconds))
        hrs, rem = divmod(total, 3600)
        mins, secs = divmod(rem, 60)
        return f"{hrs:02d}:{mins:02d}:{secs:02d}"

    def _st_update_runtime_labels(self) -> None:
        if not getattr(self.view, "_st_built", False):
            return
        task_val = self.view._active_task_value()
        total_sec = self.view.controller.get_total_runtime_sec(task_val)
        theme.set_cfg(
            self.view._st_runtime_lbl,
            text=self._st_format_duration(total_sec),
        )
        if self.view._running:
            sess_sec = self.view.controller.get_session_elapsed()
            if sess_sec <= 0.0 and self.view._runtime_fallback_start is not None:
                sess_sec = max(0.0, time.monotonic() - self.view._runtime_fallback_start)
            theme.set_cfg(
                self.view._st_session_lbl,
                text=self._st_format_duration(sess_sec),
            )
            if not self.view._st_session_row.winfo_manager():
                self.view._st_session_row.pack(fill="x", pady=(1, 0))
        else:
            if self.view._st_session_row.winfo_manager():
                self.view._st_session_row.pack_forget()

    def _start_runtime_timer(self) -> None:
        if not getattr(self.view, "_st_built", False):
            return
        self._stop_runtime_timer()
        self.view._runtime_fallback_start = time.monotonic()
        self._st_update_runtime_labels()
        try:
            self.view._runtime_after_id = self.view.after(1000, self._tick_runtime)
        except Exception:
            self.view._runtime_after_id = None

    def _stop_runtime_timer(self) -> None:
        after_id = getattr(self.view, "_runtime_after_id", None)
        if after_id is not None:
            try:
                self.view.after_cancel(after_id)
            except Exception:
                pass
            self.view._runtime_after_id = None
        self.view._runtime_fallback_start = None
        if getattr(self.view, "_st_built", False) and hasattr(self.view, "_st_session_row"):
            try:
                if self.view._st_session_row.winfo_exists() and self.view._st_session_row.winfo_manager():
                    self.view._st_session_row.pack_forget()
            except Exception:
                pass

    def _tick_runtime(self) -> None:
        prev_id = getattr(self.view, "_runtime_after_id", None)
        self.view._runtime_after_id = None
        if prev_id is not None:
            try:
                self.view.after_cancel(prev_id)
            except Exception:
                pass
        if not self.view._running or not getattr(self.view, "_st_built", False):
            return
        try:
            if not self.view.winfo_exists() or not self.view._st_runtime_lbl.winfo_exists():
                return
        except Exception:
            return

        self._st_update_runtime_labels()

        try:
            self.view._runtime_after_id = self.view.after(1000, self._tick_runtime)
        except Exception:
            self.view._runtime_after_id = None

    def refresh_live_status_from_json(self, *, reload_from_disk: bool = True) -> None:
        """Read saved stats from `data/farm_stats.json` and render them in Live Status."""
        if not self.view.controller.available or not getattr(self.view, "_st_built", False):
            return
        stats = self.view.controller.get_saved_stats(reload_from_disk=reload_from_disk)
        if stats is None:
            return

        # Generic feature saved stats
        for fid, grp in self.view._feature_status_groups.items():
            grp.update_from_saved(stats.feature_section(fid))
        if not self.view._running:
            for grp in self.view._feature_status_groups.values():
                if hasattr(grp, "set_active_slot"):
                    grp.set_active_slot("")
                grp.set_move_status("")
            saved_state = stats.last_state_for(self.view._active_task_value())
            theme.set_cfg(
                self.view._st_state_lbl,
                text=saved_state if saved_state and saved_state != "Stopped" else "Idle",
            )
            theme.set_cfg(
                self.view._st_sync_badge_lbl,
                text="● Saved",
                text_color=theme.TEXT_DIM,
            )

        self._st_update_runtime_labels()

    def _on_reset_stats(self) -> None:
        """Reset only the currently active Farm task in Engine + JSON."""
        if not self.view.controller.available:
            return
        task_val = self.view._active_task_value()
        task_name = self.view._task_label()
        self.view.controller.reset_stats(task_val)
        if not getattr(self.view, "_st_built", False):
            return
        for grp in self.view._feature_status_groups.values():
            if hasattr(grp, "reset_view_cache"):
                grp.reset_view_cache()
        if self.view._running:
            self.view._runtime_fallback_start = time.monotonic()
        self.refresh_live_status_from_json(reload_from_disk=False)
        if hasattr(self.view.app, "show_toast"):
            self.view.app.show_toast(f"Reset {task_name} stats.", kind="ok")

    def _on_reset_all_stats(self) -> None:
        """Reset all Farm tasks in Engine + JSON."""
        if not self.view.controller.available:
            return
        self.view.controller.reset_stats(None)
        if not getattr(self.view, "_st_built", False):
            return
        for grp in self.view._feature_status_groups.values():
            if hasattr(grp, "reset_view_cache"):
                grp.reset_view_cache()
        if self.view._running:
            self.view._runtime_fallback_start = time.monotonic()
        self.refresh_live_status_from_json(reload_from_disk=False)
        if hasattr(self.view.app, "show_toast"):
            self.view.app.show_toast("Reset all Farm stats.", kind="ok")

    def _sync_status_group(self) -> None:
        """Toggle active feature stats group in `self.status_panel`."""
        if not getattr(self.view, "_st_built", False):
            return
        target_group = self.view._active_task_value()
        if target_group not in self.view._feature_status_groups and self.view._feature_status_groups:
            target_group = next(iter(self.view._feature_status_groups))
        if hasattr(self.view, "_st_reset_btn"):
            theme.set_cfg(self.view._st_reset_btn, text=f"Reset {self.view._task_label()}")
        if self.view._st_shown_group != target_group:
            self.view._st_shown_group = target_group
            for grp in self.view._feature_status_groups.values():
                grp.frame.grid_forget()
            if target_group in self.view._feature_status_groups:
                self.view._feature_status_groups[target_group].frame.grid(row=0, column=0, sticky="ew")
        self._st_update_runtime_labels()
        if not self.view._running:
            self.refresh_live_status_from_json(reload_from_disk=True)
