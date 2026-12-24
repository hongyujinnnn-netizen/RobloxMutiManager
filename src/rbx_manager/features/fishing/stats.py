"""Fishing stats models and capped catch-history helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import Any

MAX_FISHING_HISTORY = 500


def _safe_int(value: Any, default: int = 0, *, minimum: int = 0) -> int:
    try:
        out = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(minimum, out)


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


def merge_history(
    existing: list[CatchRecord],
    raw_entries: list[Any],
    *,
    limit: int = MAX_FISHING_HISTORY,
) -> list[CatchRecord]:
    """Merge incoming history records while preserving original full `ts` values."""
    trimmed = list(raw_entries[-limit:])
    old_by_tuple: dict[tuple[str, str, int], list[CatchRecord]] = {}
    for old_rec in existing:
        old_by_tuple.setdefault(old_rec.to_tuple(), []).append(old_rec)

    parsed_hist: list[CatchRecord] = []
    for entry in trimmed:
        rec = CatchRecord.from_raw(entry)
        if rec is None:
            continue
        bucket = old_by_tuple.get(rec.to_tuple())
        if bucket:
            parsed_hist.append(bucket.pop(0))
        else:
            parsed_hist.append(rec)
    return parsed_hist[-limit:]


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
