"""A read-only look at the tab the OWNER opened in their own signed-in Chrome (2026-12-04).

The owner's main Chrome is already signed in to Facebook; M9-C's own profile made them sign
in again. In this mode the owner puts the approved page in front themselves; 小言 picks that
window by the P0d/P0e rules, binds the selected tab's own identity, checks the address, and
reads - checking window, tab and address again before every read. Nothing is opened,
switched, sized or pressed. Offline: stand-in screens and the fake desktop of the P0 tests;
no real browser, no AI.
"""

from __future__ import annotations

import contextlib

import pytest

from app.browser import runtime_router as rr
from app.social import identity, observation
from app.tools import results
from tests.unit.test_browser_target_binding_p0 import desk  # noqa: F401 - `desk` is a fixture

PAGES_URL = "https://www.facebook.com/pages/?category=your_pages"
SAMPLE_PAGE = "測試專頁 B｜在地生活指南"


def _grant(**kw):
    args = dict(platform="facebook", kind="profile", destination_name="我的個人帳號", url=PAGES_URL,
                identity="王小明", minutes=10, level="look", acknowledged=list(observation.PERSONAL_ACKS),
                account_kind=observation.PERSONAL, look_for_pages=[SAMPLE_PAGE], where=observation.OWNER_TAB)
    args.update(kw)
    return observation.grant(**args)


def _screen(*, who="王小明的大頭貼照", pages=(SAMPLE_PAGE, "另一個專頁")):
    els = [{"role": "link", "name": "首頁"}, {"role": "button", "name": who},
           {"role": "heading", "name": "你管理的粉絲專頁"}] + [{"role": "link", "name": p} for p in pages]
    return {"url": PAGES_URL, "title": "粉絲專頁 | Facebook", "text": "你管理的粉絲專頁\n" + "\n".join(pages),
            "elements": [{**e, "ref": f"r{i}"} for i, e in enumerate(els)]}


class Tab:
    """The owner's tab as the session sees it: changeable mid-run by a test."""

    def __init__(self):
        self.tab_id, self.url, self.handle = "42.7.1", "https://facebook.com/pages/?category=your_pages", "77"

    def now(self, handle):
        return {"tab_id": self.tab_id, "url": self.url, "reason": ""}


def _run(consent, monkeypatch, *, tab=None, screen=None, change_after_reads=None, change=None):
    monkeypatch.setenv(observation.REAL_ENV, "1")
    tab = tab or Tab()
    kept: dict = {}
    monkeypatch.setattr(identity, "remember_pages", lambda platform, names, *_a, **_k: kept.setdefault(platform, list(names)))
    monkeypatch.setattr(rr, "_window_we_work_in", lambda: {"window_handle": tab.handle})
    s = observation.start(consent["id"])
    calls: list[str] = []
    scopes: list[dict] = []
    reads = [0]

    @contextlib.contextmanager
    def window():
        yield {"ok": True, "handle": tab.handle, "tab_id": tab.tab_id}

    def dispatch(tool, args):
        calls.append(tool)
        reads[0] += 1
        if change_after_reads is not None and reads[0] == change_after_reads:
            change(tab)
        return results.ok("", {})

    def observe(guard, handle, c, evidence, step):
        guard("browser_snapshot", {})
        guard("browser_read_page", {})
        guard("browser_snapshot", {})
        scopes.append({"kept_as_is": rr.window_kept_as_is(), "picture": rr.picture_model_allowed(),
                       "press_checks_skipped": rr._press_checks_step_aside()})
        return screen or _screen()

    out = observation.run(s["id"], dispatch=dispatch, window=window, observe=observe, tab_now=tab.now)
    return out, calls, kept, scopes


# ── the consent ──────────────────────────────────────────────────────────────────
def test_the_owners_tab_is_only_for_a_personal_read_only_consent():
    c = _grant()
    assert c["where"] == "owner_tab" and c["level"] == "look" and c["url"] == PAGES_URL
    with pytest.raises(ValueError, match="本人帳號"):
        observation.grant(platform="facebook", kind="profile", destination_name="x", url="https://www.facebook.com/",
                          identity="測試", acknowledged=list(observation.REQUIRED_ACKS), where=observation.OWNER_TAB)
    with pytest.raises(ValueError):
        _grant(where="somewhere")
    assert observation.consent_problem({**c, "account_kind": "test",
                                        "acknowledged": list(observation.REQUIRED_ACKS)})


def test_the_test_account_mode_is_unchanged():
    c = observation.grant(platform="facebook", kind="profile", destination_name="x", url="https://www.facebook.com/",
                          identity="測試帳號", acknowledged=list(observation.REQUIRED_ACKS))
    assert c["where"] == "own_profile" and c["account_kind"] == "test"
    assert observation.STEPS["look"] == ["open", "look"]


