"""Landmark detection package and registered seasonal landmark packs."""

from __future__ import annotations

from .base import Landmark, LandmarkDetector, NoGoMemory
from . import xmas_event

xmas_event.register(LandmarkDetector)

__all__ = ["Landmark", "LandmarkDetector", "NoGoMemory"]
