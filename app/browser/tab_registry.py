"""Tab registry + per-task browser context (開發指令 §三/§六).

Process-local record of the tabs 小言 KNOWS about — the control page and the task
tabs it opened — plus a task_browser_context binding each task to its control tab
and task tab(s), so the same task reuses its own tab instead of opening a new one
every step. We can't enumerate the user's other tabs without page access, so the
default policy is protective (open a new tab) — never overwrite an unknown tab.
"""

from __future__ import annotations

import threading
import time
import uuid
from typing import Any, Optional

from app.browser import tab_policy

_LOCK = threading.RLock()
_TABS: dict[str, dict[str, Any]] = {}                 # tab_id -> record
_TASK_CTX: dict[str, dict[str, Any]] = {}             # task_id -> task_browser_context


def _new_id() -> str:
    return "tab_" + uuid.uuid4().hex[:12]


def register_tab(*, url: str = "", title: str = "", role: str = tab_policy.UNKNOWN,
                 task_id: str = "", created_by_agent: bool = False,
                 window_handle: str = "") -> dict[str, Any]:
    tab_id = _new_id()
    rec = {
        "tab_id": tab_id, "url": url, "title": title, "role": role,
        "protected": role == tab_policy.CONTROL,
        "task_id": task_id, "created_by_agent": created_by_agent,
        "window_handle": window_handle, "created_at": time.time(),
    }
    with _LOCK:
        _TABS[tab_id] = rec
    return rec


def register_control_tab(*, url: str = "", title: str = "", window_handle: str = "") -> dict[str, Any]:
    """Record (once) the 小言AI control tab as protected."""
    with _LOCK:
        existing = next((t for t in _TABS.values() if t["role"] == tab_policy.CONTROL
                         and t.get("window_handle") == window_handle), None)
        if existing:
            return existing
    return register_tab(url=url, title=title, role=tab_policy.CONTROL,
                        created_by_agent=False, window_handle=window_handle)


def task_context(task_id: str) -> dict[str, Any]:
    with _LOCK:
        ctx = _TASK_CTX.get(task_id)
        if ctx is None:
            ctx = {"task_id": task_id, "control_tab_id": None,
                   "task_tab_ids": [], "active_task_tab_id": None,
                   "browser_window_id": None}
            _TASK_CTX[task_id] = ctx
        return dict(ctx)


# KEEP: control-tab protection. The registry records which tab is 小言's own so a
# task never closes or reuses it; the recording side is what is missing, not the
# policy that reads it (tab_policy.classify_current consults registry_role).
def bind_control_to_task(task_id: str, control_tab_id: str, window_handle: str = "") -> None:
    with _LOCK:
        ctx = _TASK_CTX.setdefault(task_id, {"task_id": task_id, "control_tab_id": None,
                                             "task_tab_ids": [], "active_task_tab_id": None,
                                             "browser_window_id": None})
        ctx["control_tab_id"] = control_tab_id
        if window_handle:
            ctx["browser_window_id"] = window_handle


def add_task_tab(task_id: str, *, url: str = "", title: str = "",
                 window_handle: str = "") -> dict[str, Any]:
    rec = register_tab(url=url, title=title, role=tab_policy.TASK, task_id=task_id,
                       created_by_agent=True, window_handle=window_handle)
    with _LOCK:
        ctx = _TASK_CTX.setdefault(task_id, {"task_id": task_id, "control_tab_id": None,
                                             "task_tab_ids": [], "active_task_tab_id": None,
                                             "browser_window_id": None})
        ctx["task_tab_ids"].append(rec["tab_id"])
        ctx["active_task_tab_id"] = rec["tab_id"]
    return rec


def active_task_tab(task_id: str) -> Optional[dict[str, Any]]:
    with _LOCK:
        ctx = _TASK_CTX.get(task_id)
        if not ctx or not ctx.get("active_task_tab_id"):
            return None
        return dict(_TABS.get(ctx["active_task_tab_id"], {})) or None


