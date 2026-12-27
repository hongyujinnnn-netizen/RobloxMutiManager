"""Auto Mine feature registration."""

from __future__ import annotations

from typing import Any

from rbx_manager.farm.base import PanelContext, TaskContext
from .config import AutoMineConfig
from .panel import AutoMinePanel, AutoMineStatusGroup
from .task import AutoMineTask


class AutoMineFeature:
    id: str = "auto_mine"
    label: str = "Auto Mine"
    config_cls: type = AutoMineConfig
    stats_keys: tuple[str, ...] = (
        "runtime_sec",
        "ores_mined",
        "elevators_ridden",
        "ladders_climbed",
        "last_state",
    )
    thread_name: str = "AutoMineWorker"

    def create_task(self, ctx: TaskContext) -> AutoMineTask:
        return AutoMineTask(ctx)

    def build_panel(self, parent: Any, ctx: PanelContext) -> AutoMinePanel:
        return AutoMinePanel(parent, ctx)

    def build_status_group(self, parent: Any, ctx: PanelContext) -> AutoMineStatusGroup:
        return AutoMineStatusGroup(parent, ctx)


FEATURE = AutoMineFeature()
