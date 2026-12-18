"""A work window of the task's own, in the owner's signed-in browser (2026-12-04).

Owner: 「我不希望每次都要自己切換 Chrome、打開 Facebook、選好分頁」. When the owner asks, in
their own words this turn, to open a site, and the task has no window yet, 小言 opens ONE new
window of the installed browser straight to that address (`job_window.open_window`: the
browser's own command line, no keys, the owner's normal signed-in profile) - BEFORE any of
the owner's windows is chosen, read or maximized, even with one of them in front (owner's
choice A, 2026-12-04, after the live run f6e7440e; runtime_router.open_in_own_work_window,
called by the web preflight and by every open). A failure stops; it never falls back to an
owner window. It never chooses, restores or brings forward one of the owner's windows, and
never presents its own window as one the owner chose.

Before the window is used it must be shown to be this task's: the only main window that
appeared, the installed browser's own process (identity complete), exactly one tab, and that
tab on the site asked for. Otherwise it is not used (and closed only when it holds nothing but
the tab just opened). It is bound to the task (task_binding) - not pinned for the whole
program - and before every action the selected tab must still be one this task opened, and
the task must not have been stopped. Nothing here reads cookies, passwords or profile files:
which account is signed in is read off the page by the task itself.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any, Optional

logger = logging.getLogger("xiaoyan.work_window")

# Words that name a site in what the owner said, by the site's registrable domain. Any other
# site counts as named when its own name (the domain's first label, 3+ letters) is said.
SITE_WORDS = {
    "facebook.com": ("facebook", "fb", "臉書", "粉專", "粉絲專頁", "粉絲頁"),
    "instagram.com": ("instagram", "ig"),
    "threads.com": ("threads", "脆"),
    "threads.net": ("threads", "脆"),
    "youtube.com": ("youtube", "yt"),
}
_OPEN_RE = re.compile(r"打開|開啟|開一下|開個|幫我開|自己開|去看|去開|上去|進去|看看|看一下|幫我看|查看|查一下|瀏覽|"
                      r"\bopen\b|\bgo to\b|\bvisit\b", re.I)
_LOAD_WAIT_S = 8.0
OPENED_BY_TASK = "opened_by_task"

_WINDOWS: dict[str, dict[str, Any]] = {}
# Tasks that had a work window in THIS request (router: new_request). One lost mid-request is
# a stop, never a reason to open a second window or take one of the owner's (2026-12-04:
# social_accounts closed the task's window after its own read, the task went on, and a
# second work window was opened - left open at the end).
_HAD: set[str] = set()
# Counts of the last tab-strip read (never names): said when the work tab reads as changed or
# the window is left open, so the next time it can be told what was in the window.
_LAST_READ: dict[str, Any] = {}


def _norm(text: str) -> str:
    return " ".join(str(text or "").split()).casefold()


def site_named(text: str, url: str) -> bool:
    """The owner's words name the site this address belongs to."""
    from app.browser import site_profiles

    site = site_profiles.registrable(url)
    if not site:
        return False
    said = _norm(text)
    words = SITE_WORDS.get(site) or ()
    label = site.split(".")[0]
    candidates = list(words) + ([label] if len(label) >= 3 else [])
    for w in candidates:
        w = w.casefold()
        if re.fullmatch(r"[a-z0-9]+", w):
            if re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", said):
                return True
        elif w in said:
            return True
    return False


def site_of(url: str) -> str:
    from app.browser import site_profiles

    return site_profiles.registrable(url) or ""


def allowed(url: str) -> str:
    """'' when THIS turn's owner may have 小言 open its own window for this address; else why
    not. The owner's own words are the authorization (recorded by the router from what the
    owner typed or said, never from the model): they ask to open the site of `url`. A booked
    run has nobody there to have asked."""
    from app.agent import turn_context

    if not re.match(r"^https?://", str(url or ""), re.I):
        return "not_a_web_address"
    try:
        from app.runtime import proactive

        if proactive.executing_routine():
            return "nobody_present"
    except Exception:  # noqa: BLE001
        pass
    said = turn_context.owner_text()
    if not said or not _OPEN_RE.search(said):
        return "owner_did_not_ask_to_open"
    if not site_named(said, url):
        return "owner_did_not_name_this_site"
    return ""


