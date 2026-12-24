"""Farm sidebar view powered by `FarmController` and the feature registry.

Provides the page shell, header, task tabs, target-client selector, and layout
containers for registered farm features and Live Status.
"""

from __future__ import annotations

import time
import tkinter as tk
from typing import TYPE_CHECKING, Any

import customtkinter as ctk

import theme
from rbx_manager.features import registry as feature_registry

if TYPE_CHECKING:
    from rbx_manager.farm.controller import FarmController


_FOCUSED_TARGET_LABEL = "Focused Roblox window"
_MINI_LOG_MAX_LINES = 60
_SAVE_DEBOUNCE_MS = 600


class FarmView(ctk.CTkFrame):
    """Main Farm page hosted inside `App.views_container`."""

    def __init__(self, parent: tk.Misc, app: Any, controller: FarmController) -> None:
        super().__init__(parent, fg_color="transparent")
        self.app = app
        self.controller = controller
        self.font: str = app.font

        # Shared UI state across T4-T8
        self._running: bool = False
        self._target_pid_map: dict[str, int | None] = {_FOCUSED_TARGET_LABEL: None}
        self._save_after_id: str | None = None
        self._populating: bool = False
        self._start_blocked_reasons: dict[str, str | None] = {}
        self.target_var: tk.StringVar | None = None
        self.target_menu: ctk.CTkOptionMenu | None = None
        self.win_info_lbl: ctk.CTkLabel | None = None
        self.only_focused_var: tk.BooleanVar | None = None
        self.only_focused_cb: ctk.CTkCheckBox | None = None

        if not self.controller.available:
            self._build_unavailable_view()
            return

        self._feature_panels: dict[str, Any] = {}
        self._feature_status_groups: dict[str, Any] = {}
        self._build_shell()
        self._build_registered_feature_panels()
        self._build_status_panel()
        self.populate_from_config()
        self.refresh_targets()
        tk.Frame.bind(self, "<Destroy>", self._on_view_destroy, add="+")

    # ------------------------------------------------------------------
    # Helpers for task mode labels (avoids top-level core.* imports)
    # ------------------------------------------------------------------

    def _active_task_value(self) -> str:
        mode = self.controller.active_task
        feat, _fell_back = feature_registry.resolve_feature(mode)
        return feat.id

    def _task_label(self) -> str:
        feat, _fell_back = feature_registry.resolve_feature(self.controller.active_task)
        return feat.label

    def _subtitle_text(self) -> str:
        labels = [f.label for f in feature_registry.get_features()]
        if not labels:
            return "Automation for the focused Roblox client"
        if len(labels) == 1:
            return f"Auto {labels[0]} for the focused Roblox client"
        joined = ", ".join(labels[:-1]) + f" & {labels[-1]}"
        return f"Auto {joined} for the focused Roblox client"

    def _task_mode_from_label(self, label: str) -> Any:
        task_enum = getattr(self.controller, "_TaskMode", None)
        feat = feature_registry.get_feature_by_label(label) or feature_registry.get_default_feature()
        if task_enum is None:
            return feat.id
        try:
            return task_enum(feat.id)
        except ValueError:
            return feat.id

    # ------------------------------------------------------------------
    # Unavailable / missing-dependencies view (Section 2.5)
    # ------------------------------------------------------------------

    def _build_unavailable_view(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Header row (Start disabled + Idle pill)
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=20, pady=(0, 12))

        left = ctk.CTkFrame(hdr, fg_color="transparent")
        left.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            left,
            text="Farm",
            font=(self.font, 16, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        ).pack(anchor="w")
        ctk.CTkLabel(
            left,
            text=self._subtitle_text(),
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(anchor="w")

        right = ctk.CTkFrame(hdr, fg_color="transparent")
        right.pack(side="right", anchor="center")

        self.start_btn = ctk.CTkButton(
            right,
            text=self._format_start_label(),
            width=124,
            height=34,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.CARD_2,
            text_color=theme.TEXT_DIM,
            font=(self.font, 13, "bold"),
            state="disabled",
        )
        self.start_btn.pack(side="right")

        self._status_pill_frame = ctk.CTkFrame(
            right, fg_color=theme.CHIP_IDL_BG, corner_radius=999
        )
        self._status_pill_frame.pack(side="right", padx=(0, 10))
        self._status_pill_lbl = ctk.CTkLabel(
            self._status_pill_frame,
            text="● Idle",
            font=(self.font, 12, "bold"),
            text_color=theme.CHIP_IDL_FG,
        )
        self._status_pill_lbl.pack(padx=10, pady=3)

        # Single clean error card
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", padx=20, pady=(0, 16))
        body.grid_columnconfigure(0, weight=1)

        card = ctk.CTkFrame(
            body,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        card.grid(row=0, column=0, sticky="ew")

        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=18, pady=16)

        ctk.CTkLabel(
            inner,
            text=(
                "Farm needs extra packages: mss, numpy, opencv-python, pynput.\n"
                "Run `pip install -r requirements.txt`."
            ),
            font=(self.font, 13),
            text_color=theme.TEXT,
            justify="left",
            anchor="w",
        ).pack(anchor="w", fill="x")

        if self.controller.import_error:
            ctk.CTkLabel(
                inner,
                text=str(self.controller.import_error),
                font=("Consolas", 11),
                text_color=theme.TEXT_DIM,
                justify="left",
                anchor="w",
                wraplength=640,
            ).pack(anchor="w", fill="x", pady=(8, 0))

    # ------------------------------------------------------------------
    # Main Farm layout shell (Section 2.2)
    # ------------------------------------------------------------------

    def _build_shell(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        # Row 0 — Header row
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=20, pady=(0, 6))

        hdr_left = ctk.CTkFrame(hdr, fg_color="transparent")
        hdr_left.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            hdr_left,
            text="Farm",
            height=22,
            font=(self.font, 16, "bold"),
            text_color=theme.TEXT,
            anchor="w",
        ).pack(anchor="w")
        ctk.CTkLabel(
            hdr_left,
            text=self._subtitle_text(),
            height=16,
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(anchor="w")

        hdr_right = ctk.CTkFrame(hdr, fg_color="transparent")
        hdr_right.pack(side="right", anchor="center")

        self.start_btn = ctk.CTkButton(
            hdr_right,
            text=self._format_start_label(),
            width=124,
            height=34,
            corner_radius=8,
            fg_color=theme.accent("primary"),
            hover_color=theme.accent_hover("primary"),
            text_color="#FFFFFF",
            font=(self.font, 13, "bold"),
            command=self._on_toggle_start,
        )
        self.start_btn.pack(side="right")

        self._status_pill_frame = ctk.CTkFrame(
            hdr_right, fg_color=theme.CHIP_IDL_BG, corner_radius=999
        )
        self._status_pill_frame.pack(side="right", padx=(0, 10))
        self._status_pill_lbl = ctk.CTkLabel(
            self._status_pill_frame,
            text="● Idle",
            font=(self.font, 12, "bold"),
            text_color=theme.CHIP_IDL_FG,
        )
        self._status_pill_lbl.pack(padx=10, pady=3)

        # Hidden until T5 blocks Start (e.g. no hotbar slots selected)
        self._start_hint_lbl = ctk.CTkLabel(
            hdr_right,
            text="",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        )

        # Row 1 — Task segmented bar
        task_row = ctk.CTkFrame(self, fg_color="transparent")
        task_row.grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 6))

        self.task_seg_var = tk.StringVar(value=self._task_label())
        self.task_seg = ctk.CTkSegmentedButton(
            task_row,
            values=[f.label for f in feature_registry.get_features()],
            variable=self.task_seg_var,
            command=self._on_task_changed,
            height=30,
            corner_radius=8,
            fg_color=theme.CARD_2,
            selected_color=theme.accent("primary"),
            selected_hover_color=theme.accent_hover("primary"),
            unselected_color=theme.CARD_2,
            unselected_hover_color=theme.HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12, "bold"),
        )
        self.task_seg.pack(side="left")

        # Row 2 — 2-column body
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=2, column=0, sticky="nsew", padx=20, pady=(0, 12))
        body.grid_columnconfigure(0, weight=3)
        body.grid_columnconfigure(1, weight=0, minsize=280)
        body.grid_rowconfigure(0, weight=1)

        # Left column: scrollable config area
        self.config_area = ctk.CTkScrollableFrame(
            body, fg_color="transparent", corner_radius=0
        )
        self.config_area.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self.config_area.grid_columnconfigure(0, weight=1)
        theme.enable_smooth_scroll(self.config_area)

        # Right column: fixed-width live status card (sized to content)
        self.status_panel = ctk.CTkFrame(
            body,
            width=280,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        self.status_panel.grid(row=0, column=1, sticky="new")
        if hasattr(self.app, "_add_frost_corners"):
            self.app._add_frost_corners(self.status_panel, size=20)

    # ------------------------------------------------------------------
    # Shared card / entry widget helpers (passed to features via PanelContext)
    # ------------------------------------------------------------------

    def _make_card(self, parent: tk.Misc) -> tuple[ctk.CTkFrame, ctk.CTkFrame]:
        card = ctk.CTkFrame(
            parent,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        card.pack(fill="x", pady=(0, 10))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=14, pady=12)
        return card, inner

    def _make_entry(
        self,
        parent: tk.Misc,
        textvariable: tk.StringVar,
        *,
        width: int = 76,
        justify: str = "left",
    ) -> ctk.CTkEntry:
        return ctk.CTkEntry(
            parent,
            textvariable=textvariable,
            width=width,
            height=28,
            corner_radius=8,
            fg_color=theme.CARD_2,
            border_color=theme.BORDER,
            border_width=1,
            text_color=theme.TEXT,
            font=(self.font, 12),
            justify=justify,
        )

    # ------------------------------------------------------------------
    # Shared collapsible Safety & Anti-AFK card
    # ------------------------------------------------------------------

    def _ensure_safety_vars(self) -> None:
        if hasattr(self, "_safety_anti_afk_var"):
            return
        s = self.controller.settings
        self._safety_syncing = False
        self._safety_anti_afk_var = tk.BooleanVar(value=bool(s.anti_afk_enabled))
        self._safety_afk_interval_var = tk.StringVar(
            value=str(max(30, int(s.anti_afk_interval_sec)))
        )
        self._safety_afk_key_var = tk.StringVar(
            value=str(s.anti_afk_key or "space")
        )
        self._safety_auto_focus_var = tk.BooleanVar(
            value=bool(s.auto_focus_roblox_on_start)
        )

    def _safety_notify_change(self) -> None:
        if getattr(self, "_safety_syncing", False):
            return
        self._on_config_changed()

    def _safety_on_anti_afk_changed(self) -> None:
        if getattr(self, "_safety_syncing", False) or not self.controller.available:
            return
        self.controller.settings.anti_afk_enabled = bool(
            self._safety_anti_afk_var.get()
        )
        self._safety_notify_change()

    def _safety_on_auto_focus_changed(self) -> None:
        if getattr(self, "_safety_syncing", False) or not self.controller.available:
            return
        self.controller.settings.auto_focus_roblox_on_start = bool(
            self._safety_auto_focus_var.get()
        )
        self._safety_notify_change()

    def _safety_commit_interval(self, _event: Any = None) -> None:
        if getattr(self, "_safety_syncing", False) or not self.controller.available:
            return
        s = self.controller.settings
        prev = max(30, int(s.anti_afk_interval_sec))
        raw = self._safety_afk_interval_var.get().strip()
        try:
            val = max(30, int(raw))
        except ValueError:
            self._safety_afk_interval_var.set(str(prev))
            return
        self._safety_afk_interval_var.set(str(val))
        if val != prev:
            s.anti_afk_interval_sec = val
            self._safety_notify_change()

    def _safety_commit_key(self, _event: Any = None) -> None:
        if getattr(self, "_safety_syncing", False) or not self.controller.available:
            return
        s = self.controller.settings
        prev = str(s.anti_afk_key or "space").strip() or "space"
        val = self._safety_afk_key_var.get().strip()
        if not val:
            self._safety_afk_key_var.set(prev)
            return
        self._safety_afk_key_var.set(val)
        if val != prev:
            s.anti_afk_key = val
            self._safety_notify_change()

    def _safety_populate(self) -> None:
        """Sync shared Safety & Anti-AFK vars from `self.controller.settings`."""
        if not self.controller.available or not hasattr(self, "_safety_anti_afk_var"):
            return
        s = self.controller.settings
        self._safety_syncing = True
        try:
            self._safety_anti_afk_var.set(bool(s.anti_afk_enabled))
            self._safety_afk_interval_var.set(
                str(max(30, int(s.anti_afk_interval_sec)))
            )
            self._safety_afk_key_var.set(str(s.anti_afk_key or "space"))
            self._safety_auto_focus_var.set(bool(s.auto_focus_roblox_on_start))
        finally:
            self._safety_syncing = False

    def _build_safety_card(self, parent: tk.Misc) -> ctk.CTkFrame:
        """Build a collapsible Safety & Anti-AFK card sharing state across tabs."""
        self._ensure_safety_vars()

        card = ctk.CTkFrame(
            parent,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )
        # Auto-place respecting parent's existing geometry manager (pack or grid)
        grid_slaves = parent.grid_slaves()
        if grid_slaves:
            next_row = (
                max((int(w.grid_info().get("row", 0)) for w in grid_slaves), default=-1)
                + 1
            )
            card.grid(row=next_row, column=0, sticky="ew", pady=(0, 10))
        else:
            card.pack(fill="x", pady=(0, 10))

        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=14, pady=8)

        expanded = [False]

        body = ctk.CTkFrame(inner, fg_color="transparent")

        def _toggle() -> None:
            expanded[0] = not expanded[0]
            if expanded[0]:
                toggle_btn.configure(text="▾  Safety & Anti-AFK")
                body.pack(fill="x", pady=(8, 4))
            else:
                toggle_btn.configure(text="▸  Safety & Anti-AFK")
                body.pack_forget()

        toggle_btn = ctk.CTkButton(
            inner,
            text="▸  Safety & Anti-AFK",
            height=30,
            corner_radius=8,
            fg_color="transparent",
            hover_color=theme.HOVER,
            text_color=theme.TEXT,
            font=(self.font, 13, "bold"),
            anchor="w",
            command=_toggle,
        )
        toggle_btn.pack(fill="x")

        # Body content (hidden by default)
        ctk.CTkCheckBox(
            body,
            text="Anti-AFK",
            variable=self._safety_anti_afk_var,
            command=self._safety_on_anti_afk_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        ).pack(anchor="w", pady=(0, 8))

        afk_grid = ctk.CTkFrame(body, fg_color="transparent")
        afk_grid.pack(fill="x", pady=(0, 8))
        afk_grid.grid_columnconfigure(0, weight=1)
        afk_grid.grid_columnconfigure(1, weight=1)

        int_col = ctk.CTkFrame(afk_grid, fg_color="transparent")
        int_col.grid(row=0, column=0, sticky="w", padx=(0, 10))
        ctk.CTkLabel(
            int_col,
            text="Interval (s)",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        int_entry = self._make_entry(
            int_col, self._safety_afk_interval_var, width=90
        )
        int_entry.pack(anchor="w")
        int_entry.bind("<FocusOut>", self._safety_commit_interval, add="+")
        int_entry.bind("<Return>", self._safety_commit_interval, add="+")
        int_entry.bind("<KP_Enter>", self._safety_commit_interval, add="+")

        key_col = ctk.CTkFrame(afk_grid, fg_color="transparent")
        key_col.grid(row=0, column=1, sticky="w")
        ctk.CTkLabel(
            key_col,
            text="Key",
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))
        key_entry = self._make_entry(
            key_col, self._safety_afk_key_var, width=100
        )
        key_entry.pack(anchor="w")
        key_entry.bind("<FocusOut>", self._safety_commit_key, add="+")
        key_entry.bind("<Return>", self._safety_commit_key, add="+")
        key_entry.bind("<KP_Enter>", self._safety_commit_key, add="+")

        ctk.CTkCheckBox(
            body,
            text="Auto focus Roblox on start",
            variable=self._safety_auto_focus_var,
            command=self._safety_on_auto_focus_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        ).pack(anchor="w")

        # Expose helper attributes on card for programmatic inspection/toggling
        card._safety_toggle_btn = toggle_btn  # type: ignore[attr-defined]
        card._safety_body = body  # type: ignore[attr-defined]
        card._safety_toggle = _toggle  # type: ignore[attr-defined]
        return card

    # ------------------------------------------------------------------
    # Generic feature panels & status groups
    # ------------------------------------------------------------------

    def _make_panel_context(self, feature_id: str):
        from rbx_manager.farm.base import PanelContext

        return PanelContext(
            app=self.app,
            controller=self.controller,
            font=self.font,
            on_config_changed=self._on_config_changed,
            build_safety_card=self._build_safety_card,
            make_card=self._make_card,
            make_entry=self._make_entry,
            make_stat_row=self._st_make_stat_row,
            post_event=lambda ev, payload, fid=feature_id: self.controller.post_feature_event(fid, ev, payload),
            set_start_blocked=lambda reason, fid=feature_id: self.set_start_blocked(reason, feature_id=fid),
        )

    def _build_registered_feature_panels(self) -> None:
        """Build panels for all features registered via the generic PanelContext contract."""
        for feat in feature_registry.get_features():
            pctx = self._make_panel_context(feat.id)
            panel = feat.build_panel(self.config_area, pctx)
            self._feature_panels[feat.id] = panel

    def _build_status_panel(self) -> None:
        """Build Live Status & Stats inside `self.status_panel` (T7)."""
        self._st_built = True
        self._st_shown_group: str | None = None
        self._runtime_after_id: str | None = None
        self._runtime_fallback_start: float | None = None

        # Cancel any active runtime timer cleanly when widget is destroyed
        def _on_status_destroy(event: Any) -> None:
            if event.widget in (self, self.status_panel):
                self._stop_runtime_timer()

        tk.Frame.bind(self.status_panel, "<Destroy>", _on_status_destroy, add="+")
        tk.Frame.bind(self, "<Destroy>", _on_status_destroy, add="+")

        self.status_panel.grid_columnconfigure(0, weight=1)

        # Row 0: Header / State + Runtime
        hdr = ctk.CTkFrame(self.status_panel, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 0))

        hdr_top = ctk.CTkFrame(hdr, fg_color="transparent")
        hdr_top.pack(fill="x")
        ctk.CTkLabel(
            hdr_top,
            text="LIVE STATUS",
            height=14,
            font=(self.font, 11, "bold"),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(side="left")
        self._st_sync_badge_lbl = ctk.CTkLabel(
            hdr_top,
            text="● Saved",
            height=14,
            font=(self.font, 10, "bold"),
            text_color=theme.TEXT_DIM,
            anchor="e",
        )
        self._st_sync_badge_lbl.pack(side="right")

        self._st_state_lbl = ctk.CTkLabel(
            hdr,
            text="Idle",
            height=18,
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
            wraplength=248,
            justify="left",
            anchor="w",
        )
        self._st_state_lbl.pack(fill="x", anchor="w", pady=(1, 0))

        rt_row = ctk.CTkFrame(hdr, fg_color="transparent")
        rt_row.pack(fill="x", pady=(3, 0))
        ctk.CTkLabel(
            rt_row,
            text="Total runtime",
            height=17,
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(side="left")
        self._st_runtime_lbl = ctk.CTkLabel(
            rt_row,
            text="00:00:00",
            height=17,
            font=("Consolas", 12, "bold"),
            text_color=theme.TEXT,
            anchor="e",
        )
        self._st_runtime_lbl.pack(side="right")

        # Shown while running right beneath Total runtime
        self._st_session_row = ctk.CTkFrame(hdr, fg_color="transparent")
        ctk.CTkLabel(
            self._st_session_row,
            text="Session",
            height=16,
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(side="left")
        self._st_session_lbl = ctk.CTkLabel(
            self._st_session_row,
            text="00:00:00",
            height=16,
            font=("Consolas", 11, "bold"),
            text_color=theme.CHIP_RUN_FG,
            anchor="e",
        )
        self._st_session_lbl.pack(side="right")

        # Row 1: Divider
        ctk.CTkFrame(
            self.status_panel,
            height=1,
            fg_color=theme.BORDER,
            corner_radius=0,
        ).grid(row=1, column=0, sticky="ew", padx=14, pady=(8, 8))

        # Row 2: Task-specific stat groups container
        self._st_stats_container = ctk.CTkFrame(
            self.status_panel, fg_color="transparent"
        )
        self._st_stats_container.grid(row=2, column=0, sticky="ew", padx=14)
        self._st_stats_container.grid_columnconfigure(0, weight=1)

        # -- Registered feature status groups --
        for feat in feature_registry.get_features():
            builder = getattr(feat, "build_status_group", None)
            if callable(builder):
                self._feature_status_groups[feat.id] = builder(
                    self._st_stats_container, self._make_panel_context(feat.id)
                )

        # Row 3: Divider
        ctk.CTkFrame(
            self.status_panel,
            height=1,
            fg_color=theme.BORDER,
            corner_radius=0,
        ).grid(row=3, column=0, sticky="ew", padx=14, pady=(8, 8))

        # Row 4: Scoped Reset stats buttons (active task + reset all)
        reset_row = ctk.CTkFrame(self.status_panel, fg_color="transparent")
        reset_row.grid(row=4, column=0, sticky="ew", padx=14, pady=(0, 14))
        reset_row.grid_columnconfigure(0, weight=1)
        reset_row.grid_columnconfigure(1, weight=0)

        self._st_reset_btn = ctk.CTkButton(
            reset_row,
            text=f"Reset {self._task_label()}",
            height=30,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.font, 12, "bold"),
            command=self._on_reset_stats,
        )
        self._st_reset_btn.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        self._st_reset_all_btn = ctk.CTkButton(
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
            font=(self.font, 11, "bold"),
            command=self._on_reset_all_stats,
        )
        self._st_reset_all_btn.grid(row=0, column=1, sticky="e")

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
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(side="left")
        val_lbl = ctk.CTkLabel(
            row,
            text=initial_value,
            height=17,
            font=(self.font, 12, "bold"),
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
        if not getattr(self, "_st_built", False):
            return
        task_val = self._active_task_value()
        total_sec = self.controller.get_total_runtime_sec(task_val)
        theme.set_cfg(
            self._st_runtime_lbl,
            text=self._st_format_duration(total_sec),
        )
        if self._running:
            sess_sec = self.controller.get_session_elapsed()
            if sess_sec <= 0.0 and self._runtime_fallback_start is not None:
                sess_sec = max(0.0, time.monotonic() - self._runtime_fallback_start)
            theme.set_cfg(
                self._st_session_lbl,
                text=self._st_format_duration(sess_sec),
            )
            if not self._st_session_row.winfo_manager():
                self._st_session_row.pack(fill="x", pady=(1, 0))
        else:
            if self._st_session_row.winfo_manager():
                self._st_session_row.pack_forget()

    def _start_runtime_timer(self) -> None:
        if not getattr(self, "_st_built", False):
            return
        self._stop_runtime_timer()
        self._runtime_fallback_start = time.monotonic()
        self._st_update_runtime_labels()
        try:
            self._runtime_after_id = self.after(1000, self._tick_runtime)
        except Exception:
            self._runtime_after_id = None

    def _stop_runtime_timer(self) -> None:
        after_id = getattr(self, "_runtime_after_id", None)
        if after_id is not None:
            try:
                self.after_cancel(after_id)
            except Exception:
                pass
            self._runtime_after_id = None
        self._runtime_fallback_start = None
        if getattr(self, "_st_built", False) and hasattr(self, "_st_session_row"):
            try:
                if self._st_session_row.winfo_exists() and self._st_session_row.winfo_manager():
                    self._st_session_row.pack_forget()
            except Exception:
                pass

    def _tick_runtime(self) -> None:
        prev_id = getattr(self, "_runtime_after_id", None)
        self._runtime_after_id = None
        if prev_id is not None:
            try:
                self.after_cancel(prev_id)
            except Exception:
                pass
        if not self._running or not getattr(self, "_st_built", False):
            return
        try:
            if not self.winfo_exists() or not self._st_runtime_lbl.winfo_exists():
                return
        except Exception:
            return

        self._st_update_runtime_labels()

        try:
            self._runtime_after_id = self.after(1000, self._tick_runtime)
        except Exception:
            self._runtime_after_id = None

    def refresh_live_status_from_json(self, *, reload_from_disk: bool = True) -> None:
        """Read saved stats from `data/farm_stats.json` and render them in Live Status."""
        if not self.controller.available or not getattr(self, "_st_built", False):
            return
        stats = self.controller.get_saved_stats(reload_from_disk=reload_from_disk)
        if stats is None:
            return

        # Generic feature saved stats
        for fid, grp in self._feature_status_groups.items():
            grp.update_from_saved(stats.feature_section(fid))
        if not self._running:
            for grp in self._feature_status_groups.values():
                if hasattr(grp, "set_active_slot"):
                    grp.set_active_slot("")
                grp.set_move_status("")
            saved_state = stats.last_state_for(self._active_task_value())
            theme.set_cfg(
                self._st_state_lbl,
                text=saved_state if saved_state and saved_state != "Stopped" else "Idle",
            )
            theme.set_cfg(
                self._st_sync_badge_lbl,
                text="● Saved",
                text_color=theme.TEXT_DIM,
            )

        self._st_update_runtime_labels()

    def _on_reset_stats(self) -> None:
        """Reset only the currently active Farm task in Engine + JSON."""
        if not self.controller.available:
            return
        task_val = self._active_task_value()
        task_name = self._task_label()
        self.controller.reset_stats(task_val)
        if not getattr(self, "_st_built", False):
            return
        for grp in self._feature_status_groups.values():
            if hasattr(grp, "reset_view_cache"):
                grp.reset_view_cache()
        if self._running:
            self._runtime_fallback_start = time.monotonic()
        self.refresh_live_status_from_json(reload_from_disk=False)
        if hasattr(self.app, "show_toast"):
            self.app.show_toast(f"Reset {task_name} stats.", kind="ok")

    def _on_reset_all_stats(self) -> None:
        """Reset all Farm tasks in Engine + JSON."""
        if not self.controller.available:
            return
        self.controller.reset_stats(None)
        if not getattr(self, "_st_built", False):
            return
        for grp in self._feature_status_groups.values():
            if hasattr(grp, "reset_view_cache"):
                grp.reset_view_cache()
        if self._running:
            self._runtime_fallback_start = time.monotonic()
        self.refresh_live_status_from_json(reload_from_disk=False)
        if hasattr(self.app, "show_toast"):
            self.app.show_toast("Reset all Farm stats.", kind="ok")

    def _sync_status_group(self) -> None:
        """Toggle active feature stats group in `self.status_panel`."""
        if not getattr(self, "_st_built", False):
            return
        target_group = self._active_task_value()
        if target_group not in self._feature_status_groups and self._feature_status_groups:
            target_group = next(iter(self._feature_status_groups))
        if hasattr(self, "_st_reset_btn"):
            theme.set_cfg(self._st_reset_btn, text=f"Reset {self._task_label()}")
        if self._st_shown_group != target_group:
            self._st_shown_group = target_group
            for grp in self._feature_status_groups.values():
                grp.frame.grid_forget()
            if target_group in self._feature_status_groups:
                self._feature_status_groups[target_group].frame.grid(row=0, column=0, sticky="ew")
        self._st_update_runtime_labels()
        if not self._running:
            self.refresh_live_status_from_json(reload_from_disk=True)

    # ------------------------------------------------------------------
    # Task switching & config propagation
    # ------------------------------------------------------------------

    def _sync_task_panel(self) -> None:
        if not self.controller.available:
            return
        self.task_seg_var.set(self._task_label())
        val = self._active_task_value()
        for panel in self._feature_panels.values():
            panel.frame.grid_forget()
        if val in self._feature_panels:
            self._feature_panels[val].frame.grid(row=0, column=0, sticky="nsew")
        elif self._feature_panels:
            next(iter(self._feature_panels.values())).frame.grid(row=0, column=0, sticky="nsew")
        self._sync_status_group()
        self._refresh_start_button_state()

    def _on_task_changed(self, value: str) -> None:
        if not self.controller.available:
            return
        if self._running:
            self.task_seg_var.set(self._task_label())
            return
        self.controller.active_task = self._task_mode_from_label(value)
        self._sync_task_panel()
        self._on_config_changed()

    def _on_toggle_start(self) -> None:
        if not self.controller.available:
            return
        if self._running or self.controller.is_running():
            self.controller.stop()
        else:
            self.controller.start()

    def _on_only_focused_changed(self) -> None:
        if not self.controller.available:
            return
        self.controller.settings.only_when_roblox_focused = bool(
            self.only_focused_var.get()
        )
        self._on_config_changed()

    def _on_view_destroy(self, event: Any) -> None:
        if event.widget is self:
            self._cancel_debounced_save()

    def _cancel_debounced_save(self) -> None:
        after_id = self._save_after_id
        if after_id is not None:
            self._save_after_id = None
            try:
                self.after_cancel(after_id)
            except Exception:
                pass

    def _flush_debounced_save(self) -> None:
        self._save_after_id = None
        if not self.controller.available:
            return
        self.controller.save()

    def _on_config_changed(self) -> None:
        """Push live config to engine and schedule a 600ms debounced profile save."""
        if not self.controller.available or self._populating:
            return
        self.controller.push_config()
        self._cancel_debounced_save()
        try:
            if self.winfo_exists():
                self._save_after_id = self.after(
                    _SAVE_DEBOUNCE_MS, self._flush_debounced_save
                )
        except Exception:
            self._save_after_id = None

    # ------------------------------------------------------------------
    # Target client selection & window detection (hosted in Settings view)
    # ------------------------------------------------------------------

    def build_target_card(self, parent: tk.Misc) -> ctk.CTkFrame | None:
        """Build the Farm target window card inside the Settings view."""
        if not self.controller.available:
            return None

        self._ensure_safety_vars()

        card = ctk.CTkFrame(
            parent,
            fg_color=theme.CARD,
            border_color=theme.BORDER,
            border_width=1,
            corner_radius=12,
        )

        # Header matching Settings cards
        hdr = ctk.CTkFrame(card, fg_color="transparent")
        hdr.pack(fill="x", padx=16, pady=(14, 10))
        left = ctk.CTkFrame(hdr, fg_color="transparent")
        left.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            left,
            text="Farm target window",
            font=(self.font, 13, "bold"),
            text_color=theme.TEXT,
        ).pack(anchor="w")
        self._target_desc_lbl = ctk.CTkLabel(
            left,
            text=self._format_target_desc(),
            font=(self.font, 12),
            text_color=theme.TEXT_DIM,
        )
        self._target_desc_lbl.pack(anchor="w")

        ctk.CTkFrame(card, height=1, fg_color=theme.BORDER).pack(fill="x", padx=16)

        target_inner = ctk.CTkFrame(card, fg_color="transparent")
        target_inner.pack(fill="x", padx=16, pady=(12, 14))

        # Row A: Target dropdown + right-aligned window status
        row_a = ctk.CTkFrame(target_inner, fg_color="transparent")
        row_a.pack(fill="x", pady=(0, 10))

        ctk.CTkLabel(
            row_a,
            text="Target client:",
            font=(self.font, 12, "bold"),
            text_color=theme.TEXT,
        ).pack(side="left", padx=(0, 8))

        self.target_var = tk.StringVar(value=_FOCUSED_TARGET_LABEL)
        self.target_menu = ctk.CTkOptionMenu(
            row_a,
            values=[_FOCUSED_TARGET_LABEL],
            variable=self.target_var,
            command=self._on_target_changed,
            width=230,
            height=30,
            corner_radius=8,
            fg_color=theme.CARD_2,
            button_color=theme.HOVER,
            button_hover_color=theme.BORDER,
            dropdown_fg_color=theme.CARD,
            dropdown_hover_color=theme.HOVER,
            dropdown_text_color=theme.TEXT,
            text_color=theme.TEXT,
            font=(self.font, 12),
        )
        self.target_menu.pack(side="left")

        self.win_info_lbl = ctk.CTkLabel(
            row_a,
            text="No Roblox window detected",
            font=(self.font, 12),
            text_color=theme.CHIP_ERR_FG,
            anchor="e",
        )
        self.win_info_lbl.pack(side="right", padx=(10, 0))

        # Row B: Detect + Focus window + Focus checkboxes
        row_b = ctk.CTkFrame(target_inner, fg_color="transparent")
        row_b.pack(fill="x", pady=(0, 8))

        ctk.CTkButton(
            row_b,
            text="⟳ Detect",
            width=86,
            height=30,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.font, 12),
            command=self._on_detect_window,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            row_b,
            text="Focus window",
            width=110,
            height=30,
            corner_radius=8,
            fg_color=theme.CARD_2,
            hover_color=theme.HOVER,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=(self.font, 12),
            command=self._on_focus_window,
        ).pack(side="left", padx=(0, 16))

        self.only_focused_var = tk.BooleanVar(
            value=bool(self.controller.settings.only_when_roblox_focused)
        )
        self.only_focused_cb = ctk.CTkCheckBox(
            row_b,
            text="Only run when Roblox is focused",
            variable=self.only_focused_var,
            command=self._on_only_focused_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        )
        self.only_focused_cb.pack(side="left")

        # Row C: Auto-focus on Start checkbox (synced with Safety card)
        row_c = ctk.CTkFrame(target_inner, fg_color="transparent")
        row_c.pack(fill="x", pady=(0, 8))

        self._auto_focus_cb = ctk.CTkCheckBox(
            row_c,
            text=self._format_auto_focus_label(),
            variable=self._safety_auto_focus_var,
            command=self._safety_on_auto_focus_changed,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=4,
            fg_color=theme.BLUE,
            hover_color=theme.BLUE_HOVER,
            text_color=theme.TEXT,
            font=(self.font, 12),
        )
        self._auto_focus_cb.pack(side="left")

        # Row D: Info line
        ctk.CTkLabel(
            target_inner,
            text="ⓘ Input goes to the focused window. Only one client can be farmed at a time.",
            height=16,
            font=(self.font, 11),
            text_color=theme.TEXT_DIM,
            anchor="w",
        ).pack(anchor="w")

        self.refresh_targets()
        return card

    def refresh_targets(self) -> None:
        if not self.controller.available or self.target_menu is None or self.target_var is None:
            return

        with self.app._pids_lock:
            pids_snapshot = dict(self.app.pids)

        values: list[str] = [_FOCUSED_TARGET_LABEL]
        pid_map: dict[str, int | None] = {_FOCUSED_TARGET_LABEL: None}

        for acc in self.app.storage.accounts:
            pid = pids_snapshot.get(acc.id)
            if pid:
                label = f"{acc.label} (pid {pid})"
                if label in pid_map:
                    continue
                values.append(label)
                pid_map[label] = int(pid)

        self._target_pid_map = pid_map
        self.target_menu.configure(values=values)

        current_pid = self.controller.get_target_pid()
        matched_label: str | None = None
        if current_pid is not None:
            for lbl, mapped_pid in pid_map.items():
                if mapped_pid == current_pid:
                    matched_label = lbl
                    break

        if matched_label is not None:
            self.target_var.set(matched_label)
        else:
            self.target_var.set(_FOCUSED_TARGET_LABEL)
            if current_pid is not None:
                self.controller.set_target_pid(None)

        self._update_window_info()

    def _update_window_info(self) -> None:
        if not self.controller.available or self.win_info_lbl is None:
            return
        win = self.controller.detect_window()
        if win is not None:
            w = win.client_rect.width
            h = win.client_rect.height
            proc = win.process_name or "Roblox"
            self.win_info_lbl.configure(
                text=f"Window: {proc}  {w}×{h}",
                text_color=theme.TEXT_DIM,
            )
        else:
            self.win_info_lbl.configure(
                text="No Roblox window detected",
                text_color=theme.CHIP_ERR_FG,
            )

    def _on_target_changed(self, choice: str) -> None:
        if not self.controller.available:
            return
        pid = self._target_pid_map.get(choice)
        self.controller.set_target_pid(pid)
        self._update_window_info()

    def _on_detect_window(self) -> None:
        if not self.controller.available:
            return
        self._update_window_info()

    def _on_focus_window(self) -> None:
        if not self.controller.available:
            return
        if not self.controller.focus_target_window():
            self.app.show_toast("No matching Roblox window detected.", kind="warn")
        else:
            self._update_window_info()

    # ------------------------------------------------------------------
    # Public / shared hooks for controller messages and T5-T8
    # ------------------------------------------------------------------

    def _format_start_label(self) -> str:
        lbl = self.controller.get_hotkey_display("farm_toggle")
        return f"▶ Start  {lbl}" if lbl and lbl != "—" else "▶ Start"

    def _format_stop_label(self) -> str:
        lbl = self.controller.get_hotkey_display("farm_estop")
        return f"■ Stop  {lbl}" if lbl and lbl != "—" else "■ Stop"

    def _format_target_desc(self) -> str:
        lbl = self.controller.get_hotkey_display("farm_toggle")
        suffix = f" ({lbl})" if lbl and lbl != "—" else ""
        return f"Choose which Roblox window Farm targets and how focus behaves on Start{suffix}."

    def _format_auto_focus_label(self) -> str:
        lbl = self.controller.get_hotkey_display("farm_toggle")
        suffix = f" ({lbl})" if lbl and lbl != "—" else ""
        return f"Auto focus Roblox window on Start{suffix}"

    def refresh_hotkey_labels(self) -> None:
        """Refresh all UI labels referencing Farm Start/Stop and Emergency Stop hotkeys."""
        self._refresh_start_button_state()
        if hasattr(self, "_target_desc_lbl"):
            theme.set_cfg(self._target_desc_lbl, text=self._format_target_desc())
        if hasattr(self, "_auto_focus_cb"):
            theme.set_cfg(self._auto_focus_cb, text=self._format_auto_focus_label())

    def _refresh_start_button_state(self) -> None:
        if not self.controller.available:
            return
        if self._running:
            theme.set_cfg(
                self.start_btn,
                text=self._format_stop_label(),
                state="normal",
                fg_color=theme.RED,
                hover_color=theme.RED_HOVER,
                text_color="#FFFFFF",
            )
            if self._start_hint_lbl.winfo_manager():
                self._start_hint_lbl.pack_forget()
            return

        blocked_reason = self._start_blocked_reasons.get(self._active_task_value())
        if blocked_reason:
            theme.set_cfg(
                self.start_btn,
                text=self._format_start_label(),
                state="disabled",
                fg_color=theme.CARD_2,
                hover_color=theme.CARD_2,
                text_color=theme.TEXT_DIM,
            )
            theme.set_cfg(self._start_hint_lbl, text=blocked_reason)
            if not self._start_hint_lbl.winfo_manager():
                self._start_hint_lbl.pack(side="right", padx=(0, 10))
        else:
            theme.set_cfg(
                self.start_btn,
                text=self._format_start_label(),
                state="normal",
                fg_color=theme.BLUE,
                hover_color=theme.BLUE_HOVER,
                text_color="#FFFFFF",
            )
            if self._start_hint_lbl.winfo_manager():
                self._start_hint_lbl.pack_forget()

    def set_start_blocked(self, reason: str | None, *, feature_id: str | None = None) -> None:
        """Allow a feature panel to block Start with a dim hint when not ready."""
        if not self.controller.available:
            return
        fid = str(feature_id or self._active_task_value()).strip().lower()
        self._start_blocked_reasons[fid] = reason
        self._refresh_start_button_state()

    def set_running_ui(self, running: bool, state_label: str = "") -> None:
        if not self.controller.available:
            return
        was_running = self._running
        self._running = bool(running)
        theme.set_cfg(self.task_seg, state="disabled" if self._running else "normal")

        if self._running:
            if state_label.startswith("Waiting for Roblox focus"):
                theme.set_cfg(self._status_pill_frame, fg_color=theme.CHIP_LCH_BG)
                theme.set_cfg(
                    self._status_pill_lbl,
                    text="● Waiting for focus",
                    text_color=theme.CHIP_LCH_FG,
                )
            else:
                theme.set_cfg(self._status_pill_frame, fg_color=theme.CHIP_RUN_BG)
                theme.set_cfg(
                    self._status_pill_lbl,
                    text="● Running",
                    text_color=theme.CHIP_RUN_FG,
                )
            if not was_running:
                self._start_runtime_timer()
            if getattr(self, "_st_built", False):
                if state_label:
                    theme.set_cfg(self._st_state_lbl, text=state_label)
                if hasattr(self, "_st_sync_badge_lbl"):
                    theme.set_cfg(
                        self._st_sync_badge_lbl,
                        text="● Live",
                        text_color=theme.CHIP_RUN_FG,
                    )
        else:
            theme.set_cfg(self._status_pill_frame, fg_color=theme.CHIP_IDL_BG)
            theme.set_cfg(
                self._status_pill_lbl,
                text="● Idle",
                text_color=theme.CHIP_IDL_FG,
            )
            self._stop_runtime_timer()
            if getattr(self, "_st_built", False):
                theme.set_cfg(self._st_state_lbl, text=state_label or "Idle")
                for grp in self._feature_status_groups.values():
                    if hasattr(grp, "set_active_slot"):
                        grp.set_active_slot("")
                    grp.set_move_status("")
                if hasattr(self, "_st_sync_badge_lbl"):
                    theme.set_cfg(
                        self._st_sync_badge_lbl,
                        text="● Saved",
                        text_color=theme.TEXT_DIM,
                    )
                self._st_update_runtime_labels()

        self._refresh_start_button_state()

    def on_status(self, st: Any) -> None:
        if not self.controller.available:
            return
        running = bool(getattr(st, "running", False))
        state_label = str(getattr(st, "state_label", "") or "")
        self.set_running_ui(running, state_label)

        if not getattr(self, "_st_built", False):
            return

        theme.set_cfg(
            self._st_state_lbl,
            text=state_label or ("Running" if running else "Idle"),
        )

        # Read persisted JSON snapshot as source of truth, overlaid with live fields
        saved = self.controller.get_saved_stats(reload_from_disk=False)

        # Generic feature stats
        for fid, grp in self._feature_status_groups.items():
            saved_sec = saved.feature_section(fid) if saved is not None else {}
            grp.update_from_status(st, saved_sec, running=running)

        self._st_update_runtime_labels()
        self._sync_status_group()

    def on_log(self, msg: str) -> None:
        """Farm logs are recorded in the main Activity tab."""
        return

    def on_feature_event(self, feature_id: str, event: str, payload: Any) -> None:
        """Dispatch a feature-scoped async UI event to the registered FeaturePanel."""
        panel = self._feature_panels.get(str(feature_id or "").strip().lower())
        if panel is not None and hasattr(panel, "on_event"):
            panel.on_event(event, payload)

    def on_theme_changed(self) -> None:
        """Theme hook (all widgets in FarmView use adaptive CustomTkinter tokens)."""
        return

    def populate_from_config(self) -> None:
        """Sync all view widgets and active task tab from loaded `controller` config."""
        if not self.controller.available:
            return
        self._populating = True
        try:
            if self.only_focused_var is not None:
                self.only_focused_var.set(
                    bool(self.controller.settings.only_when_roblox_focused)
                )
            for panel in self._feature_panels.values():
                panel.sync_from_config()
            self._safety_populate()
            self._sync_task_panel()
            self.refresh_live_status_from_json(reload_from_disk=True)
        finally:
            self._populating = False
