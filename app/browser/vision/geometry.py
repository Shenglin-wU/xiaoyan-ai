"""Single source for capture-geometry coordinate mapping (S3).

Both the style read path (style._to_screen_point) and the runtime visual-click path
(runtime_router._screen_point) map a vision-chosen point — in a captured-window image —
to absolute screen coords using the SAME capture-geometry shape {origin, size,
image_size}. Before S3 each had its own copy of the extract-and-map logic; this is now
the ONE place it lives, so the two call sites can't drift apart (IP-5).

Pass-by-value: the caller supplies the geometry snapshot; this module holds NO global
state. Identity mapping when geometry is absent (whole-screen / tests).
"""

from __future__ import annotations

from typing import Any, Optional

from app.desktop import screen_coordinate_mapper as _mapper


def _args(capture: Optional[dict]) -> dict:
    cap = capture or {}
    return {
        "capture_origin": tuple(cap.get("origin", (0, 0))),
        "capture_size": tuple(cap["size"]) if cap.get("size") else None,
        "image_size": tuple(cap["image_size"]) if cap.get("image_size") else None,
    }


def map_point(pt, capture: Optional[dict]) -> Optional[tuple]:
    """A point [x, y] in the captured image -> absolute screen coords (None if no point)."""
    if not pt or len(pt) < 2:
        return None
    return _mapper.map_point(pt[0], pt[1], **_args(capture))


def target_to_screen(target: dict[str, Any], capture: Optional[dict]) -> Optional[tuple]:
    """A vision target's bounds center -> absolute screen coords."""
    return _mapper.target_to_screen(target, **_args(capture))
