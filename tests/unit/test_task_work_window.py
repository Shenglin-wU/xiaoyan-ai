"""小言 opens a work window of its own in the owner's signed-in browser (2026-12-04).

Owner: 「我不希望每次都要自己切換 Chrome、打開 Facebook、選好分頁」. When the owner's own
words this turn ask to open a site and no browser window can be chosen for the task (P0d/
P0e), the task opens ONE new window of the installed browser at that address - by the
browser's command line, no keys - and uses it only once it is shown to be its own. Offline:
every Windows call is a stand-in; nothing is opened.
"""

from __future__ import annotations

import pytest

from app.agent import turn_context
from app.browser import job_window, runtime_router as rr, task_binding, window_choice, window_identity, work_window
from app.browser import windows_uia_bridge as bridge

PAGES = "https://www.facebook.com/pages/?category=your_pages"
EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    monkeypatch.setattr(work_window, "_LOAD_WAIT_S", 0.3)
    monkeypatch.setattr(work_window.time, "sleep", lambda s: None)
    turn_context.set_owner_text("")
    yield
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    turn_context.set_owner_text("")


class Browser:
    """The owner's browser as the work window sees it."""

    def __init__(self, monkeypatch, *, new_count=1, tabs=None, address=PAGES, identity=None):
        self.opened, self.closed = [], []
        self.tabs = tabs if tabs is not None else [{"name": "x", "selected": True, "tab_id": "t1"}]
        self.address = address
        ident = identity if identity is not None else window_identity.WindowIdentity("500", 11, 1000, EXE.lower())
        monkeypatch.setattr(job_window, "open_window", lambda **kw: (self.opened.append(kw), {
            "ok": True, "handle": "500", "new_count": new_count, "exe": EXE})[1])
        monkeypatch.setattr(job_window, "close_window", lambda h, **k: (self.closed.append(h), True)[1])
        monkeypatch.setattr(window_identity, "read", lambda h: ident)
        monkeypatch.setattr(bridge, "tab_items_for_window", lambda h: {"elements": list(self.tabs)})
        monkeypatch.setattr(bridge, "address_bar_url", lambda h: {"url": self.address})


# ── the owner's words are the authorization ──────────────────────────────────────
@pytest.mark.parametrize("said, why", [
    ("小言，自己打開我已經登入的 Facebook，看看我目前管理哪些粉絲專頁", ""),
    ("幫我開臉書看一下粉專", ""),
    ("幫我看看 FB 粉絲專頁有哪些", ""),
    ("我目前管理哪些粉絲專頁？", "owner_did_not_ask_to_open"),
    ("幫我打開 YouTube", "owner_did_not_name_this_site"),
    ("", "owner_did_not_ask_to_open"),
])
def test_only_the_owners_own_words_naming_the_site_authorize_it(said, why):
    turn_context.set_owner_text(said)
    assert work_window.allowed(PAGES) == why


def test_a_booked_run_and_a_non_web_address_never_open_one(monkeypatch):
    from app.runtime import proactive

    turn_context.set_owner_text("幫我打開 Facebook")
    assert work_window.allowed("file:///C:/x.html") == "not_a_web_address"
    monkeypatch.setattr(proactive, "executing_routine", lambda: True)
    assert work_window.allowed(PAGES) == "nobody_present"


def test_without_authorization_nothing_is_opened(monkeypatch):
    b = Browser(monkeypatch)
    assert work_window.open_for_task(PAGES) is None and not b.opened


# ── opened, then shown to be the task's own ──────────────────────────────────────
def test_the_work_window_is_opened_at_the_address_and_bound_to_this_task_only(monkeypatch):
    turn_context.set_owner_text("幫我打開 Facebook 看我的粉絲專頁")
    b = Browser(monkeypatch)
    out = work_window.open_for_task(PAGES)
    assert out["success"] and out["opened_in"] == "work_window" and out["tab_id"] == "t1"
    assert b.opened == [{"url": PAGES, "pin": False, "settle_s": 1.2}]          # not pinned program-wide
    me = task_binding.task_key()
    assert task_binding.get(me).identity.hwnd == "500" and work_window.of(me)["how"] == "opened_by_task"
    assert not b.closed
    assert not rr._press_checks_step_aside()                                   # the P0b checks stay on


