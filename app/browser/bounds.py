"""A control's rectangle [left, top, right, bottom] - the one helper for its middle.

Four browser modules each carried this function word for word (survey, 2026-11-11)."""
from __future__ import annotations


def center(bounds):
    """The point to click: the middle of a real rectangle, else None."""
    if isinstance(bounds, (list, tuple)) and len(bounds) == 4 and bounds[2] > bounds[0] and bounds[3] > bounds[1]:
        return [int((bounds[0] + bounds[2]) / 2), int((bounds[1] + bounds[3]) / 2)]
    return None
