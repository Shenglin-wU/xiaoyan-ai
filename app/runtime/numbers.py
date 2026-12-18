"""Two small readings of measured numbers - the one copy (the task metrics and the voice
latency metrics each carried both, word for word; survey 2026-11-11)."""
from __future__ import annotations

import math
from typing import Any


def non_negative(value: Any) -> float | None:
    """A finite number that is not below zero, to three places; anything else is None."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return round(number, 3)


def percentile(values: list[float], fraction: float) -> float | None:
    """The value at this share of the sorted list (nearest rank), to one place."""
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(len(ordered) * fraction) - 1))
    return round(ordered[index], 1)
