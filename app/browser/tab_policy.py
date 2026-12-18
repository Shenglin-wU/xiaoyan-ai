"""Tab policy (開發指令: 分頁保護與新分頁策略).

Decides, for a normal-browser navigation, whether 小言 may navigate the CURRENT
tab or must open a NEW tab — so the 小言AI control page (and the user's own tabs)
are never overwritten. Pure + offline-testable; no per-site special-casing and no
hard-coded YouTube/Facebook logic.

Roles:
  control : the 小言AI page itself (localhost / 127.0.0.1 / 小言 domain / its title)
            — NEVER navigated, refreshed, or closed.
  task    : a tab 小言 opened for the current task — may be reused.
  user    : a tab the user opened — not overwritten unless the user says so.
  unknown : not yet identified — treated protectively (default: new tab).
"""

from __future__ import annotations

from typing import Any, Optional

CONTROL = "control"
TASK = "task"
USER = "user"
UNKNOWN = "unknown"

# Host substrings that identify the 小言AI control surface (local + future domain).
CONTROL_URL_MARKERS = ("127.0.0.1:8800", "localhost:8800", "127.0.0.1/", "localhost/",
                       "xiaoyan.local", "xiaoyan-ai")
# Window/title markers for the served control page (<title>小言 AI · …</title>).
CONTROL_TITLE_MARKERS = ("小言 AI · 你的電腦工作助理", "小言ai", "小言 ai", "小言AI", "小言 AI")
# Chrome's empty new-tab titles (zh-TW / en) used to verify Ctrl+T worked.
NEW_TAB_TITLES = ("新分頁", "新增分頁", "new tab", "空白分頁")


def classify_url(url: str, *, extra_markers: Optional[tuple] = None) -> str:
    u = (url or "").strip().lower()
    if not u:
        return UNKNOWN
    markers = CONTROL_URL_MARKERS + tuple(m.lower() for m in (extra_markers or ()))
    if any(m in u for m in markers):
        return CONTROL
    if u.startswith(("http://", "https://")):
        return USER          # an external site
    return UNKNOWN


def classify_title(title: str, *, extra_markers: Optional[tuple] = None) -> str:
    t = (title or "").strip().lower()
    if not t:
        return UNKNOWN
    markers = tuple(m.lower() for m in CONTROL_TITLE_MARKERS) + tuple(
        m.lower() for m in (extra_markers or ()))
    if any(m in t for m in markers):
        return CONTROL
    return UNKNOWN


def is_new_tab_title(title: str) -> bool:
    t = (title or "").strip().lower()
    return any(m in t for m in NEW_TAB_TITLES) or t in ("", "google chrome")


def classify_current(*, url: str = "", title: str = "",
                     registry_role: Optional[str] = None,
                     extra_title_markers: Optional[tuple] = None) -> str:
    """Best-known role of the foreground tab: a registry hit (a tab 小言 created /
    recorded) wins; else URL; else title heuristic. Defaults to UNKNOWN."""
    if registry_role in (CONTROL, TASK, USER):
        return registry_role
    by_url = classify_url(url) if url else UNKNOWN
    if by_url != UNKNOWN:
        return by_url
    return classify_title(title, extra_markers=extra_title_markers)


def decide_open_strategy(role: str, *, explicit_same_tab: bool = False) -> dict[str, Any]:
    """Return {strategy, reason, protected}. strategy ∈ new_tab | navigate_current.

    control  -> always new_tab (never overwrite the control page).
    task     -> reuse the current task tab (navigate_current).
    user     -> new_tab unless the user explicitly asked for the same tab.
    unknown  -> new_tab unless explicit (protective default).
    """
    if role == CONTROL:
        return {"strategy": "new_tab", "reason": "protect_control_tab", "protected": True}
    if role == TASK:
        return {"strategy": "navigate_current", "reason": "reuse_task_tab", "protected": False}
    if explicit_same_tab:
        return {"strategy": "navigate_current", "reason": "user_requested_same_tab",
                "protected": role == USER}
    return {"strategy": "new_tab", "reason": "default_open_new_tab", "protected": role == USER}
