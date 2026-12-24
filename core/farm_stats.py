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
MAX_FISHING_HISTORY = 500
VALID_TASK_KEYS = ("switch_hit", "fishing")
_RESERVED_TOP_KEYS = frozenset({"version", "updated_at", "switch_hit", "fishing", "features"})


def _safe_int(value: Any, default: int = 0, *, minimum: int = 0) -> int:
    try:
        out = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(minimum, out)


def _safe_float(value: Any, default: float = 0.0, *, minimum: float = 0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    if out != out:  # NaN guard
        return default
    return max(minimum, out)


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _normalize_task_key(task: Any) -> str:
    raw = str(getattr(task, "value", task) or "").strip().lower()
    return raw or "switch_hit"


@dataclass
class CatchRecord:
    ts: str = ""
    time: str = ""
    item: str = ""
    qty: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "ts": self.ts,
            "time": self.time,
            "item": self.item,
            "qty": max(0, int(self.qty)),
        }

    def to_tuple(self) -> tuple[str, str, int]:
        return (self.time or self.ts, self.item, max(0, int(self.qty)))

    @classmethod
    def from_raw(cls, raw: Any) -> CatchRecord | None:
        if isinstance(raw, CatchRecord):
            if not raw.item:
                return None
            return cls(ts=raw.ts, time=raw.time, item=raw.item, qty=max(0, int(raw.qty)))
        if isinstance(raw, dict):
            item = str(raw.get("item") or raw.get("name") or "").strip()
            if not item:
                return None
            ts_val = str(raw.get("ts") or "").strip()
            time_val = str(raw.get("time") or "").strip()
            if not time_val and ts_val:
                time_val = ts_val[-8:] if len(ts_val) >= 8 else ts_val
            if not ts_val and time_val:
                ts_val = time_val
            qty = _safe_int(raw.get("qty", 0), 0)
            return cls(ts=ts_val, time=time_val, item=item, qty=qty)
        if isinstance(raw, (list, tuple)) and len(raw) >= 3:
            time_val = str(raw[0] or "").strip()
            item = str(raw[1] or "").strip()
            if not item:
                return None
            qty = _safe_int(raw[2], 0)
            ts_val = time_val
            if len(time_val) == 8 and ":" in time_val:
                ts_val = f"{time.strftime('%Y-%m-%d')} {time_val}"
            return cls(ts=ts_val, time=time_val, item=item, qty=qty)
        return None


