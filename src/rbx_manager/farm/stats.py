"""JSON persistence store for Farm Live Status & cumulative stats.

Stores per-feature stats in `<app_dir>/data/farm_stats.json` using atomic
temp-file writes so crashes or unexpected exits never corrupt saved data.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import threading
import time
from typing import Any

from rbx_manager.storage.paths import get_farm_stats_path

STATS_SCHEMA_VERSION = 1
_RESERVED_TOP_KEYS = frozenset({"version", "updated_at", "features"})


def _safe_int(value: Any, default: int = 0, *, minimum: int = 0) -> int:
    try:
        out = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(minimum, out)


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _normalize_task_key(task: Any) -> str:
    raw = str(getattr(task, "value", task) or "").strip().lower()
    return raw or "switch_hit"


@dataclass
class FarmStatsData:
    version: int = STATS_SCHEMA_VERSION
    updated_at: str = ""
    feature_sections: dict[str, dict[str, Any]] = field(default_factory=dict)

    def runtime_for(self, task: Any) -> int:
        key = _normalize_task_key(task)
        sec = self.feature_sections.get(key)
        return _safe_int(sec.get("runtime_sec", 0), 0) if isinstance(sec, dict) else 0

    def last_state_for(self, task: Any) -> str:
        key = _normalize_task_key(task)
        sec = self.feature_sections.get(key)
        return str(sec.get("last_state") or "Idle") if isinstance(sec, dict) else "Idle"

    def feature_section(self, feature_id: str) -> dict[str, Any]:
        key = str(getattr(feature_id, "value", feature_id) or "").strip().lower()
        sec = self.feature_sections.get(key)
        return dict(sec) if isinstance(sec, dict) else {}

    def clone(self) -> FarmStatsData:
        return FarmStatsData.from_dict(self.to_dict())

    def to_dict(self) -> dict[str, Any]:
        features: dict[str, Any] = {
            str(k): dict(v) for k, v in self.feature_sections.items() if isinstance(v, dict)
        }
        return {
            "version": STATS_SCHEMA_VERSION,
            "updated_at": self.updated_at or _now_iso(),
            "features": features,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> FarmStatsData:
        if not isinstance(raw, dict):
            return cls()
        raw_features = raw.get("features") if isinstance(raw.get("features"), dict) else {}

        feature_sections: dict[str, dict[str, Any]] = {}
        # Load any legacy top-level dict section (e.g. switch_hit, fishing, auto_mine)
        for k, v in raw.items():
            key = str(k or "").strip().lower()
            if key and key not in _RESERVED_TOP_KEYS and isinstance(v, dict):
                feature_sections[key] = dict(v)
        # Overlay nested "features" dict sections (takes precedence over legacy top-level)
        for k, v in raw_features.items():
            key = str(k or "").strip().lower()
            if key and isinstance(v, dict):
                feature_sections[key] = dict(v)

        # Legacy flat-key migration compatibility
        if "switch_hit" not in feature_sections:
            sh_legacy: dict[str, Any] = {}
            for dst, srcs in (
                ("swings", ("swings", "total_swings")),
                ("loops", ("loops", "total_loops")),
                ("last_hits_per_sec", ("last_hits_per_sec", "hits_per_sec")),
                ("kills", ("kills",)),
                ("ttk_sum_sec", ("ttk_sum_sec",)),
                ("ttk_count", ("ttk_count",)),
                ("avg_ttk_sec", ("avg_ttk_sec", "avg_ttk")),
            ):
                for s in srcs:
                    if s in raw:
                        sh_legacy[dst] = raw[s]
                        break
            if sh_legacy:
                feature_sections["switch_hit"] = sh_legacy
        if "ores_mined" in raw and "auto_mine" not in feature_sections:
            feature_sections["auto_mine"] = {"ores_mined": _safe_int(raw["ores_mined"], 0)}
        if "fishing" not in feature_sections:
            fi_legacy: dict[str, Any] = {}
            for dst, srcs in (
                ("casts", ("casts", "fishing_loops")),
                ("catches", ("catches", "fishing_catches")),
                ("last_item", ("last_item", "fishing_last_item")),
                ("last_stop_reason", ("last_stop_reason", "fishing_stop_reason")),
                ("items_total", ("items_total", "fishing_items")),
                ("history", ("history", "fishing_item_history")),
            ):
                for s in srcs:
                    if s in raw:
                        fi_legacy[dst] = raw[s]
                        break
            if fi_legacy:
                feature_sections["fishing"] = fi_legacy

        return cls(
            version=STATS_SCHEMA_VERSION,
            updated_at=str(raw.get("updated_at") or ""),
            feature_sections=feature_sections,
        )


class FarmStatsStore:
    """Thread-safe JSON persistence manager for Farm Live Status."""

    def __init__(self, path: Path | None = None) -> None:
        self._path: Path = Path(path) if path is not None else get_farm_stats_path()
        self._lock = threading.RLock()
        self._data: FarmStatsData = FarmStatsData()
        self._last_disk_sig: tuple[int, int] | None = None
        self._runtime_frac: dict[str, float] = {}

    @property
    def path(self) -> Path:
        return self._path

    def _stat_signature(self) -> tuple[int, int] | None:
        try:
            st = self._path.stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def load(self) -> FarmStatsData:
        """Read stats from JSON on disk. Corrupt files are backed up cleanly."""
        with self._lock:
            if not self._path.is_file():
                self._data = FarmStatsData()
                self._last_disk_sig = None
                return self._data.clone()

            try:
                raw_text = self._path.read_text(encoding="utf-8")
                parsed = json.loads(raw_text)
                if not isinstance(parsed, dict):
                    raise ValueError("Farm stats root JSON is not an object.")
                self._data = FarmStatsData.from_dict(parsed)
                self._last_disk_sig = self._stat_signature()
            except Exception:
                # Preserve corrupt file for inspection and recover to clean defaults
                try:
                    bak = self._path.with_suffix(self._path.suffix + ".bak")
                    os.replace(self._path, bak)
                except OSError:
                    pass
                self._data = FarmStatsData()
                self._last_disk_sig = None
                self.save()

            return self._data.clone()

    def reload_if_changed(self) -> bool:
        """Reload from disk if `farm_stats.json` changed externally."""
        with self._lock:
            sig = self._stat_signature()
            if sig is None:
                if self._last_disk_sig is not None:
                    self._data = FarmStatsData()
                    self._last_disk_sig = None
                    return True
                return False
            if sig != self._last_disk_sig:
                self.load()
                return True
            return False

    def save(self) -> Path:
        """Atomically write current stats to `farm_stats.json`."""
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._data.updated_at = _now_iso()
            payload = json.dumps(self._data.to_dict(), indent=2, ensure_ascii=False)
            tmp_path = self._path.with_suffix(self._path.suffix + ".tmp")
            tmp_path.write_text(payload, encoding="utf-8")
            os.replace(tmp_path, self._path)
            self._last_disk_sig = self._stat_signature()
            return self._path

    def snapshot(self, *, reload_from_disk: bool = False) -> FarmStatsData:
        """Return a thread-safe copy of the persisted stats."""
        with self._lock:
            if reload_from_disk:
                self.reload_if_changed()
            return self._data.clone()

    def runtime_exact(self, task: Any) -> float:
        """Return cumulative runtime including sub-second fraction for smooth UI ticking."""
        key = _normalize_task_key(task)
        with self._lock:
            return float(self._data.runtime_for(key)) + float(self._runtime_frac.get(key, 0.0))

    def add_runtime(self, task: Any, delta_sec: float, *, persist: bool = False) -> int:
        """Accumulate elapsed seconds into a task's cumulative `runtime_sec`."""
        key = _normalize_task_key(task)
        add_s = max(0.0, float(delta_sec))
        with self._lock:
            total = self._runtime_frac.get(key, 0.0) + add_s
            whole = int(total)
            self._runtime_frac[key] = total - whole
            if whole > 0:
                sec = self._data.feature_sections.setdefault(
                    key, {"runtime_sec": 0, "last_state": "Idle"}
                )
                sec["runtime_sec"] = _safe_int(sec.get("runtime_sec", 0), 0) + whole
            if persist:
                self.save()
            return self._data.runtime_for(key)

    def sync_from_engine_status(
        self,
        st: Any,
        *,
        runtime_delta_sec: float = 0.0,
        persist: bool = False,
    ) -> bool:
        """Merge an `EngineStatus` update into the JSON model.

        Returns True when a milestone changed so callers know to flush to disk immediately.
        """
        task_key = _normalize_task_key(getattr(st, "task_mode", "switch_hit"))
        state_label = str(getattr(st, "state_label", "") or "").strip() or "Idle"
        milestone = False

        with self._lock:
            if runtime_delta_sec > 0.0:
                self.add_runtime(task_key, runtime_delta_sec, persist=False)

            sec = self._data.feature_sections.setdefault(
                task_key, {"runtime_sec": 0, "last_state": "Idle"}
            )
            raw_fstats = getattr(st, "feature_stats", None)
            if isinstance(raw_fstats, dict):
                for k, v in raw_fstats.items():
                    if k in ("runtime_sec", "last_state"):
                        continue
                    if sec.get(k) != v:
                        milestone = True
                    sec[k] = v
            explicit_milestone = getattr(st, "stats_milestone", None)
            if isinstance(explicit_milestone, bool):
                milestone = explicit_milestone
            sec["last_state"] = state_label
            if persist or milestone:
                self.save()
            return milestone

    def reset_task(self, task: Any) -> FarmStatsData:
        """Reset stats for a single task and persist immediately to JSON."""
        key = _normalize_task_key(task)
        with self._lock:
            self._runtime_frac[key] = 0.0
            self._data.feature_sections[key] = {"runtime_sec": 0, "last_state": "Idle"}
            self.save()
            return self._data.clone()

    def reset_all(self) -> FarmStatsData:
        """Reset all tasks and persist immediately to JSON."""
        with self._lock:
            self._runtime_frac.clear()
            self._data = FarmStatsData()
            self.save()
            return self._data.clone()
