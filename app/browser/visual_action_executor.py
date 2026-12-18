"""Visual action executor (開發指令 §八) — click a Vision-located target by mapping
its image bounds to absolute, DPI-correct SCREEN coordinates and issuing a real
mouse click, then leaving it to the caller to re-observe + verify.
"""

from __future__ import annotations

from typing import Any

from app.desktop import input_controller, screen_coordinate_mapper as mapper


def click_target(target: dict[str, Any], capture: dict[str, Any]) -> dict[str, Any]:
    """Map a Vision target -> screen point (accounting for capture origin/scale) ->
    click. capture: {origin, size, image_size}."""
    pt = mapper.target_to_screen(
        target, capture_origin=tuple(capture.get("origin", (0, 0))),
        capture_size=tuple(capture["size"]) if capture.get("size") else None,
        image_size=tuple(capture["image_size"]) if capture.get("image_size") else None)
    if not pt:
        return {"success": False, "reason": "no_click_point"}
    r = input_controller.click_screen(pt[0], pt[1], expect_window=capture.get("handle"))
    return {"success": bool(r.get("success")), "screen_point": pt,
            "clicked_target": target.get("id"), "label": target.get("label", ""),
            "reason": r.get("reason", "")}