def of(task: str) -> Optional[dict]:
    return _WINDOWS.get(str(task))


def _selected_tabs(handle: str) -> tuple[list[str], int]:
    """(identities of the selected tabs, how many tabs the window holds). Tab names are not
    returned: only identities leave this function."""
    from app.browser import windows_uia_bridge as bridge

    try:
        read = bridge.tab_items_for_window(handle)
    except Exception:  # noqa: BLE001
        read = {}
    tabs = read.get("elements") or []
    _LAST_READ.update(tabs=len(tabs), page_tabs_left_out=int(read.get("page_tabs_left_out") or 0),
                      page_tabs_known=bool(read.get("page_tabs_known")))
    return [str(t.get("tab_id") or "") for t in tabs if t.get("selected")], len(tabs)


def _address(handle: str) -> str:
    from app.browser import windows_uia_bridge as bridge

    try:
        return str(bridge.address_bar_url(handle).get("url") or "")
    except Exception:  # noqa: BLE001
        return ""


def _fail(reason: str, message: str, **extra) -> dict:
    return {"success": False, "error_type": reason, "error_message": message, "opened_in": "work_window", **extra}


def open_for_task(url: str) -> Optional[dict]:
    """Open this task's work window at `url` and verify it is the task's own. None when the
    owner's words do not authorize it (the caller's refusal then stands)."""
    from app.browser import job_window, site_profiles, task_binding, window_identity

    why = allowed(url)
    if why:
        logger.info("work window not opened: %s", why)
        return None
    me = task_binding.task_key()
    opened = job_window.open_window(url=url, pin=False, settle_s=1.2)
    if not opened.get("ok"):
        return _fail(str(opened.get("reason") or "window_did_not_open"),
                     "我試著在你的瀏覽器開一個新視窗，但視窗沒有出現，所以沒有繼續。")
    handle = str(opened["handle"])
    if int(opened.get("new_count") or 1) != 1:
        # The browser started and restored windows of its own: which one is this task's cannot
        # be shown, so none is used - and none is closed (they may hold the owner's tabs).
        return _fail("work_window_not_provable",
                     "瀏覽器打開時同時出現了好幾個視窗（可能是還原了你之前的分頁），我分不出哪一個是我開的，"
                     "所以沒有使用任何一個，也沒有關掉它們。", new_count=int(opened.get("new_count") or 0))
    identity = window_identity.read(handle)
    exe = str(opened.get("exe") or "").replace("/", "\\").lower()
    if identity is None or not identity.complete or not identity.is_browser or (
            exe and identity.exe.replace("/", "\\").lower() != exe):
        return _fail("work_window_identity_unverifiable",
                     "讀不到新視窗完整的程式身分，我不會在無法確認的視窗上做事。")
    want = site_profiles.registrable(url)
    tabs, count, address = [], 0, ""
    deadline = time.time() + _LOAD_WAIT_S
    while time.time() < deadline:
        tabs, count = _selected_tabs(handle)
        address = _address(handle)
        if count == 1 and len(tabs) == 1 and tabs[0] and site_profiles.registrable(address) == want:
            break
        time.sleep(0.5)
    if count != 1 or len(tabs) != 1 or not tabs[0]:
        return _fail("work_window_not_provable",
                     "新開的視窗裡不只一個分頁，或讀不出是哪個分頁，我沒有使用它，也沒有關掉它。", tab_count=count)
    if site_profiles.registrable(address) != want:
        job_window.close_window(handle)           # only the tab this task just opened is in it
        return _fail("work_window_wrong_site", "新開的視窗沒有停在要求的網站上，我把自己開的這個視窗關掉了。")
    task_binding.bind(me, identity)
    _HAD.add(me)
    _WINDOWS[me] = {"handle": handle, "tabs": [tabs[0]], "url": url, "site": want,
                    "identity": identity.as_dict(), "opened_at": time.time(), "how": OPENED_BY_TASK}
    from app.browser import runtime_router

    runtime_router._OPENED_TABS[tabs[0]] = {"window": handle, "url": url, "at": time.time()}   # noqa: SLF001
    logger.info("work window of task %s: %s (%s; one tab, site %s)", me, handle, OPENED_BY_TASK, want)
    return {"success": True, "executed": True, "verified": True, "opened_in": "work_window",
            "handle": handle, "tab_id": tabs[0], "actual_url": address or url,
            "verification_evidence": ["new_window_opened_by_task", "one_tab", f"site:{want}"]}


