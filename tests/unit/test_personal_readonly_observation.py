"""The owner's OWN Facebook account, looked at read only (2026-12-04).

M9-C's consent says 「這是測試帳號」; looking at the owner's personal Pages list or the
Page-creation form needs its own, narrower consent - never the test one with a box ticked
falsely. Offline: stand-in screens and a stand-in tool dispatch; nothing is opened, no AI is
called, Facebook is never reached.
"""

from __future__ import annotations

import contextlib
import inspect

import pytest

from app.browser import runtime_router
from app.social import identity, observation
from app.tools import results

PAGES_URL = "https://www.facebook.com/pages/?category=your_pages"
FORM_URL = "https://www.facebook.com/pages/creation/"
P_ACKS = list(observation.PERSONAL_ACKS)
SAMPLE_PAGE = "測試專頁 B｜在地生活指南"


def _personal(**kw):
    args = dict(platform="facebook", kind="profile", destination_name="我的個人帳號", url=PAGES_URL,
                identity="王小明", minutes=10, level="look", acknowledged=P_ACKS,
                account_kind=observation.PERSONAL, look_for_pages=[SAMPLE_PAGE])
    args.update(kw)
    return observation.grant(**args)


# ── the consent itself ───────────────────────────────────────────────────────────
def test_a_personal_consent_names_account_pages_purpose_retention_duration_and_stops():
    c = _personal(minutes=60)
    assert c["account_kind"] == "owner_personal" and c["identity"] == "王小明"
    assert c["allowed_urls"] == [PAGES_URL] and c["purpose"] == "managed_pages" and c["purpose_text"]
    assert c["level"] == "look" and c["kind"] == "profile"
    assert c["expires_at"] - c["granted_at"] == 60 * observation.PERSONAL_MAX_MINUTES     # capped at 15
    assert "欄位裡的值" in c["retained"] and c["stop_when"] and "建立粉絲專頁" in c["may_not"]
    assert c["look_for_pages"] == [SAMPLE_PAGE]
    assert "test_account" not in c["acknowledged"]


@pytest.mark.parametrize("url", [
    "https://www.facebook.com/",                                   # the feed
    "https://www.facebook.com/me",                                 # the profile
    "https://www.facebook.com/pages/?category=invites",
    "https://www.facebook.com/settings",
    "https://www.facebook.com/pages/creation/?ref=x",
    "http://127.0.0.1:8899/fb",                                    # not even a local page
])
def test_a_personal_consent_is_only_for_the_approved_pages(url):
    with pytest.raises(ValueError, match="指定的頁面"):
        _personal(url=url)


def test_a_personal_consent_cannot_click_or_open_a_composer():
    with pytest.raises(ValueError, match="只看"):
        _personal(level="look_and_open_composer")


def test_the_personal_account_is_never_called_a_test_account():
    with pytest.raises(ValueError, match="測試帳號"):
        _personal(acknowledged=P_ACKS + ["test_account"])
    with pytest.raises(ValueError, match="還沒勾選"):
        _personal(acknowledged=[a for a in P_ACKS if a != "read_only_only"])
    with pytest.raises(ValueError):
        _personal(account_kind="something_else")


def test_the_test_account_consent_is_unchanged():
    test_acks = list(observation.REQUIRED_ACKS)
    with pytest.raises(ValueError, match="還沒勾選"):
        # the personal acknowledgements do not stand in for the test-account one
        observation.grant(platform="facebook", kind="profile", destination_name="x", url=PAGES_URL,
                          identity="王小明", acknowledged=P_ACKS)
    c = observation.grant(platform="facebook", kind="profile", destination_name="x",
                          url="https://www.facebook.com/", identity="測試帳號", acknowledged=test_acks)
    assert c["account_kind"] == "test" and "allowed_urls" not in c
    assert c["expires_at"] - c["granted_at"] == 15 * 60