@pytest.mark.parametrize("kw, reason, closed", [
    (dict(new_count=2), "work_window_not_provable", False),                  # restored windows: none used
    (dict(tabs=[{"selected": True, "tab_id": "t1"}, {"selected": False, "tab_id": "t2"}]),
     "work_window_not_provable", False),                                     # a tab not ours in it
    (dict(tabs=[{"selected": True, "tab_id": ""}]), "work_window_not_provable", False),
    (dict(address="https://www.example.com/"), "work_window_wrong_site", True),
    (dict(identity=window_identity.WindowIdentity("500", 11, 0, "")), "work_window_identity_unverifiable", False),
    (dict(identity=window_identity.WindowIdentity("500", 11, 1000, r"c:\other\chrome.exe")),
     "work_window_identity_unverifiable", False),
])
def test_a_window_that_cannot_be_shown_to_be_its_own_is_not_used(monkeypatch, kw, reason, closed):
    turn_context.set_owner_text("幫我打開 Facebook")
    b = Browser(monkeypatch, **kw)
    out = work_window.open_for_task(PAGES)
    assert not out["success"] and out["error_type"] == reason
    assert task_binding.get(task_binding.task_key()) is None and work_window.of(task_binding.task_key()) is None
    assert bool(b.closed) is closed


def test_the_real_open_uses_the_browsers_own_command_line_and_the_owners_profile(monkeypatch):
    launched, pinned = [], []
    monkeypatch.setattr(job_window, "_installed_browser", lambda: {"browser": "chrome", "executable_path": EXE})
    seen = iter([set(), {"9"}, {"9"}])
    monkeypatch.setattr(job_window, "_browser_windows", lambda p: next(seen))
    monkeypatch.setattr(job_window.subprocess, "Popen", lambda args, **k: (launched.append(args), type("P", (), {"pid": 1})())[1])
    monkeypatch.setattr(job_window.time, "sleep", lambda s: None)
    monkeypatch.setattr(rr, "work_in_window", lambda h, **k: pinned.append(h))
    out = job_window.open_window(url=PAGES, pin=False, settle_s=0.5)
    assert out["ok"] and out["new_count"] == 1 and out["exe"] == EXE
    assert launched == [[EXE, "--new-window", PAGES]]                       # no other profile, no keys
    assert not pinned


# ── the router: the work window before any window is chosen ────────────────────────────────
def _no_window(how):
    return lambda: {"window": None, "how": how, "count": 4, "on_desktop": 1, "set_aside": {}}


@pytest.mark.parametrize("how", ["ambiguous", "not_on_desktop", "unverifiable", "none"])
def test_with_no_window_to_choose_the_task_opens_its_own(monkeypatch, how):
    turn_context.set_owner_text("小言，自己打開我已經登入的 Facebook")
    monkeypatch.setattr(window_choice, "decide", _no_window(how))
    monkeypatch.setattr(work_window, "open_for_task", lambda url: {"success": True, "opened_in": "work_window"})
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: (_ for _ in ()).throw(AssertionError("chose a window")))
    out = rr._uia_direct("open_url", {"url": PAGES})
    assert out["success"] and out["action"] == "open_url"