# ── a run in the owner's tab ─────────────────────────────────────────────────────
def test_the_selected_tab_is_read_and_nothing_else_is_done(monkeypatch):
    out, calls, kept, scopes = _run(_grant(), monkeypatch)
    assert out["state"] == "finished", out["hold_reasons"]
    assert out["steps"] == ["check_tab", "look"] and out["done"] == ["check_tab", "look"]
    assert set(calls) <= {"browser_snapshot", "browser_read_page"}           # no open, no switch, no press
    assert scopes and all(s == {"kept_as_is": True, "picture": False, "press_checks_skipped": False} for s in scopes)
    found = out["findings"][0]
    assert found["pages_unconfirmed"] is True and found["looked_for"][0]["listed"] is True
    assert "facebook" not in kept                                            # not the owner's Pages yet


def test_an_address_that_is_not_the_approved_page_stops_before_reading(monkeypatch):
    tab = Tab()
    tab.url = "https://www.facebook.com/me"
    out, calls, kept, _ = _run(_grant(), monkeypatch, tab=tab)
    assert out["state"] == "held" and out["hold_reasons"] == ["not_the_approved_page"] and not calls


@pytest.mark.parametrize("change, reason", [
    (lambda t: setattr(t, "tab_id", "42.7.9"), "tab_changed"),
    (lambda t: setattr(t, "url", "https://www.facebook.com/pages/?category=invites"), "not_the_approved_page"),
    (lambda t: setattr(t, "handle", "88"), "window_changed"),
])
def test_a_tab_window_or_address_that_changes_mid_run_stops_the_next_read(monkeypatch, change, reason):
    tab = Tab()
    out, calls, kept, _ = _run(_grant(), monkeypatch, tab=tab, change_after_reads=1,
                               change=lambda t: (change(t), monkeypatch.setattr(
                                   rr, "_window_we_work_in", lambda: {"window_handle": "77"}) if reason != "window_changed"
                                   else None))
    assert out["state"] == "held" and any(reason in h for h in out["hold_reasons"]), out["hold_reasons"]
    assert len(calls) == 1 and "facebook" not in kept


def test_a_consent_revoked_mid_run_stops_the_next_read(monkeypatch):
    c = _grant()
    out, calls, _, _ = _run(c, monkeypatch, change_after_reads=1, change=lambda t: observation.revoke(c["id"]))
    assert out["state"] == "held" and any("consent" in h for h in out["hold_reasons"]) and len(calls) == 1


def test_an_expired_or_missing_consent_never_starts(monkeypatch):
    monkeypatch.setenv(observation.REAL_ENV, "1")
    c = _grant(now=1.0)
    assert observation.consent_problem(c)                       # expired long ago
    with pytest.raises(PermissionError):
        observation.start(c["id"])
    monkeypatch.delenv(observation.REAL_ENV)
    assert "還沒開放" in observation.consent_problem(_grant())


def test_an_unconfirmed_account_holds_and_keeps_nothing(monkeypatch):
    out, _, kept, _ = _run(_grant(), monkeypatch, screen=_screen(who="設定"))
    assert out["state"] == "held" and "facebook" not in kept


def test_no_window_the_owner_put_in_front_holds(monkeypatch):
    monkeypatch.setenv(observation.REAL_ENV, "1")
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": False, "reason": "several_windows_none_in_front"})
    s = observation.start(_grant()["id"])
    out = observation.run(s["id"], dispatch=lambda t, a: results.ok("", {}), observe=lambda *a: _screen(),
                          tab_now=Tab().now)
    assert out["state"] == "held" and "several_windows_none_in_front" in out["hold_reasons"][0]


def test_the_guard_refuses_everything_but_reading_in_the_owners_tab():
    g = observation.ReadOnlyGuard(lambda t, a: results.ok(""), host="www.facebook.com", level="look",
                                  exact_url=PAGES_URL, may_open=False, before_read=lambda: "")
    for tool, args in [("browser_open_new_tab", {"url": PAGES_URL}), ("browser_switch_tab", {"index": 1}),
                       ("browser_navigate", {"url": PAGES_URL}), ("browser_click", {"target_ref": "r1"}),
                       ("browser_type", {"text": "x"}), ("browser_press_key", {"key": "Escape"}),
                       ("browser_bring_to_front", {}), ("browser_scroll", {"direction": "down"}),
                       ("browser_close_tab", {"title": "x"}), ("browser_commit_action", {})]:
        with pytest.raises(observation.ActionRefused):
            g(tool, args)
    g("browser_snapshot", {})
    g("browser_read_page", {})


