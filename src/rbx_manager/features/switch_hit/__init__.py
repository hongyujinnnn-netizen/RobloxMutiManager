"""Switch Hit / Auto Monster Hunt feature registration."""

from __future__ import annotations

from typing import Any

from rbx_manager.farm.base import PanelContext, TaskContext
from .config import SwitchHitConfig
from .panel import SwitchHitPanel, SwitchHitStatusGroup
from .task import SwitchHitTask


class SwitchHitFeature:
    id: str = "switch_hit"
    label: str = "Switch Hit"
    config_cls: type = SwitchHitConfig
    stats_keys: tuple[str, ...] = (
        "runtime_sec",
        "swings",
        "loops",
        "last_hits_per_sec",
        "kills",
        "ttk_sum_sec",
        "ttk_count",
        "last_state",
    )
    thread_name: str = "SwitchHitWorker"

    def can_start(self, cfg: Any, screen_rule: Any = None) -> tuple[bool, str]:
        switch_ready = bool(
            isinstance(cfg, SwitchHitConfig) and cfg.enabled and len(cfg.valid_slots()) > 0
        )
        screen_ready = bool(
            screen_rule is not None and screen_rule.enabled and screen_rule.is_configured()
        )
        if not switch_ready and not screen_ready:
            return (
                False,
                "Cannot start: select at least one Switch Hit slot (1–0) or enable a configured Auto Screen Trigger.",
            )
        return True, ""

    def create_task(self, ctx: TaskContext) -> SwitchHitTask:
        return SwitchHitTask(ctx)

    def build_panel(self, parent: Any, ctx: PanelContext) -> SwitchHitPanel:
        return SwitchHitPanel(parent, ctx)

    def build_status_group(self, parent: Any, ctx: PanelContext) -> SwitchHitStatusGroup:
        return SwitchHitStatusGroup(parent, ctx)


FEATURE = SwitchHitFeature()
