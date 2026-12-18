"""Operation visibility controller (開發指令 §7).

When 小言 operates a visible app (Chrome / 記事本 / 檔案總管 / …) the user should
SEE it — so the target window is brought to the front. But visibility must never
fight the interrupt channel: if the user has switched back to 小言 to type 「停」,
or a cancel is in flight, 小言 must NOT yank focus back. And the same app should
be fronted once, not flickered on every step.

Pure decision (`decide`) + a tiny per-task tracker (`should_bring`) for the
once-per-app rule. The actual window raise is done by desktop_bring_to_front /
browser_bring_to_front; this only decides WHETHER to do it now.
"""

from __future__ import annotations

import threading
from typing import Any, Optional

# Default on; user can turn it off in settings ("操作時自動顯示視窗").
SETTING_KEY = "auto_show_operations"

_LOCK = threading.Lock()
# task_id -> last app brought to the front (for the once-per-app rule).
_LAST_FRONTED: dict[str, str] = {}


def decide(app_name: str, *, last_fronted_app: Optional[str] = None,
           user_focus_on_assistant: bool = False, cancelling: bool = False,
           setting_enabled: bool = True) -> dict[str, Any]:
    """Return {bring, reason}. The order encodes the priority: an interrupt /
    user-focus ALWAYS wins over visibility (§7: 不得搶走中斷控制權)."""
    if not setting_enabled:
        return {"bring": False, "reason": "disabled_by_setting"}
    if cancelling:
        return {"bring": False, "reason": "interrupt_in_progress"}
    if user_focus_on_assistant:
        return {"bring": False, "reason": "respect_user_focus"}
    if not app_name:
        return {"bring": False, "reason": "no_target_app"}
    if last_fronted_app and last_fronted_app == app_name:
        return {"bring": False, "reason": "already_fronted_this_app"}
    return {"bring": True, "reason": "bring_to_front"}


def should_bring(task_id: str, app_name: str, *, user_focus_on_assistant: bool = False,
                 cancelling: bool = False, setting_enabled: bool = True) -> dict[str, Any]:
    """Stateful wrapper: consults `decide` with the last-fronted app for this task,
    and records the new front so the same app is not re-fronted every step."""
    if task_id in ("", "_"):
        # No task running: there is no 「this task」 to front once per. Keyed on 「_」
        # the rule lasted for the life of the process, and a window fronted once was
        # never fronted again.
        return decide(app_name, user_focus_on_assistant=user_focus_on_assistant,
                      cancelling=cancelling, setting_enabled=setting_enabled)
    with _LOCK:
        last = _LAST_FRONTED.get(task_id)
    d = decide(app_name, last_fronted_app=last,
               user_focus_on_assistant=user_focus_on_assistant,
               cancelling=cancelling, setting_enabled=setting_enabled)
    if d["bring"]:
        with _LOCK:
            _LAST_FRONTED[task_id] = app_name
    return d


def reset(task_id: str) -> None:
    with _LOCK:
        _LAST_FRONTED.pop(task_id, None)
