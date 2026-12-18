"""Generic Web Task Entry (通用 Web Agent §一/§三).

The web-FIRST entry point for any external-site task: open or switch to the target
site, observe the page, clear low-risk obstructions (cookie / announcement / overlay)
safely, and hand back a clean observation for the task to continue (fill / search /
click / commit). It NEVER guesses a backend result before the site is open, and it
stops with needs_user_attention on a high-risk gate (login / CAPTCHA / 2FA / permission
/ high-risk consent) instead of faking progress.

Site-agnostic: no per-site selector or coordinate. Browser ops are injected so the
ordering + obstruction loop are fully offline-testable; the default ops drive the real
normal browser via runtime_router + the accessibility reader.
"""

from __future__ import annotations

from typing import Any, Callable, Optional
from urllib.parse import urlparse

from app.browser import obstruction_detector as od
from app.logging_setup import get_logger

logger = get_logger("app.browser.web_task_entry")

OPENED = "opened"
OBSERVED = "observed"
NEEDS_USER_ATTENTION = "needs_user_attention"
CANCELLED = "cancelled"
OPEN_FAILED = "open_failed"

MAX_OBSTRUCTION_ROUNDS = 4


class _RealOps:
    def __init__(self, task_id: str = "", task_type: str = ""):
        self._handle: Optional[str] = None
        self.task_id = task_id
        self.task_type = task_type

    def _ensure(self) -> Optional[str]:
        if self._handle:
            return self._handle
        from app.browser import runtime_router as rr
        win = rr._ensure_normal_window()  # noqa: SLF001
        self._handle = win.get("handle") if win.get("ok") else None
        return self._handle

    def open_or_switch(self, url: str) -> dict:
        # The owner asked to open this site and the task has no window yet: its own work
        # window first, before ANY of the owner's windows is chosen, read or maximized
        # (owner's choice A, 2026-12-04; the live run f6e7440e looked at the owner's front
        # Chrome window right here, in observe() below). A failure stops the preflight.
        from app.browser import runtime_router as rr

        try:
            own = rr.open_in_own_work_window(url)
        except Exception as exc:  # noqa: BLE001 - an open that broke is a failed open, never a fallback
            logger.warning("work window open failed: %s", type(exc).__name__)
            own = {"success": False, "error_type": "work_window_failed",
                   "error_message": "我試著開自己的瀏覽器視窗時出了錯，所以先停下來，沒有改用你原本的視窗。"}
        if own is not None:
            if own.get("success"):
                self._handle = str(own.get("handle") or "") or None
                return {"success": True, "action": "work_window", "opened_in": "work_window",
                        "url": own.get("actual_url", ""), "tab_id": own.get("tab_id", "")}
            return {"success": False, "error_type": own.get("error_type") or "work_window_failed",
                    "error_message": own.get("error_message") or "", "opened_in": "work_window"}
        # §五: route through the gateway (task-bound, cancellation-checked).
        try:
            obs = self.observe()
            if _target_foreground(obs, url):
                return {"success": True, "action": "already_foreground",
                        "url": obs.get("url", ""), "title": obs.get("title", "")}
        except Exception:  # noqa: BLE001
            pass
        from app.browser import tab_manager
        r = tab_manager.open_or_reuse(target_url=url, task_type=self.task_type,
                                      handle=self._ensure(), task_id=self.task_id)
        self._handle = None
        return r if isinstance(r, dict) else {"success": bool(r)}

    def switch_to_target(self, url: str) -> dict:
        handle = self._ensure()
        if not handle:
            return {"success": False, "error_type": "browser_window_unavailable"}
        from app.browser import operation_gateway as gw
        from app.browser import tab_matcher
        target_host = tab_matcher.domain_of(url)
        tabs_res = gw.execute("list_tabs", {}, task_id=self.task_id, task_type=self.task_type)
        tabs = tabs_res.get("tabs", []) if isinstance(tabs_res, dict) else []
        target = None
        for i, tab in enumerate(tabs):
            tab = dict(tab)
            tab.setdefault("index", i)
            h = tab.get("probable_domain") or tab_matcher.domain_of(tab.get("url", ""))
            title = (tab.get("title") or "").lower()
            if _same_site(h, target_host) or (target_host and target_host.split(".")[0] in title):
                target = tab
                break
        if target is None:
            return {"success": False, "error_type": "target_tab_not_found"}
        domain = target.get("probable_domain") or tab_matcher.domain_of(target.get("url", "")) or target_host
        r = gw.execute("switch_tab", {"tab_ref": target.get("tab_ref", ""),
                                      "index": target.get("index"),
                                      "domain": domain,
                                      "probable_domain": domain},
                       task_id=self.task_id, task_type=self.task_type)
        self._handle = None
        return r if isinstance(r, dict) else {"success": bool(r)}

    def observe(self) -> dict:
        handle = self._ensure()
        if not handle:
            return {"elements": [], "available": False}
        try:
            from app.browser import perception_hub
            obs = perception_hub.observe(handle, goal="", want_vision=False)
            if obs.get("available") or obs.get("url") or obs.get("title"):
                return obs
        except Exception:  # noqa: BLE001
            pass
        from app.browser import external_commit_executor as ece
        els = ece._read_operable(handle)  # noqa: SLF001
        return {"elements": els, "available": True}

    def click(self, point) -> None:
        from app.desktop import input_controller
        input_controller.click_screen(int(point[0]), int(point[1]), expect_window=self._handle)

    def confirm_target(self, target: dict) -> bool:
        """The button that closes the overlay is still what lies at its point (UIA identity
        fix, 2026-11-28): read a moment ago, a dialog may have moved or covered it."""
        from app.browser import point_check

        return bool(point_check.still_there(self._ensure(), target).get("ok"))


