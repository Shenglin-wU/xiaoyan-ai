"""Per-operation latency budgets for interactive turns.

These limits are transport/runtime policy. Providers and tools may request a
shorter deadline, but model-supplied arguments cannot extend it. The single
agent loop remains responsible for selecting a different strategy after a
bounded operation times out.
"""

from __future__ import annotations

WEB_FETCH_TIMEOUT_S = 8.0
WEB_SEARCH_TIMEOUT_S = 8.0
UIA_OPERATION_TIMEOUT_S = 5.0
BROWSER_NAVIGATION_TIMEOUT_S = 10.0
BROWSER_READ_TIMEOUT_S = 8.0
BROWSER_INTERACTION_TIMEOUT_S = 8.0
BROWSER_COMPLEX_TIMEOUT_S = 15.0

_READ_ACTIONS = {"snapshot", "read_page", "find_candidates", "inspect_form",
                 "get_options", "inspect_dialogs", "inspect_blockers", "list_tabs",
                 "get_current_url"}
_COMPLEX_ACTIONS = {"commit_action", "open_my_profile", "read_profile_posts",
                    "upload_image", "observe_visual", "click_visual_target",
                    "verify_media"}


def clamp_timeout(requested: object, maximum: float, *, default: float | None = None) -> float:
    """Return a positive timeout no larger than maximum."""
    fallback = maximum if default is None else min(float(default), maximum)
    try:
        value = float(requested)
    except (TypeError, ValueError):
        return fallback
    return min(value, maximum) if value > 0 else fallback


def browser_timeout_s(action: str, requested: object = None) -> float:
    action = str(action or "").strip().lower()
    if action in {"open_url", "open_url_new_tab", "navigate"}:
        maximum = BROWSER_NAVIGATION_TIMEOUT_S
    elif action in _READ_ACTIONS:
        maximum = BROWSER_READ_TIMEOUT_S
    elif action in _COMPLEX_ACTIONS:
        maximum = BROWSER_COMPLEX_TIMEOUT_S
    else:
        maximum = BROWSER_INTERACTION_TIMEOUT_S
    return clamp_timeout(requested, maximum)


_TIMEOUT_ERRORS = {"action_timeout", "browser_timeout", "navigation_timeout",
                   "search_timeout", "fetch_timeout", "read_timeout", "uia_timeout",
                   "provider_timeout"}


def timed_out(error_type: object) -> bool:
    code = str(error_type or "").strip().lower()
    return code in _TIMEOUT_ERRORS or code.endswith("_timeout")


def tool_channel(tool_name: str) -> str:
    name = str(tool_name or "").strip().lower()
    if name == "web_fetch" or name.startswith("web_search"):
        return "web_fetch"
    if name.startswith("browser_"):
        return "browser"
    if name.startswith("desktop_"):
        return "uia"
    return ""
