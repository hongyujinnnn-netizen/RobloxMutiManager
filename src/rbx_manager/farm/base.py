"""Generic automation feature contracts and runtime context dataclasses.

This module intentionally imports only the Python standard library so shared
automation code never depends on any concrete game feature.
"""

from __future__ import annotations

from dataclasses import dataclass
import threading
from typing import Any, Callable, Protocol, runtime_checkable


@dataclass
class TaskContext:
    """Runtime dependencies handed by FarmEngine to a running FarmTask."""

    controller: Any
    stop_event: threading.Event
    input_paused: threading.Event
    lock: Any
    emit_status: Callable[..., None]
    log: Callable[[str], None]
    stats: Any
    get_settings: Callable[[], Any]
    capture: Any = None
    get_config: Callable[[], Any] | None = None
    capture_pil_frame: Callable[..., Any] | None = None
    capture_pil_with_rect: Callable[..., Any] | None = None
    matcher: Any = None
    safe_move: Callable[..., Any] | None = None
    estop_key_label: str = "F8"
    ocr_fn: Any = None
    maybe_run_screen_match: Callable[..., bool] | None = None
    get_screen_rule: Callable[[], Any] | None = None
    engine: Any = None


@dataclass
class PanelContext:
    """UI dependencies handed by FarmView to a FeaturePanel builder."""

    app: Any
    controller: Any
    font: str
    on_config_changed: Callable[[], None]
    build_safety_card: Callable[[Any], Any] | None = None
    make_card: Callable[..., Any] | None = None
    make_entry: Callable[..., Any] | None = None
    make_stat_row: Callable[..., Any] | None = None
    post_event: Callable[[str, Any], None] | None = None
    set_start_blocked: Callable[[str | None], None] | None = None


@runtime_checkable
class FeaturePanel(Protocol):
    """UI panel contract for a single farm feature inside FarmView."""

    frame: Any

    def sync_from_config(self) -> None: ...


@runtime_checkable
class FeatureStatusGroup(Protocol):
    """Live Status stats group rendered for a single farm feature."""

    frame: Any

    def update_from_saved(self, saved_section: dict[str, Any]) -> None: ...

    def update_from_status(
        self, st: Any, saved_section: dict[str, Any], *, running: bool
    ) -> None: ...

    def set_move_status(self, text: str) -> None: ...


@runtime_checkable
class FarmTask(Protocol):
    """Background worker contract executed by FarmEngine."""

    def run(self, stop_event: threading.Event) -> None: ...

    def on_config_changed(self, cfg: Any) -> None: ...


@runtime_checkable
class FarmFeature(Protocol):
    """Plugin contract describing a removable farm feature."""

    id: str
    label: str
    config_cls: type
    stats_keys: tuple[str, ...]

    def create_task(self, ctx: TaskContext) -> FarmTask: ...

    def build_panel(self, parent: Any, ctx: PanelContext) -> FeaturePanel: ...