def test_a_consent_changed_by_hand_is_refused_at_start(monkeypatch):
    monkeypatch.setenv(observation.REAL_ENV, "1")
    c = _personal()
    assert observation.consent_problem(c) == ""
    for change in ({"url": "https://www.facebook.com/me"}, {"level": "look_and_open_composer"},
                   {"expires_at": c["granted_at"] + 3600},
                   {"acknowledged": [a for a in P_ACKS if a != "read_only_only"]}):
        assert observation.consent_problem({**c, **change}), change
    # a test consent without its test-account acknowledgement, or of no known kind
    t = {**c, "account_kind": "test", "acknowledged": list(observation.PERSONAL_ACKS)}
    assert observation.consent_problem(t)
    assert observation.consent_problem({**c, "account_kind": "x"})


def test_real_facebook_stays_closed_without_the_switch(monkeypatch):
    monkeypatch.delenv(observation.REAL_ENV, raising=False)
    c = _personal()
    assert "還沒開放" in observation.consent_problem(c)
    with pytest.raises(PermissionError):
        observation.start(c["id"])


# ── the guard ────────────────────────────────────────────────────────────────────
def _guard():
    return observation.ReadOnlyGuard(lambda t, a: results.ok(""), host="www.facebook.com", level="look",
                                     exact_url=PAGES_URL)


@pytest.mark.parametrize("tool, args", [
    ("browser_open_new_tab", {"url": "https://www.facebook.com/"}),
    ("browser_open_new_tab", {"url": "https://www.facebook.com/pages/creation/"}),
    ("browser_open_new_tab", {"url": "https://www.facebook.com/me"}),
    ("browser_navigate", {"url": PAGES_URL}),
    ("browser_click", {"target_ref": "r1"}),
    ("browser_type", {"target_ref": "r1", "text": "x"}),
    ("browser_steps", {"steps": []}),
    ("browser_press_key", {"key": "Escape"}),
    ("browser_press_key", {"key": "Enter"}),
    ("browser_select_option", {"target_ref": "r1", "option": "軟體"}),
    ("browser_set_field", {"target_ref": "r1", "value": "x"}),
    ("browser_find_primary_commit_action", {}),
    ("browser_commit_action", {"target_ref": "r1"}),
    ("browser_upload_file", {"path": "C:/x.png"}),
    ("browser_observe_visual", {}),
    ("desktop_type_text", {"text": "x"}),
])
def test_a_personal_session_cannot_go_anywhere_else_or_change_anything(tool, args):
    g = _guard()
    with pytest.raises(observation.ActionRefused):
        g(tool, args)


def test_a_personal_session_reads_and_opens_only_its_page():
    g = _guard()
    g("browser_open_new_tab", {"url": PAGES_URL})
    g("browser_open_new_tab", {"url": PAGES_URL + "#top"})
    g("browser_snapshot", {})
    g("browser_read_page", {})
    assert [c["tool"] for c in g.calls] == ["browser_open_new_tab", "browser_open_new_tab",
                                             "browser_snapshot", "browser_read_page"]
    assert g.calls[2]["args"]["want_vision"] is False                  # never a picture model


# ── sessions on stand-in screens ─────────────────────────────────────────────────
def _pages_screen(*, who: str = "王小明的大頭貼照", pages=(SAMPLE_PAGE, "另一個專頁"), strong: str = ""):
    els = [{"role": "link", "name": "首頁"}, {"role": "button", "name": who},
           {"role": "heading", "name": "你管理的粉絲專頁"}]
    els += [{"role": "link", "name": p} for p in pages]
    if strong:
        els.append({"role": "text", "name": strong})
    return {"url": PAGES_URL, "title": "粉絲專頁 | Facebook", "text": "你管理的粉絲專頁\n" + "\n".join(pages),
            "elements": [{**e, "ref": f"r{i}"} for i, e in enumerate(els)]}


def _run(consent, screen, monkeypatch, *, owns=lambda: True):
    monkeypatch.setenv(observation.REAL_ENV, "1")
    kept: dict = {}
    monkeypatch.setattr(identity, "remember_pages", lambda platform, names, *_a, **_k: kept.setdefault(platform, list(names)))
    s = observation.start(consent["id"])
    calls: list[str] = []
    no_picture: list[bool] = []

    @contextlib.contextmanager
    def window():
        yield {"ok": True, "handle": "7"}

    def observe(guard, handle, c, evidence, step):
        guard("browser_snapshot", {})
        guard("browser_read_page", {})
        no_picture.append(not runtime_router.picture_model_allowed())
        return screen

    def dispatch(tool, args):
        calls.append(tool)
        return results.ok("", {})

    # The address bar is a stand-in too: it shows the address the owner approved.
    out = observation.run(s["id"], dispatch=dispatch, window=window, observe=observe, owns_window=owns,
                          address_now=lambda: consent["url"])
    return out, calls, kept, no_picture


