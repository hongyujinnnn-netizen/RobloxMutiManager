"""Auto Mine feature registration (Phase 2 adapter)."""

from __future__ import annotations

import threading
from typing import Any

from core.models import AutoMineConfig
from rbx_manager.farm.base import PanelContext, TaskContext


class _PlaceholderPanel:
    def __init__(self, frame: Any) -> None:
        self.frame = frame

    def sync_from_config(self) -> None:
        return None


class _EngineLoopAdapter:
    """Transitional adapter calling the existing FarmEngine._run_mine_loop."""

    def __init__(self, ctx: TaskContext) -> None:
        self._ctx = ctx

    def run(self, stop_event: threading.Event) -> None:
        del stop_event
        self._ctx.engine._run_mine_loop()

    def on_config_changed(self, cfg: Any) -> None:
        del cfg
        return None


class AutoMineFeature:
    id: str = "auto_mine"
    label: str = "Auto Mine"
    config_cls: type = AutoMineConfig
    stats_keys: tuple[str, ...] = (
        "runtime_sec",
        "ores_mined",
        "last_state",
    )
    thread_name: str = "AutoMineWorker"

    def create_task(self, ctx: TaskContext) -> _EngineLoopAdapter:
        return _EngineLoopAdapter(ctx)

    def build_panel(self, parent: Any, ctx: PanelContext) -> _PlaceholderPanel:
        del ctx
        return _PlaceholderPanel(parent)


FEATURE = AutoMineFeature()
