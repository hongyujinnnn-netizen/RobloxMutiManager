"""Fishing feature registration."""

from __future__ import annotations

from typing import Any

from rbx_manager.farm.base import PanelContext, TaskContext
from .config import FishingConfig
from .panel import FishingPanel, FishingStatusGroup
from .task import FishingTask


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

    def create_task(self, ctx: TaskContext) -> FishingTask:
        return FishingTask(ctx)

    def build_panel(self, parent: Any, ctx: PanelContext) -> FishingPanel:
        return FishingPanel(parent, ctx)

    def build_status_group(self, parent: Any, ctx: PanelContext) -> FishingStatusGroup:
        return FishingStatusGroup(parent, ctx)


FEATURE = FishingFeature()