# ── the window: chosen as P0d/P0e choose it, never sized, never started ──────────
def test_the_owners_window_is_chosen_from_the_screen_and_left_as_it_is(desk, monkeypatch):
    desk.add("101", pid=11, url=PAGES_URL, title="粉絲專頁 | Facebook")
    bound = []

    def no_input(*a, **k):
        raise AssertionError("input sent to the owner's browser")

    for target, name in [(rr.uia, "maximize"), (rr.uia, "press"), (rr.uia, "type_text"),
                         (rr.uia, "click_at"), (rr.uia, "open_url"), (rr.subprocess, "Popen")]:
        if hasattr(target, name):
            monkeypatch.setattr(target, name, no_input)
    with observation._owner_tab(lambda h: (bound.append(h), {"tab_id": "9.9", "url": PAGES_URL, "reason": ""})[1]) as win:
        assert win == {"ok": True, "handle": "101", "tab_id": "9.9"} and bound == ["101"]
        assert not desk.clicks
    from app.browser import task_binding

    assert task_binding.get(task_binding.task_key()) is None              # released after the session


def test_kept_as_is_never_maximizes_and_never_starts_a_browser(monkeypatch):
    from app.browser import window_choice

    monkeypatch.setattr(rr.uia, "maximize", lambda h: (_ for _ in ()).throw(AssertionError("maximized")))
    monkeypatch.setattr(rr, "_window_state", lambda h: {"maximized": False})
    with rr.keep_window_as_is():
        assert rr._maximize_normal_window("5")["skipped"] == "owner_window_kept_as_is"
        monkeypatch.setattr(window_choice, "decide", lambda: {"window": None, "how": "none", "count": 0,
                                                              "on_desktop": 0, "set_aside": {}})
        monkeypatch.setattr(rr.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("started")))
        out = rr._ensure_normal_window()
        assert not out["ok"] and out["reason"] == "no_normal_browser_available"
    assert not rr.window_kept_as_is()


# ── what is read about the tabs ──────────────────────────────────────────────────
def test_only_the_selected_tab_is_identified_and_no_other_tab_name_is_kept(monkeypatch):
    from app.browser import windows_uia_bridge as bridge

    monkeypatch.setattr(bridge, "tab_items_for_window", lambda h: {"elements": [
        {"name": "網路銀行 - 我的帳戶", "selected": False, "tab_id": "1.1"},
        {"name": "粉絲專頁 | Facebook", "selected": True, "tab_id": "1.2"},
        {"name": "病歷查詢", "selected": False, "tab_id": "1.3"}]})
    monkeypatch.setattr(bridge, "address_bar_url", lambda h: {"url": "https://facebook.com/pages/?category=your_pages"})
    now = observation._tab_now("77")
    assert now == {"tab_id": "1.2", "url": "https://facebook.com/pages/?category=your_pages", "reason": ""}
    assert "網路銀行" not in repr(now) and "病歷" not in repr(now)
    monkeypatch.setattr(bridge, "tab_items_for_window", lambda h: {"elements": [
        {"name": "a", "selected": True, "tab_id": "1"}, {"name": "b", "selected": True, "tab_id": "2"}]})
    assert observation._tab_now("77")["reason"] == "tab_unknown"


@pytest.mark.parametrize("url, same", [
    ("https://facebook.com/pages/?category=your_pages", True),
    ("https://www.facebook.com/pages/?category=your_pages#x", True),
    ("https://www.facebook.com/pages/?category=your_pages&ref=bookmarks", False),
    ("https://m.facebook.com/pages/?category=your_pages", False),
    ("https://www.facebook.com/pages/creation/", False),
    ("http://evil.example/www.facebook.com/pages/?category=your_pages", False),
])
def test_the_address_must_be_the_approved_page(url, same):
    assert observation._same_address(url, PAGES_URL) is same


def test_the_session_record_holds_no_other_tab_and_no_owner_name(monkeypatch):
    out, _, _, _ = _run(_grant(), monkeypatch)
    text = repr(out)
    assert "王小明" not in text and "網路銀行" not in text and "42.7.1" not in text


# ── the owner's confirmation ─────────────────────────────────────────────────────
def test_the_pages_become_the_owners_only_after_the_owner_confirms_the_account(monkeypatch):
    out, _, kept, _ = _run(_grant(), monkeypatch)
    assert "facebook" not in kept
    with pytest.raises(PermissionError):
        observation.confirm_pages(out["id"], account_confirmed=False)
    with pytest.raises(PermissionError):
        observation.confirm_pages(out["id"], account_confirmed=True, by="model")
    done = observation.confirm_pages(out["id"], account_confirmed=True)
    assert done["ok"] and SAMPLE_PAGE in kept["facebook"]
    after = observation.get_session(out["id"])
    assert after["pages_confirmed"]["by"] == "owner" and not any(f.get("pages_unconfirmed") for f in after["findings"])


def test_a_test_account_session_needs_no_confirmation_step(monkeypatch):
    monkeypatch.setenv(observation.REAL_ENV, "1")
    c = observation.grant(platform="facebook", kind="profile", destination_name="x",
                          url="https://www.facebook.com/", identity="測試帳號",
                          acknowledged=list(observation.REQUIRED_ACKS))
    s = observation.start(c["id"])
    with pytest.raises(PermissionError):
        observation.confirm_pages(s["id"], account_confirmed=True)
