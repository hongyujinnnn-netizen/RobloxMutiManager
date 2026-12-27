"""Central feature registry — the only on/off switch for game features."""

from __future__ import annotations

from typing import Any

from rbx_manager.farm.base import FarmFeature
from .auto_mine import FEATURE as AUTO_MINE
from .fishing import FEATURE as FISHING
from .switch_hit import FEATURE as SWITCH_HIT
from .treadmill import FEATURE as TREADMILL

FEATURES: list[FarmFeature] = [TREADMILL, SWITCH_HIT, FISHING, AUTO_MINE]
FEATURES_BY_ID: dict[str, FarmFeature] = {f.id: f for f in FEATURES}
DEFAULT_FEATURE_ID: str = TREADMILL.id


def _normalize_id(feature_id: Any) -> str:
    return str(getattr(feature_id, "value", feature_id) or "").strip().lower()


def get_features() -> list[FarmFeature]:
    """Return the currently enabled features from the live FEATURES list."""
    return list(FEATURES)


def get_default_feature() -> FarmFeature:
    """Return the default feature from the live FEATURES list."""
    for feat in FEATURES:
        if feat.id == DEFAULT_FEATURE_ID:
            return feat
    return FEATURES[0]


def get_feature(feature_id: Any) -> FarmFeature | None:
    """Look up an enabled feature by ID (accepts enum or string)."""
    key = _normalize_id(feature_id)
    for feat in FEATURES:
        if feat.id == key:
            return feat
    return None


def resolve_feature(feature_id: Any) -> tuple[FarmFeature, bool]:
    """Return (feature, fell_back) for an ID, falling back to the default feature."""
    found = get_feature(feature_id)
    if found is not None:
        return found, False
    return get_default_feature(), True


def get_feature_by_label(label: str) -> FarmFeature | None:
    """Look up an enabled feature by its display label."""
    target = str(label or "").strip()
    for feat in FEATURES:
        if feat.label == target:
            return feat
    return None