def note_tab(task: str, handle: str, tab_id: str) -> None:
    """A tab this task opened later inside its own work window."""
    w = _WINDOWS.get(str(task))
    if w and str(handle) == w["handle"] and tab_id and tab_id not in w["tabs"]:
        w["tabs"].append(tab_id)


def problem_now(task: str, handle: str) -> str:
    """'' while the task may act in its work window; why not otherwise. Checked before every
    action: the task was not stopped, and the selected tab is one this task opened."""
    w = _WINDOWS.get(str(task))
    if not w or str(handle) != w["handle"]:
        return ""
    try:
        from app.agent import cancellation

        if cancellation.active_cancelled():
            return "task_stopped"
    except Exception:  # noqa: BLE001
        pass
    selected, count = _selected_tabs(handle)
    if len(selected) != 1 or selected[0] not in w["tabs"]:
        logger.warning("work tab of task %s reads as changed: tabs=%s selected=%s selected_ours=%s "
                       "page_tabs_left_out=%s page_tabs_known=%s", task, count, len(selected),
                       sum(1 for t in selected if t in w["tabs"]), _LAST_READ.get("page_tabs_left_out"),
                       _LAST_READ.get("page_tabs_known"))
        return "work_tab_changed"
    return ""


def new_request(task: str) -> None:
    """A new request of this task (router): what the last one had is forgotten."""
    _HAD.discard(str(task))


def lost(task: str) -> bool:
    """This request had a work window and has it no more (closed or unbound): the request
    stops there - no second window, none of the owner's."""
    from app.browser import task_binding

    me = str(task)
    if me not in _HAD:
        return False
    w = _WINDOWS.get(me)
    bound = task_binding.get(me)
    return w is None or bound is None or str(bound.identity.hwnd) != str(w["handle"])


DISCARD_REASONS = frozenset({"task_cancelled", "test_ended", "owner_authorized"})


def close_for_task(task: str, *, discard_unsaved: str = "") -> dict:
    """Close the task's work window - only while every tab in it is one this task opened
    (the owner may have opened a tab of their own in it). The binding is released either way.
    Called when the task is over (never by a tool in the middle of it). What was found is
    said in counts (no titles): `tabs`, `ours` - so a window left open can be explained.

    A page with unsaved input makes the browser ask 「要離開網站嗎？」 (2026-12-07). Its
    「離開」 is pressed only for a window that is wholly the task's own AND with
    `discard_unsaved` naming why the input may go: the task was cancelled, a test ended, or
    the owner authorized it (DISCARD_REASONS). Without one, the window stays open and the
    reason says so - nothing the owner typed there is thrown away unasked."""
    from app.browser import job_window, task_binding, windows_uia_bridge as bridge

    w = _WINDOWS.pop(str(task), None)
    if not w:
        return {"closed": False, "reason": "no_work_window"}
    try:
        read = bridge.tab_items_for_window(w["handle"])
    except Exception:  # noqa: BLE001
        read = {}
    tabs = [str(t.get("tab_id") or "") for t in read.get("elements") or []]
    task_binding.unbind(str(task))
    counts = {"tabs": len(tabs), "ours": sum(1 for t in tabs if t in w["tabs"]),
              "ours_noted": len(w["tabs"]), "unnamed": sum(1 for t in tabs if not t),
              "page_tabs_left_out": int(read.get("page_tabs_left_out") or 0),
              "page_tabs_known": bool(read.get("page_tabs_known"))}
    if not tabs:
        return {"closed": False, "reason": "tabs_unreadable_left_open", **counts}
    if any(t not in w["tabs"] for t in tabs):
        return {"closed": False, "reason": "holds_a_tab_not_ours", **counts}
    leave = str(discard_unsaved or "") in DISCARD_REASONS
    out: dict = {}
    closed = bool(job_window.close_window(w["handle"], leave_unsaved=leave, report=out))
    return {"closed": closed, "reason": str(out.get("reason") or ""), **counts,
            **({"left_unsaved_input": True, "because": discard_unsaved} if out.get("left_unsaved_input") else {})}


def reset_for_tests() -> None:
    _WINDOWS.clear()
    _HAD.clear()
    _LAST_READ.clear()
