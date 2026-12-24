"""Fishing feature registration (Phase 2 adapter)."""

from __future__ import annotations

import threading
from typing import Any

from core.models import FishingConfig
from rbx_manager.farm.base import PanelContext, TaskContext


class _PlaceholderPanel:
    def __init__(self, frame: Any) -> None:
        self.frame = frame

    def sync_from_config(self) -> None:
        return None


class _EngineLoopAdapter:
    """Transitional adapter calling the existing FarmEngine._run_fishing_loop."""

    def __init__(self, ctx: TaskContext) -> None:
        self._ctx = ctx

    def run(self, stop_event: threading.Event) -> None:
        del stop_event
        self._ctx.engine._run_fishing_loop()

    def on_config_changed(self, cfg: Any) -> None:
        del cfg
        return None


class FishingFeature:
    id: str = "fishing"
    label: str = "Fishing"
    config_cls: type = FishingConfig
    stats_keys: tuple[str, ...] = (
        "runtime_sec",
        "casts",
        "catches",
        "last_item",
        "last_stop_reason",
        "items_total",
        "history",
        "last_state",
    )
    thread_name: str = "FishingWorker"

    def create_task(self, ctx: TaskContext) -> _EngineLoopAdapter:
        return _EngineLoopAdapter(ctx)

    def build_panel(self, parent: Any, ctx: PanelContext) -> _PlaceholderPanel:
        del ctx
        return _PlaceholderPanel(parent)


FEATURE = FishingFeature()
