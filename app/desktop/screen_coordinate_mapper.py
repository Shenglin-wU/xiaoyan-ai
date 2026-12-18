"""Screen coordinate mapper (開發指令 §八).

A Vision model returns target bounds in the coordinate space of the IMAGE it was
given (a window/region capture). To click correctly we must convert those image
pixels back to absolute SCREEN coordinates, accounting for: which region was
captured (its screen origin), any DPI scale difference between the capture and the
desktop, and the window's position. Pure + offline-testable.
"""

from __future__ import annotations

from typing import Any, Optional


def map_point(img_x: float, img_y: float, *, capture_origin: tuple = (0, 0),
              capture_size: Optional[tuple] = None, image_size: Optional[tuple] = None) -> tuple[int, int]:
    """Map an (img_x, img_y) pixel in the captured image to an absolute screen point.

    capture_origin : (left, top) screen coords of the captured region's top-left.
    capture_size   : (w, h) of the captured region in SCREEN pixels.
    image_size     : (w, h) of the produced image in pixels (may differ if scaled).
    """
    ox, oy = capture_origin
    sx = sy = 1.0
    if capture_size and image_size and image_size[0] and image_size[1]:
        sx = capture_size[0] / image_size[0]
        sy = capture_size[1] / image_size[1]
    return int(round(ox + img_x * sx)), int(round(oy + img_y * sy))


def bounds_center(bounds: list) -> Optional[tuple]:
    if not (isinstance(bounds, list) and len(bounds) == 4):
        return None
    x1, y1, x2, y2 = bounds
    return ((x1 + x2) / 2.0, (y1 + y2) / 2.0)


def target_to_screen(target: dict[str, Any], *, capture_origin: tuple = (0, 0),
                     capture_size: Optional[tuple] = None,
                     image_size: Optional[tuple] = None) -> Optional[tuple]:
    """Center of a Vision target's bounds, mapped to absolute screen coords."""
    c = bounds_center(target.get("bounds")) or target.get("center")
    if not c:
        return None
    return map_point(c[0], c[1], capture_origin=capture_origin,
                     capture_size=capture_size, image_size=image_size)