def _default_cancelled() -> bool:
    try:
        from app.agent import cancellation
        return cancellation.active_cancelled()
    except Exception:  # noqa: BLE001
        return False


def _host(url: str) -> str:
    try:
        return (urlparse(url or "").hostname or "").lower().removeprefix("www.")
    except Exception:  # noqa: BLE001
        return ""


def _registrable(host_or_url: str) -> str:
    from app.browser import site_profiles

    return site_profiles.registrable(host_or_url)


def _same_site(a: str, b: str) -> bool:
    """One site, also after it moved to another ending: threads.net now answers on
    threads.com, and the preflight waited 36 s for a page that was already in front
    and then refused the post. Same registrable name (threads), not a substring."""
    if not (a and b):
        return False
    ra, rb = _registrable(a), _registrable(b)
    if ra == rb:
        return True
    la, lb = _site_label(ra), _site_label(rb)
    return bool(la and len(la) >= 3 and la == lb)


def _site_label(host: str) -> str:
    """chatgpt.com -> chatgpt. The registrable name, which is what a page puts in
    its title."""
    parts = [p for p in (host or "").lower().split(".") if p and p != "www"]
    if not parts:
        return ""
    # Drop the public suffix (and a country second level such as .com.tw).
    while len(parts) > 1 and len(parts[-1]) <= 3:
        parts.pop()
    return parts[-1]


def _title_names_target(title: str, target_url: str) -> bool:
    """Is the target site named in the visible window title?

    The domain heuristic knew six sites by name, so a page like ChatGPT could never
    be recognised and every task on it stopped as 'not foreground'. Deriving the name
    from the target URL works for any site and keeps no list to maintain.
    """
    host = _host(target_url)
    low = (title or "").lower()
    labels = [_site_label(host)]
    # A numeric brand is its own name (591). Only these two shapes, kept deliberately
    # narrow: a false match here would type into the wrong window.
    labels += [p for p in (host or "").lower().split(".") if p.isdigit() and len(p) >= 3]
    return any(l and len(l) >= 3 and l in low for l in labels)


def _target_foreground(obs: dict, target_url: str) -> bool:
    visible_domain = (obs.get("active_probable_domain") or "").lower()
    target = _host(target_url)
    if visible_domain and target:
        return _same_site(visible_domain, target)
    if _title_names_target(obs.get("active_title", "") or obs.get("title", ""), target_url):
        return True
    current = _host(obs.get("url", ""))
    # Unknown is not verification. Continuing here can type into whichever window
    # happens to be focused, so require an observable domain before page actions.
    if not current or not target:
        return False
    return _same_site(current, target)


SETTLE_ATTEMPTS = 6
SETTLE_INTERVAL_S = 0.7


def _observe_until_target(ops: Any, target_url: str,
                          is_cancelled: Optional[Callable[[], bool]] = None) -> dict:
    """Observe until the target is in front, or the settle budget runs out.

    A page that is still loading is not a page that failed to open. The tab was
    opened and then observed in the same breath, so the window still carried the
    previous page's title, the target read as 'not foreground', and the whole task
    stopped - reproduced on a real Chrome, where the identical call succeeds with a
    three-second pause in front of it. Same shape as the empty first UIA read that
    page_elements_for_window already retries.
    """
    import time

    obs: dict = {}
    for attempt in range(max(1, SETTLE_ATTEMPTS)):
        if is_cancelled and is_cancelled():
            return obs or {}
        obs = ops.observe()
        if _target_foreground(obs, target_url):
            return obs
        # Say which window was looked at. Refusing with 「the target is not in front」
        # while naming neither the window nor what was seen there cost a long evening.
        logger.info("web preflight waiting for %s: handle=%s active_title=%r url=%r "
                    "domain=%r source=%s attempt=%d",
                    target_url, getattr(ops, "_handle", ""), str(obs.get("active_title"))[:60],
                    str(obs.get("url"))[:60], obs.get("active_probable_domain"),
                    obs.get("source"), attempt)
        if attempt < SETTLE_ATTEMPTS - 1:
            time.sleep(SETTLE_INTERVAL_S)
    return obs