def test_the_managed_pages_list_is_read_and_the_asked_page_is_looked_for(monkeypatch):
    out, calls, kept, no_picture = _run(_personal(), _pages_screen(), monkeypatch)
    assert out["state"] == "finished", out["hold_reasons"]
    assert set(calls) <= {"browser_open_new_tab", "browser_snapshot", "browser_read_page"}
    assert no_picture and all(no_picture)
    found = out["findings"][0]
    # read and looked for, but not the owner's Pages until the owner confirms the account
    assert "facebook" not in kept and found["pages_unconfirmed"] is True
    assert found["looked_for"][0]["listed"] is True
    assert "王小明" not in repr(out)                       # the owner's name is masked in the record


def test_a_page_missing_from_the_list_is_not_called_deleted(monkeypatch):
    out, _, _, _ = _run(_personal(), _pages_screen(pages=("另一個專頁",)), monkeypatch)
    item = out["findings"][0]["looked_for"][0]
    assert item["listed"] is False and "不代表已經永久刪除" in item["note"]
    empty, _, _, _ = _run(_personal(), _pages_screen(pages=()), monkeypatch)
    assert empty["findings"][0]["looked_for"][0]["listed"] is False


def test_an_account_nobody_can_name_holds_and_its_pages_are_not_kept(monkeypatch):
    out, calls, kept, _ = _run(_personal(), _pages_screen(who="設定"), monkeypatch)
    assert out["state"] == "held" and "facebook" not in kept
    assert "browser_click" not in calls


def test_another_account_signed_in_holds_and_its_pages_are_not_kept(monkeypatch):
    out, _, kept, _ = _run(_personal(), _pages_screen(who="設定", strong="目前身分：陳大華"), monkeypatch)
    assert out["state"] == "held" and "facebook" not in kept


def test_a_window_that_is_not_its_own_stops_the_session(monkeypatch):
    c = _personal()
    monkeypatch.setenv(observation.REAL_ENV, "1")
    s = observation.start(c["id"])

    @contextlib.contextmanager
    def window():
        yield {"ok": True, "handle": "7"}

    out = observation.run(s["id"], dispatch=lambda t, a: results.ok("", {}), window=window,
                          observe=lambda *a: _pages_screen(), owns_window=lambda: False)
    assert out["state"] == "held" and out["hold_reasons"] == ["window_not_ours"]


def test_the_creation_form_is_recorded_without_any_value(monkeypatch):
    form = {"url": FORM_URL, "title": "建立粉絲專頁 | Facebook", "text": "",
            "elements": [{"ref": "r9", "role": "link", "name": "首頁"},
                         {"ref": "r0", "role": "button", "name": "王小明的大頭貼照"},
                         {"ref": "r1", "role": "edit", "name": "粉絲專頁名稱（必填）", "value": "某某"},
                         {"ref": "r2", "role": "combobox", "name": "類別（必填）", "value": ""},
                         {"ref": "r3", "role": "button", "name": "建立粉絲專頁"}]}
    out, calls, _, _ = _run(_personal(url=FORM_URL, look_for_pages=[]), form, monkeypatch)
    assert "browser_click" not in calls and "browser_type" not in calls
    f = [x for x in out["findings"] if "form" in x][0]["form"]
    assert f["create_controls"] == ["建立粉絲專頁"] and f["creation_check"] == "selection_unverified"
    assert "某某" not in repr(out)


def test_the_observation_never_grants_or_confirms_anything():
    src = inspect.getsource(observation)
    for forbidden in ("aa.grant(", "aa.confirm(", "action_authorization.grant", "action_authorization.confirm",
                      "permissions.", "browser_commit_action", "browser_type", "browser_upload_file"):
        assert forbidden not in src, forbidden
