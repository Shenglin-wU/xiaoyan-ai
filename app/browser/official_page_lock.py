"""Official page lock (通用 Agent 核心 §五) — once a task has opened its OFFICIAL target
page (e.g. 內政部實價登錄查詢頁), the task is LOCKED to that page: no open_url / navigate
to an unrelated source is allowed. This is enforced at the single browser chokepoint
(runtime_router.execute), so even the LLM loop's browser_navigate can't fall back to
樂屋網 / 政府資料開放平台 / any other source. Site-agnostic.

Locks are per task_id; the active task is the one cancellation.active() reports (the
loop sets it). Cross-task isolation unlocks. Pure registry + a same-domain allow rule.
"""

from __future__ import annotations

import threading
from typing import Any, Optional

from app.browser import tab_matcher

_LOCK = threading.RLock()
_LOCKS: dict[str, dict[str, Any]] = {}   # task_id -> {url, blocked_urls:[...]}


def lock(task_id: str, url: str) -> None:
    if not task_id or not url:
        return
    with _LOCK:
        rec = _LOCKS.get(task_id)
        if rec is None:
            _LOCKS[task_id] = {"url": url, "blocked_urls": []}
        else:
            rec["url"] = url


def unlock(task_id: str) -> None:
    with _LOCK:
        _LOCKS.pop(task_id, None)


def locked_url(task_id: str) -> str:
    with _LOCK:
        rec = _LOCKS.get(task_id)
        return rec["url"] if rec else ""


def is_locked(task_id: str) -> bool:
    return bool(locked_url(task_id))


def _same_site(a: str, b: str) -> bool:
    # Strict FULL-HOST match (not registrable) — gov.tw sites share a registrable domain,
    # so lvr.land.moi.gov.tw must NOT count data.gov.tw as the same site. Allow the exact
    # host or a subdomain of the locked host.
    da, db = tab_matcher.domain_of(a), tab_matcher.domain_of(b)
    if not da or not db:
        return False
    return db == da or db.endswith("." + da) or da.endswith("." + db)


def allows(task_id: str, url: str) -> bool:
    """A locked task only allows navigation that stays on the locked site (or a
    blank/about page). Everything else is refused."""
    lu = locked_url(task_id)
    if not lu:
        return True
    u = (url or "").strip().lower()
    if not u or u.startswith("about:") or u.startswith("blank") or u in ("about:blank",):
        return True
    return _same_site(lu, url)


def record_blocked(task_id: str, url: str) -> None:
    with _LOCK:
        rec = _LOCKS.get(task_id)
        if rec is not None and url and url not in rec["blocked_urls"]:
            rec["blocked_urls"].append(url)


def blocked_urls(task_id: str) -> list[str]:
    with _LOCK:
        rec = _LOCKS.get(task_id)
        return list(rec["blocked_urls"]) if rec else []


def active_task() -> str:
    try:
        from app.agent import cancellation
        return cancellation.active() or ""
    except Exception:  # noqa: BLE001
        return ""


def check_open(url: str, *, task_id: Optional[str] = None) -> dict[str, Any]:
    """Gate for an open_url/navigate at the runtime chokepoint. Returns {allowed,
    blocked_by, blocked_url, locked_task_url} for the active (or given) task."""
    tid = task_id or active_task()
    if not tid or not is_locked(tid):
        return {"allowed": True}
    if allows(tid, url):
        return {"allowed": True}
    record_blocked(tid, url)
    return {"allowed": False, "blocked_by": "official_page_lock",
            "blocked_url": url, "locked_task_url": locked_url(tid)}