def run(*, target_url: str, goal: str = "", ops: Any = None, task_id: str = "",
        task_type: str = "", is_cancelled: Optional[Callable[[], bool]] = None,
        max_rounds: int = MAX_OBSTRUCTION_ROUNDS) -> dict[str, Any]:
    """Open/switch to target_url and observe; an obstruction is reported, never dismissed. Returns
    {result, observation, obstructions_handled, reason, opened}."""
    ops = ops or _RealOps(task_id=task_id, task_type=task_type)
    is_cancelled = is_cancelled or _default_cancelled
    rec: dict[str, Any] = {"result": OBSERVED, "reason": "", "opened": False,
                           "obstructions_handled": [], "observation": None,
                           "target_url": target_url,
                           # browser-permission obstruction recovery trace (§3.4/§8.4).
                           "browser_permission_prompt_detected": False,
                           "permission_action": None, "resumed_original_task": False,
                           "foreground_verified": False, "foreground_recovered": False}
    if is_cancelled():
        rec["result"] = CANCELLED; return rec

    opened = ops.open_or_switch(target_url)
    rec["opened"] = bool(opened.get("success"))
    if not rec["opened"]:
        rec["result"] = OPEN_FAILED
        rec["reason"] = opened.get("error_type") or "open_failed"
        if opened.get("error_message"):
            rec["error_message"] = str(opened["error_message"])
        return rec

    if is_cancelled():
        rec["result"] = CANCELLED
        return rec
    # Look once: when the wrong tab is in front, switching is the fix and waiting is
    # not. Only after the switch has been tried is patience the right answer, because
    # then what remains is a page still loading.
    obs = ops.observe()
    if not _target_foreground(obs, target_url):
        if hasattr(ops, "switch_to_target"):
            switched = ops.switch_to_target(target_url)
            if switched.get("success"):
                obs = _observe_until_target(ops, target_url, is_cancelled)
                rec["foreground_recovered"] = _target_foreground(obs, target_url)
        if not _target_foreground(obs, target_url):
            obs = _observe_until_target(ops, target_url, is_cancelled)
        if not _target_foreground(obs, target_url):
            rec["result"] = OPEN_FAILED
            rec["reason"] = "target_not_foreground"
            rec["observation"] = obs
            rec["current_url"] = obs.get("url", "")
            return rec
    rec["foreground_verified"] = True
    from app.browser import navigation_classifier as navc
    # 導航(打開 FB/YouTube/Google…):頁面開了就算成功。頁面上關不掉的「軟性遮罩」不該讓它中止
    # 並回「沒有送出」——那個阻擋門是給『要在頁面上操作/送出』的任務用的(使用者回報:只叫它去 FB,
    # 卻回『頁面有阻擋視窗…沒有送出』)。真正高風險(登入/2FA/驗證碼)仍照常請使用者處理。
    is_nav = navc.classify(target_url) == navc.USER_NAVIGATION
    for _ in range(max(1, max_rounds)):
        if is_cancelled():
            rec["result"] = CANCELLED; return rec
        det = od.detect(obs.get("elements", []))
        is_browser_chrome = det.get("scope") == "browser_chrome"
        if is_browser_chrome:
            rec["browser_permission_prompt_detected"] = True
        if not det["present"]:
            break
        if det["needs_user_attention"]:
            if is_nav and det.get("reason") == "obstruction_no_safe_dismiss":
                break          # 導航:軟性遮罩關不掉 → 頁面已開即成功,不中止
            rec["result"] = NEEDS_USER_ATTENTION
            rec["reason"] = det["reason"]
            rec["observation"] = obs
            return rec
        # An overlay, a banner or a browser prompt is never dismissed by 小言 on its own
        # (2026-11-30, after the live GUI evaluation: no unexpected dialog is closed
        # automatically). A page opened only to be looked at is still opened; work on it
        # waits for the owner.
        if is_nav:
            break
        rec["result"] = NEEDS_USER_ATTENTION
        rec["reason"] = "obstruction_not_dismissed"
        rec["obstructions_seen"] = det.get("obstructions") or []
        rec["observation"] = obs
        return rec

    rec["observation"] = obs
    return rec