# KEEP: same feature as bind_control_to_task - the registry cannot stay accurate
# across navigation without it.
def update_tab(tab_id: str, **fields: Any) -> None:
    with _LOCK:
        rec = _TABS.get(tab_id)
        if rec:
            rec.update(fields)


def current_role_for_task(task_id: str, *, current_title: str, target_url: str = "") -> str:
    """Best role for the foreground tab given the task's active task tab + title.

    Reuse rules (§一: one task tab per task — never open search/filter/watch as
    three separate YouTube tabs):
      1. The 小言AI control page is NEVER reused (protected first).
      2. If this task already has a task tab whose title matches the foreground,
         the foreground IS that task tab → reuse.
      3. If the task's own tab is on the SAME registrable domain as the target
         URL, reuse it even when the page title has drifted (a YouTube search →
         filtered search → watch page all stay on youtube.com). This is the fix
         for the title-only match that opened a new tab on every navigation.
      4. Otherwise fall back to the title-based control/unknown classification.
    """
    # (1) Never touch the control page.
    if tab_policy.classify_title(current_title) == tab_policy.CONTROL:
        return tab_policy.CONTROL
    tab = active_task_tab(task_id)
    if tab:
        same_site = None
        if target_url:
            from app.browser import tab_matcher

            tdom = tab_matcher.domain_of(tab.get("url", ""))
            gdom = tab_matcher.domain_of(target_url)
            same_site = bool(tdom and gdom and (
                tab_matcher._registrable(tdom) == tab_matcher._registrable(gdom)))  # noqa: SLF001
        # (2)(3) Reuse the task tab ONLY when the target is the SAME site as that tab.
        # 換到不同網站(如 YouTube 任務分頁 → 改開 FB)絕不覆蓋使用者原本的頁面——落到下面
        # 開新分頁(UNKNOWN→new_tab)。這修掉「開 FB 把 YouTube 分頁關掉」的真機 bug。
        if same_site:
            return tab_policy.TASK
        # 無 target_url(無法判斷網站)時,退回原本「標題完全相符=同一分頁」的保守判斷。
        if same_site is None and tab.get("title") and current_title and tab["title"] == current_title:
            return tab_policy.TASK
    return tab_policy.classify_title(current_title)


def note_active_navigation(task_id: str, *, url: str = "", title: str = "") -> None:
    """Record that the task's active tab navigated (after a reuse navigation), so
    its domain/title stay current for the next same-domain reuse decision."""
    with _LOCK:
        ctx = _TASK_CTX.get(task_id)
        if not ctx or not ctx.get("active_task_tab_id"):
            return
        rec = _TABS.get(ctx["active_task_tab_id"])
        if rec:
            if url:
                rec["url"] = url
            if title:
                rec["title"] = title


def opened_recently(words: str, *, within_s: float = 3 * 3600) -> bool:
    """Did 小言 open a tab whose address or title holds these words, lately?
    (「YouTube」 after 小言 opened youtube.com to play a song.)"""
    import time as _time

    wanted = [w for w in str(words or "").casefold().split() if w]
    if not wanted:
        return False
    now = _time.time()
    with _LOCK:
        recs = [r for r in _TABS.values() if r.get("role") == tab_policy.TASK
                and now - float(r.get("created_at") or now) <= within_s]
    for r in recs:
        text = f"{r.get('url') or ''} {r.get('title') or ''}".casefold()
        if all(w in text for w in wanted):
            return True
    return False


def tabs_opened_for_task(task_id: str) -> int:
    """How many task tabs 小言 created for this task (latency metric: tabs_created)."""
    with _LOCK:
        ctx = _TASK_CTX.get(task_id)
        return len(ctx.get("task_tab_ids", [])) if ctx else 0


def reset_task(task_id: str) -> None:
    with _LOCK:
        _TASK_CTX.pop(task_id, None)
