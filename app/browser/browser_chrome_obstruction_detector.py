"""Browser-chrome obstruction detector (通用 Web Agent §三) — the entry the obstruction
loop calls to find a BROWSER-LEVEL prompt (vs an in-page popup). Thin facade over
browser_prompt_classifier + browser_permission_handler so callers have one function.
"""

from __future__ import annotations

from typing import Any

from app.browser import browser_permission_handler as bph


def detect(elements: list[dict], *, task_needs_location: bool = False,
           task_is_download: bool = False) -> dict[str, Any]:
    """Return {present, scope, obstruction_type, safe_action, requires_user_attention,
    action_button, action_taken}."""
    h = bph.handle(elements, task_needs_location=task_needs_location,
                   task_is_download=task_is_download)
    if not h["detected"]:
        return {"present": False}
    return {"present": True, "scope": "browser_chrome",
            "obstruction_type": h["obstruction_type"], "safe_action": h["safe_action"],
            "requires_user_attention": h["requires_user_attention"],
            "action_button": h["action_button"], "action_taken": h["action_taken"]}