def test_a_window_p0d_p0e_would_choose_is_not_chosen_the_work_window_comes_first(monkeypatch):
    """Owner's choice A (2026-12-04, after the live run f6e7440e): asked to open a site, the
    task opens its own window even when one of the owner's windows is in front."""
    turn_context.set_owner_text("幫我打開 Facebook")
    asked = []
    monkeypatch.setattr(window_choice, "decide", lambda: asked.append(1) or {
        "window": {"window_handle": "7"}, "how": "foreground", "count": 1, "on_desktop": 1, "set_aside": {}})
    monkeypatch.setattr(work_window, "open_for_task", lambda url: {"success": True, "opened_in": "work_window"})
    out = rr._open_in_own_work_window("open_url", PAGES)
    assert out["success"] and out["opened_in"] == "work_window" and not asked


def test_without_the_owners_words_the_refusal_stands(monkeypatch):
    monkeypatch.setattr(window_choice, "decide", _no_window("ambiguous"))
    monkeypatch.setattr(work_window, "open_for_task", lambda url: (_ for _ in ()).throw(AssertionError("opened")))
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": False, "reason": window_choice.AMBIGUOUS,
                                                              "error_message": "x"})
    out = rr._uia_direct("open_url", {"url": PAGES})
    assert not out["success"] and out["error_type"] == window_choice.AMBIGUOUS


def test_a_task_with_a_window_or_a_pinned_job_never_opens_another(monkeypatch):
    turn_context.set_owner_text("幫我打開 Facebook")
    monkeypatch.setattr(window_choice, "decide", _no_window("ambiguous"))
    task_binding.bind(task_binding.task_key(), window_identity.WindowIdentity("7", 1, 1, EXE.lower()))
    assert rr._open_in_own_work_window("open_url", PAGES) is None
    task_binding.reset_for_tests()
    monkeypatch.setitem(rr._NORMAL_HANDLE, "pinned", True)
    assert rr._open_in_own_work_window("open_url", PAGES) is None


# ── before every action ──────────────────────────────────────────────────────────
def _bound_work_window(monkeypatch, b):
    turn_context.set_owner_text("幫我打開 Facebook")
    assert work_window.open_for_task(PAGES)["success"]
    monkeypatch.setattr(rr, "_bound_window_lost", lambda me, bound: (None, {"browser": "chrome"}))
    monkeypatch.setattr(rr, "_maximize_normal_window", lambda h: {})


def test_the_task_acts_only_while_its_own_tab_is_selected(monkeypatch):
    b = Browser(monkeypatch)
    _bound_work_window(monkeypatch, b)
    assert rr._ensure_normal_window()["handle"] == "500"
    b.tabs = [{"selected": False, "tab_id": "t1"}, {"selected": True, "tab_id": "owner-tab"}]
    out = rr._ensure_normal_window()
    assert not out["ok"] and out["reason"] == "work_tab_changed"


def test_a_stop_ends_work_in_the_work_window(monkeypatch):
    from app.agent import cancellation

    b = Browser(monkeypatch)
    _bound_work_window(monkeypatch, b)
    monkeypatch.setattr(cancellation, "active_cancelled", lambda: True)
    out = rr._ensure_normal_window()
    assert not out["ok"] and out["reason"] == "task_stopped"


def test_a_tab_the_task_opens_later_in_its_window_is_its_own(monkeypatch):
    b = Browser(monkeypatch)
    _bound_work_window(monkeypatch, b)
    from app.browser import tab_strip_reader

    monkeypatch.setattr(tab_strip_reader, "read_tabs", lambda h: {"tabs": [{"selected": True, "tab_id": "t2"}]})
    assert rr._note_opened_tab("500", "https://www.facebook.com/x") == "t2"
    b.tabs = [{"selected": False, "tab_id": "t1"}, {"selected": True, "tab_id": "t2"}]
    assert rr._ensure_normal_window()["ok"]


