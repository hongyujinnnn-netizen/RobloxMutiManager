"""Switch Hit / Auto Monster Hunt feature registration (Phase 2 adapter)."""

from __future__ import annotations

import threading
from typing import Any

from core.models import SwitchHitConfig
from rbx_manager.farm.base import PanelContext, TaskContext


class _PlaceholderPanel:
    def __init__(self, frame: Any) -> None:
        self.frame = frame

    def sync_from_config(self) -> None:
        return None


class _EngineLoopAdapter:
    """Transitional adapter calling the existing FarmEngine._run_loop."""

    def __init__(self, ctx: TaskContext) -> None:
        self._ctx = ctx

    def run(self, stop_event: threading.Event) -> None:
        del stop_event
        self._ctx.engine._run_loop()

    def on_config_changed(self, cfg: Any) -> None:
        del cfg
        return None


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

    def create_task(self, ctx: TaskContext) -> _EngineLoopAdapter:
        return _EngineLoopAdapter(ctx)

    def build_panel(self, parent: Any, ctx: PanelContext) -> _PlaceholderPanel:
        del ctx
        return _PlaceholderPanel(parent)


FEATURE = SwitchHitFeature()
