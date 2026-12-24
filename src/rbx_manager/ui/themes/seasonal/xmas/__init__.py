"""Seasonal Christmas ("Holiday") theme plugin package."""

from __future__ import annotations

from .tokens import *  # noqa: F401,F403
from .decorations import *  # noqa: F401,F403
from .apply import THEME, XmasTheme

__all__ = ["THEME", "XmasTheme"]