# ── cleanup ──────────────────────────────────────────────────────────────────────
def test_the_work_window_is_closed_only_while_it_holds_only_its_own_tabs(monkeypatch):
    b = Browser(monkeypatch)
    _bound_work_window(monkeypatch, b)
    me = task_binding.task_key()
    b.tabs = [{"selected": True, "tab_id": "t1"}, {"selected": False, "tab_id": "owner-tab"}]
    assert work_window.close_for_task(me) == {"closed": False, "reason": "holds_a_tab_not_ours",
                                              "tabs": 2, "ours": 1, "ours_noted": 1, "unnamed": 0,
                                              "page_tabs_left_out": 0, "page_tabs_known": False}
    assert not b.closed and task_binding.get(me) is None
    b2 = Browser(monkeypatch)
    _bound_work_window(monkeypatch, b2)
    assert work_window.close_for_task(me)["closed"] and b2.closed == ["500"]


# ── social_accounts: the list is the owner's only when the page names the account ──
def _accounts(monkeypatch, controls, *, confirmed=None, opens_window=False):
    from app.safety import action_authorization as aa
    from app.social import identity, pages
    from app.tools import social

    kept, closed = {}, []
    monkeypatch.setattr(aa, "confirmed", lambda p: [{"name": n, "kind": "person"} for n in (confirmed or [])])
    monkeypatch.setattr(identity, "remember_pages", lambda p, names, *_a, **_k: kept.setdefault(p, list(names)))
    me = task_binding.task_key()

    def read(url, **kw):
        if opens_window:
            work_window._WINDOWS[me] = {"handle": "500", "tabs": ["t1"]}
        return {"ok": True, "text": "你管理的粉絲專頁\n測試專頁 B", "controls": ["你管理的粉絲專頁", "測試專頁 B"]}

    monkeypatch.setattr(pages, "open_and_read", read)
    monkeypatch.setattr(pages, "read_here", lambda **kw: read(""))          # read again, same tab
    monkeypatch.setattr(social, "PAGE_SETTLE_S", 0.0)
    monkeypatch.setattr(rr, "page_controls", lambda: controls)
    monkeypatch.setattr(work_window, "close_for_task", lambda t: (closed.append(t), work_window._WINDOWS.pop(t, None)))
    out = social._accounts({"platform": "facebook"})
    return out, kept, closed


def test_the_list_is_kept_when_the_page_names_the_confirmed_account(monkeypatch):
    out, kept, _ = _accounts(monkeypatch, [{"role": "button", "name": "王小明，在想些什麼？"}], confirmed=["王小明"])
    assert out.success and out.verified and kept.get("facebook") == ["測試專頁 B"]


@pytest.mark.parametrize("controls, confirmed, status", [
    ([{"role": "button", "name": "王小明的大頭貼照"}], ["王小明"], "weak_ok"),
    ([{"role": "button", "name": "陳大華，在想些什麼？"}], ["王小明"], "mismatch"),
    ([{"role": "button", "name": "設定"}], ["王小明"], "unknown"),
    # nothing confirmed yet: a name on the list alone is not offered; the account's own profile is
    # read for the one question (2026-12-06) - the stand-in /me here names nobody
    ([{"role": "button", "name": "王小明，在想些什麼？"}], [], "unknown"),
])
def test_an_account_not_named_or_not_confirmed_keeps_nothing(monkeypatch, controls, confirmed, status):
    out, kept, _ = _accounts(monkeypatch, controls, confirmed=confirmed)
    assert out.success and not out.verified and not kept
    assert out.data["account"]["status"] == status and out.data["pages_unconfirmed"] == ["測試專頁 B"]
    assert "還沒記成你的粉專" in out.summary


def test_a_work_window_opened_for_the_read_stays_the_tasks_until_the_task_ends(monkeypatch):
    """Closed mid-task, the next step of the same task opened a second work window, left open
    at the end (live run, 2026-12-04). The read keeps it; the task's end closes it."""
    _, _, closed = _accounts(monkeypatch, [{"role": "button", "name": "設定"}], opens_window=True)
    assert closed == [] and work_window.of(task_binding.task_key())["handle"] == "500"
