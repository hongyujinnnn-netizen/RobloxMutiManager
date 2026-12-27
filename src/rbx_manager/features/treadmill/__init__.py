"""Treadmill (TAB-only Anti-AFK) feature registration."""

from __future__ import annotations

from typing import Any

from rbx_manager.farm.base import PanelContext, TaskContext
from .config import TreadmillConfig
from .panel import TreadmillPanel, TreadmillStatusGroup
from .task import TreadmillTask


class TreadmillFeature:
    id: str = "treadmill"
    label: str = "Treadmill"
    config_cls: type = TreadmillConfig
    stats_keys: tuple[str, ...] = (
        "runtime_sec",
        "pulses",
        "last_pulse_at",
        "last_state",
    )
    thread_name: str = "TreadmillWorker"

    def create_task(self, ctx: TaskContext) -> TreadmillTask:
        return TreadmillTask(ctx)

    def build_panel(self, parent: Any, ctx: PanelContext) -> TreadmillPanel:
        return TreadmillPanel(parent, ctx)

    def build_status_group(self, parent: Any, ctx: PanelContext) -> TreadmillStatusGroup:
        return TreadmillStatusGroup(parent, ctx)


FEATURE = TreadmillFeature()
