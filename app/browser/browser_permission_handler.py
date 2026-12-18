"""Browser-level permission handler (通用 Web Agent §三) — decide and describe the safe
action for a Chrome/Edge permission bubble, then let the caller (web_task_entry) press
the button and resume the task. No coordinates; the button comes from the classifier.
"""

from __future__ import annotations

from typing import Any

from app.browser import browser_prompt_classifier as bpc

# obstruction_action_taken labels (§3.4).
BLOCK_NOTIFICATION = "block_notification"
DISMISS_BROWSER_PROMPT = "dismiss_browser_prompt"


def handle(elements: list[dict], *, task_needs_location: bool = False,
           task_is_download: bool = False) -> dict[str, Any]:
    """Return {detected, obstruction_type, safe_action, requires_user_attention,
    action_button, action_taken}. action_taken is the label to record once the caller
    presses action_button; None when the action needs the user."""
    c = bpc.classify(elements, task_needs_location=task_needs_location,
                     task_is_download=task_is_download)
    if not c["present"]:
        return {"detected": False, "obstruction_type": "", "safe_action": "",
                "requires_user_attention": False, "action_button": None, "action_taken": None}
    safe = c["safe_action"]
    auto = safe in (bpc.BLOCK, bpc.DISMISS, bpc.NOT_NOW) and c.get("action_button")
    if auto:
        taken = (BLOCK_NOTIFICATION if c["obstruction_type"] == bpc.NOTIFICATION
                 else DISMISS_BROWSER_PROMPT)
    else:
        taken = None
    return {"detected": True, "obstruction_type": c["obstruction_type"],
            "safe_action": safe, "requires_user_attention": c["requires_user_attention"],
            "action_button": c.get("action_button"), "action_taken": taken,
            "confidence": c["confidence"]}