@dataclass
class SwitchHitStats:
    runtime_sec: int = 0
    swings: int = 0
    loops: int = 0
    last_hits_per_sec: float = 0.0
    kills: int = 0
    ttk_sum_sec: float = 0.0
    ttk_count: int = 0
    last_state: str = "Idle"

    @property
    def avg_ttk(self) -> float:
        if self.ttk_count <= 0:
            return 0.0
        return self.ttk_sum_sec / float(self.ttk_count)

    def to_dict(self) -> dict[str, Any]:
        return {
            "runtime_sec": max(0, int(self.runtime_sec)),
            "swings": max(0, int(self.swings)),
            "loops": max(0, int(self.loops)),
            "last_hits_per_sec": round(max(0.0, float(self.last_hits_per_sec)), 2),
            "kills": max(0, int(self.kills)),
            "ttk_sum_sec": round(max(0.0, float(self.ttk_sum_sec)), 3),
            "ttk_count": max(0, int(self.ttk_count)),
            "last_state": str(self.last_state or "Idle"),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> SwitchHitStats:
        if not isinstance(raw, dict):
            return cls()
        kills = _safe_int(raw.get("kills", 0))
        ttk_count = _safe_int(raw.get("ttk_count", 0))
        ttk_sum = _safe_float(raw.get("ttk_sum_sec", 0.0))
        # Fallback if an older/hand-edited JSON only set avg_ttk_sec + kills
        if ttk_count == 0 and kills > 0 and "avg_ttk_sec" in raw:
            avg_v = _safe_float(raw.get("avg_ttk_sec", 0.0))
            if avg_v > 0.0:
                ttk_count = kills
                ttk_sum = avg_v * kills
        return cls(
            runtime_sec=_safe_int(raw.get("runtime_sec", 0)),
            swings=_safe_int(raw.get("swings", 0)),
            loops=_safe_int(raw.get("loops", 0)),
            last_hits_per_sec=_safe_float(raw.get("last_hits_per_sec", 0.0)),
            kills=kills,
            ttk_sum_sec=ttk_sum,
            ttk_count=ttk_count,
            last_state=str(raw.get("last_state") or "Idle"),
        )


@dataclass
class FishingStats:
    runtime_sec: int = 0
    casts: int = 0
    catches: int = 0
    last_item: str = ""
    last_stop_reason: str = ""
    items_total: dict[str, int] = field(default_factory=dict)
    history: list[CatchRecord] = field(default_factory=list)
    last_state: str = "Idle"

    def history_tuples(self) -> list[tuple[str, str, int]]:
        return [rec.to_tuple() for rec in self.history]

    def to_dict(self) -> dict[str, Any]:
        return {
            "runtime_sec": max(0, int(self.runtime_sec)),
            "casts": max(0, int(self.casts)),
            "catches": max(0, int(self.catches)),
            "last_item": str(self.last_item or ""),
            "last_stop_reason": str(self.last_stop_reason or ""),
            "items_total": {
                str(k): max(0, int(v))
                for k, v in self.items_total.items()
                if str(k).strip()
            },
            "history": [rec.to_dict() for rec in self.history[-MAX_FISHING_HISTORY:]],
            "last_state": str(self.last_state or "Idle"),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> FishingStats:
        if not isinstance(raw, dict):
            return cls()
        items_total: dict[str, int] = {}
        raw_items = raw.get("items_total")
        if isinstance(raw_items, dict):
            for k, v in raw_items.items():
                name = str(k or "").strip()
                if name:
                    items_total[name] = _safe_int(v, 0)

        history: list[CatchRecord] = []
        raw_hist = raw.get("history")
        if isinstance(raw_hist, list):
            for entry in raw_hist[-MAX_FISHING_HISTORY:]:
                rec = CatchRecord.from_raw(entry)
                if rec is not None:
                    history.append(rec)

        return cls(
            runtime_sec=_safe_int(raw.get("runtime_sec", 0)),
            casts=_safe_int(raw.get("casts", 0)),
            catches=_safe_int(raw.get("catches", 0)),
            last_item=str(raw.get("last_item") or ""),
            last_stop_reason=str(raw.get("last_stop_reason") or ""),
            items_total=items_total,
            history=history,
            last_state=str(raw.get("last_state") or "Idle"),
        )


@dataclass
class FarmStatsData:
    version: int = STATS_SCHEMA_VERSION
    updated_at: str = ""
    switch_hit: SwitchHitStats = field(default_factory=SwitchHitStats)
    fishing: FishingStats = field(default_factory=FishingStats)
    feature_sections: dict[str, dict[str, Any]] = field(default_factory=dict)

    def runtime_for(self, task: Any) -> int:
        key = _normalize_task_key(task)
        if key == "fishing":
            return self.fishing.runtime_sec
        if key == "switch_hit":
            return self.switch_hit.runtime_sec
        sec = self.feature_sections.get(key)
        return _safe_int(sec.get("runtime_sec", 0), 0) if isinstance(sec, dict) else 0

    def last_state_for(self, task: Any) -> str:
        key = _normalize_task_key(task)
        if key == "fishing":
            return self.fishing.last_state or "Idle"
        if key == "switch_hit":
            return self.switch_hit.last_state or "Idle"
        sec = self.feature_sections.get(key)
        return str(sec.get("last_state") or "Idle") if isinstance(sec, dict) else "Idle"

    def feature_section(self, feature_id: str) -> dict[str, Any]:
        key = str(getattr(feature_id, "value", feature_id) or "").strip().lower()
        if key == "switch_hit":
            return self.switch_hit.to_dict()
        if key == "fishing":
            return self.fishing.to_dict()
        sec = self.feature_sections.get(key)
        return dict(sec) if isinstance(sec, dict) else {}

    def clone(self) -> FarmStatsData:
        return FarmStatsData.from_dict(self.to_dict())

    def to_dict(self) -> dict[str, Any]:
        sh_dict = self.switch_hit.to_dict()
        fi_dict = self.fishing.to_dict()
        features: dict[str, Any] = {
            str(k): dict(v) for k, v in self.feature_sections.items() if isinstance(v, dict)
        }
        features["switch_hit"] = sh_dict
        features["fishing"] = fi_dict
        return {
            "version": STATS_SCHEMA_VERSION,
            "updated_at": self.updated_at or _now_iso(),
            "switch_hit": sh_dict,
            "fishing": fi_dict,
            "features": features,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> FarmStatsData:
        if not isinstance(raw, dict):
            return cls()
        raw_features = raw.get("features") if isinstance(raw.get("features"), dict) else {}

        def _legacy_sh() -> dict[str, Any]:
            out: dict[str, Any] = {}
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
                        out[dst] = raw[s]
                        break
            return out

        def _legacy_fi() -> dict[str, Any]:
            out: dict[str, Any] = {}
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
                        out[dst] = raw[s]
                        break
            return out

        def _pick_section(fid: str, legacy_fn) -> dict[str, Any]:
            direct = raw.get(fid)
            if isinstance(direct, dict):
                return direct
            nested = raw_features.get(fid)
            if isinstance(nested, dict):
                return nested
            return legacy_fn()

        feature_sections: dict[str, dict[str, Any]] = {}
        # Load any legacy top-level dict section for non-typed features
        for k, v in raw.items():
            key = str(k or "").strip().lower()
            if key and key not in _RESERVED_TOP_KEYS and isinstance(v, dict):
                feature_sections[key] = dict(v)
        # Overlay nested "features" dict sections (takes precedence over legacy top-level)
        for k, v in raw_features.items():
            key = str(k or "").strip().lower()
            if key and key not in VALID_TASK_KEYS and isinstance(v, dict):
                feature_sections[key] = dict(v)
        # Legacy flat-key migration compatibility
        if "ores_mined" in raw and "auto_mine" not in feature_sections:
            feature_sections["auto_mine"] = {"ores_mined": _safe_int(raw["ores_mined"], 0)}

        return cls(
            version=STATS_SCHEMA_VERSION,
            updated_at=str(raw.get("updated_at") or ""),
            switch_hit=SwitchHitStats.from_dict(_pick_section("switch_hit", _legacy_sh)),
            fishing=FishingStats.from_dict(_pick_section("fishing", _legacy_fi)),
            feature_sections=feature_sections,
        )


class FarmStatsStore:
    """Thread-safe JSON persistence manager for Farm Live Status."""

    def __init__(self, path: Path | None = None) -> None:
        self._path: Path = Path(path) if path is not None else get_farm_stats_path()
        self._lock = threading.RLock()
        self._data: FarmStatsData = FarmStatsData()
        self._last_disk_sig: tuple[int, int] | None = None
        self._runtime_frac: dict[str, float] = {k: 0.0 for k in VALID_TASK_KEYS}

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
                if key == "fishing":
                    self._data.fishing.runtime_sec += whole
                elif key == "switch_hit":
                    self._data.switch_hit.runtime_sec += whole
                else:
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

        Returns True when a milestone changed (catch, kill, feature stat, stop reason)
        so callers know to flush to disk immediately.
        """
        task_key = _normalize_task_key(getattr(st, "task_mode", "switch_hit"))
        state_label = str(getattr(st, "state_label", "") or "").strip() or "Idle"
        milestone = False

        with self._lock:
            if runtime_delta_sec > 0.0:
                self.add_runtime(task_key, runtime_delta_sec, persist=False)

            # Generic feature sections never overwrite legacy typed task sections
            if task_key not in VALID_TASK_KEYS:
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
                sec["last_state"] = state_label
                if persist or milestone:
                    self.save()
                return milestone

            # Switch Hit counters
            sh = self._data.switch_hit
            new_swings = _safe_int(getattr(st, "total_swings", sh.swings), sh.swings)
            new_loops = _safe_int(getattr(st, "total_loops", sh.loops), sh.loops)
            new_kills = _safe_int(getattr(st, "kills", sh.kills), sh.kills)
            new_hps = _safe_float(getattr(st, "hits_per_sec", 0.0), 0.0)
            new_ttk_sum = _safe_float(getattr(st, "ttk_sum_sec", sh.ttk_sum_sec), sh.ttk_sum_sec)
            new_ttk_cnt = _safe_int(getattr(st, "ttk_count", sh.ttk_count), sh.ttk_count)
            # Fallback if only avg_ttk is provided on custom/mock status objects
            if new_ttk_cnt == 0 and new_kills > 0:
                avg_ttk = _safe_float(getattr(st, "avg_ttk", 0.0), 0.0)
                if avg_ttk > 0.0:
                    new_ttk_cnt = new_kills
                    new_ttk_sum = avg_ttk * new_kills

            if new_kills != sh.kills:
                milestone = True
            sh.swings = new_swings
            sh.loops = new_loops
            if new_hps > 0.0:
                sh.last_hits_per_sec = new_hps
            sh.kills = new_kills
            sh.ttk_sum_sec = new_ttk_sum
            sh.ttk_count = new_ttk_cnt
            if task_key == "switch_hit":
                sh.last_state = state_label

            # Fishing counters
            fi = self._data.fishing
            new_casts = _safe_int(getattr(st, "fishing_loops", fi.casts), fi.casts)
            new_catches = _safe_int(getattr(st, "fishing_catches", fi.catches), fi.catches)
            new_last_item = str(getattr(st, "fishing_last_item", "") or "")
            new_stop_reason = str(getattr(st, "fishing_stop_reason", "") or "")

            if new_catches != fi.catches:
                milestone = True
            if new_stop_reason and new_stop_reason != fi.last_stop_reason:
                milestone = True

            fi.casts = new_casts
            fi.catches = new_catches
            if new_last_item:
                fi.last_item = new_last_item
            fi.last_stop_reason = new_stop_reason

            raw_items = getattr(st, "fishing_items", None)
            if isinstance(raw_items, dict):
                fi.items_total = {
                    str(k).strip(): _safe_int(v, 0)
                    for k, v in raw_items.items()
                    if str(k).strip()
                }

            raw_hist = getattr(st, "fishing_item_history", None)
            if isinstance(raw_hist, (list, tuple)):
                trimmed = list(raw_hist[-MAX_FISHING_HISTORY:])
                old_by_tuple: dict[tuple[str, str, int], list[CatchRecord]] = {}
                for old_rec in fi.history:
                    old_by_tuple.setdefault(old_rec.to_tuple(), []).append(old_rec)

                parsed_hist: list[CatchRecord] = []
                for entry in trimmed:
                    rec = CatchRecord.from_raw(entry)
                    if rec is None:
                        continue
                    bucket = old_by_tuple.get(rec.to_tuple())
                    if bucket:
                        # Preserve original full timestamp for already-saved records
                        parsed_hist.append(bucket.pop(0))
                    else:
                        parsed_hist.append(rec)

                old_sig = [r.to_tuple() for r in fi.history]
                new_sig = [r.to_tuple() for r in parsed_hist]
                if new_sig != old_sig:
                    milestone = True
                fi.history = parsed_hist

            if task_key == "fishing":
                fi.last_state = state_label

            if persist or milestone:
                self.save()

            return milestone

    def reset_task(self, task: Any) -> FarmStatsData:
        """Reset stats for a single task and persist immediately to JSON."""
        key = _normalize_task_key(task)
        with self._lock:
            self._runtime_frac[key] = 0.0
            if key == "fishing":
                self._data.fishing = FishingStats()
            elif key == "switch_hit":
                self._data.switch_hit = SwitchHitStats()
            else:
                self._data.feature_sections[key] = {"runtime_sec": 0, "last_state": "Idle"}
            self.save()
            return self._data.clone()

    def reset_all(self) -> FarmStatsData:
        """Reset all tasks and persist immediately to JSON."""
        with self._lock:
            self._runtime_frac = {k: 0.0 for k in VALID_TASK_KEYS}
            self._data = FarmStatsData()
            self.save()
            return self._data.clone()
