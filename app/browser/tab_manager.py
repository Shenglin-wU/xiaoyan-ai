"""Generic tab manager (通用 Web Agent §七) — before any media/search/web task that
opens a site, scan existing tabs and REUSE a safe matching tab instead of opening a new
one every time. Site-agnostic (uses tab_matcher domain + tab_reuse_policy safety); the
same logic serves YouTube media, a search task, or any web app. Emits the §7.3 trace.

Browser ops are injected (read_tabs / reuse / open_new) so the decision + trace are
offline-testable; the default ops drive the real normal browser.
"""

from __future__ import annotations

from typing import Any, Optional

from app.browser import tab_matcher, tab_reuse_policy


def _same_platform(tab: dict, target_url: str) -> bool:
    th = tab_matcher.domain_of(tab.get("url", "")) or tab_matcher.domain_of(tab.get("domain", ""))
    gh = tab_matcher.domain_of(target_url)
    if not th or not gh:
        # fall back to a title-based platform hint when no URL is exposed
        title = (tab.get("title") or "").lower()
        return bool(gh) and gh.split(".")[0] in title
    return tab_matcher._registrable(th) == tab_matcher._registrable(gh)  # noqa: SLF001


class _RealOps:
    def __init__(self, handle: Optional[str], task_id: str = "", task_type: str = "media_play"):
        self.handle = handle
        self.task_id = task_id
        self.task_type = task_type
        self.tabs_readable = True

    def read_tabs(self) -> list[dict]:
        try:
            from app.browser import tab_strip_reader
            res = tab_strip_reader.read_tabs(self.handle) or {}
            self.tabs_readable = bool(res.get("available")) and bool(res.get("full", True))
            return res.get("tabs", []) or []
        except Exception:  # noqa: BLE001
            self.tabs_readable = False
            return []

    def reuse(self, tab: dict, target_url: str) -> dict:
        # §五: all browser ops go through the gateway (task-bound, cancellation-checked).
        # Switch to the SELECTED tab FIRST, then navigate within it.
        from app.browser import operation_gateway as gw
        domain = (tab.get("probable_domain") or tab_matcher.domain_of(tab.get("url", ""))
                  or tab_matcher.domain_of(target_url))
        sw = gw.execute("switch_tab", {"tab_ref": tab.get("tab_ref", ""),
                                       "index": tab.get("index"),
                                       "domain": domain,
                                       "probable_domain": domain},
                        task_id=self.task_id, task_type=self.task_type)
        switch_ok = bool(sw.get("success"))
        r = gw.execute("open_url", {"url": target_url, "same_tab": True},
                       task_id=self.task_id, task_type=self.task_type)
        r["switch_tab_success"] = switch_ok
        return r

    def open_new(self, target_url: str) -> dict:
        from app.browser import operation_gateway as gw
        return gw.execute("open_url", {"url": target_url, "same_tab": False},
                          task_id=self.task_id, task_type=self.task_type)


def open_or_reuse(*, target_url: str, platform: str = "", task_type: str = "",
                  handle: Optional[str] = None, ops: Any = None, task_id: str = "",
                  user_requested_new: bool = False) -> dict[str, Any]:
    """Reuse a safe matching tab or open a new one. Returns the §五/§7.3 trace + success."""
    ops = ops or _RealOps(handle, task_id=task_id, task_type=task_type or "media_play")
    tabs = ops.read_tabs()
    readable = getattr(ops, "tabs_readable", True)
    same = [t for t in tabs if _same_platform(t, target_url)]
    rec: dict[str, Any] = {
        "task_type": task_type, "task_id": task_id,
        "target_platform": platform or tab_matcher.domain_of(target_url),
        "existing_target_tabs_count": (len(same) if readable else "unknown"),
        "duplicate_tabs_detected": len(same) > 1,
        "reused_existing_tab": False, "created_new_tab": False,
        "active_target_tab_title": "", "active_target_tab_url": "",
        "selected_tab_title": "", "selected_tab_url": "", "switch_tab_success": False,
        "action": "", "reason": "", "why_not_reused": None, "success": False,
    }
    decision = tab_reuse_policy.decide(tabs, target_url, task_type=task_type,
                                       user_requested_new=user_requested_new)
    rec["action"] = decision["action"]
    rec["reason"] = decision["reason"]
    if decision["action"] != "reuse":
        rec["why_not_reused"] = ("tab_strip_unreadable" if not readable
                                 else decision["reason"])
    if decision["action"] == "reuse":
        tab = decision.get("tab") or {}
        rec["selected_tab_title"] = tab.get("title", "")
        rec["selected_tab_url"] = tab.get("url", "")
        r = ops.reuse(tab, target_url)
        rec["switch_tab_success"] = bool(r.get("switch_tab_success", False))
        rec["reused_existing_tab"] = bool(r.get("success"))
        rec["success"] = bool(r.get("success"))
        rec["active_target_tab_title"] = tab.get("title", "")
        rec["active_target_tab_url"] = target_url or tab.get("url", "")
    else:
        r = ops.open_new(target_url)
        rec["created_new_tab"] = bool(r.get("success"))
        rec["success"] = bool(r.get("success"))
        rec["active_target_tab_url"] = target_url
    if not rec["success"] and isinstance(r, dict) and r.get("error_type"):
        # Why it did not open is kept: 「no browser window could be chosen」 was passed on as
        # a page that never came up (P0e).
        rec["error_type"] = str(r["error_type"])
        rec["error_message"] = str(r.get("error_message") or "")
    return rec
