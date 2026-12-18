"""The first authorization of a social account is ONE explicit yes (owner, 2026-12-06).

Before: the account check offered the screen's account, the owner had to SAY
「確認這是我的帳號」, and then safety asked again - two answers. Now:

* the check reads the account at its own profile and offers it (`offer_confirmation`);
* the model calls social_accounts confirm at once and safety asks the ONE question, which shows
  the account, what it was read from, and what the yes covers (and does not);
* in a Page-making turn the turn waits on that question - nothing else runs, not even the form;
* after the yes, every later check compares the profile and the acting name by itself, no
  question; another account, an unclear identity or another identity (a Page) asks again or stops;
* being signed in is never the authorization: nothing is kept without the yes.

The real loop, safety, executor, account check and binding run; the Facebook pages are stand-ins
(Chrome's UIA shape of /me). Made-up names; nothing is opened, no model is called.
"""

from __future__ import annotations

import pytest

from app.agent import cancellation, confirmation, loop, progress, safety, turn_context
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.browser import task_binding, work_window
from app.safety import action_authorization as aa
from app.social import identity, pages
from app.tools import registry, results, social
from tests.unit.test_account_first_confirm_then_auto_check import ME, ME_OTHER, NAME, OTHER, _comment_box
from tests.unit.test_profile_composer_whole_page import _button, _furniture, _page

CONV = "one-consent"
MAKE_PAGE = "自己打開我已經登入的 Facebook，確認帳號以後幫我建立粉絲專頁「測試小店」"
_REAL_DISPATCH = registry.dispatch

CHECK = ProviderResponse(tool_calls=[ToolCall("social_accounts", {"platform": "facebook", "action": "list"}, "c1")])
CONFIRM = ProviderResponse(tool_calls=[ToolCall("social_accounts", {"platform": "facebook", "action": "confirm",
                                                                    "name": NAME}, "c2")])
OPEN_FORM = ProviderResponse(tool_calls=[ToolCall("browser_navigate", {"url": "https://www.facebook.com/pages/create/"},
                                                  "c3")])
TYPE_NAME = ProviderResponse(tool_calls=[ToolCall("browser_type", {"target_ref": "page:0:1", "text": "測試小店"}, "c4")])


@pytest.fixture(autouse=True)
def _clean():
    from app.db import database

    database.init_db()
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    aa.reset_for_tests()
    yield
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    aa.reset_for_tests()
    turn_context.set_owner_text("")


def _facebook(monkeypatch, *extra, address=ME):
    """/me in the task's own work tab, as Chrome reports it: comment boxes naming who acts."""
    with cancellation.task_scope(CONV):
        _page(monkeypatch, _furniture() + list(extra or (_comment_box(NAME, 30), _comment_box(NAME, 31))),
              address=address)
    page = {"ok": True, "text": "你管理的粉絲專頁 建立粉絲專頁", "controls": [], "title": "Facebook"}
    monkeypatch.setattr(pages, "open_and_read", lambda url, **kw: dict(page))
    monkeypatch.setattr(pages, "read_here", lambda **kw: dict(page))
    monkeypatch.setattr(identity, "remember_pages", lambda p, names, *a, **k: list(names))
    monkeypatch.setattr(social, "PAGE_SETTLE_S", 0.0)


def _dispatch(monkeypatch):
    ran: list[str] = []

    def dispatch(name, arguments=None, *a, **k):
        ran.append(name)
        if name == "social_accounts":
            return _REAL_DISPATCH(name, arguments, *a, **k)
        return results.ok("ok", {}, executed=True, verified=True)

    monkeypatch.setattr(registry, "dispatch", dispatch)
    return ran


def _turn(responses, said=MAKE_PAGE):
    return loop.run_tool_loop(ScriptedProvider(responses), said, conversation_id=CONV)


def _yes(responses, approved=True):
    pending = confirmation.by_conversation(CONV)
    assert pending is not None
    task_binding.new_request(CONV)                    # the answer is a later turn
    aa.new_request(CONV)
    return loop.resume_with_confirmation(pending, ScriptedProvider(responses), approved=approved)


# 1. the first time: ONE question, showing the account, the evidence and the scope
def test_the_first_time_is_one_question_showing_the_account_and_what_it_covers(monkeypatch):
    _facebook(monkeypatch)
    ran = _dispatch(monkeypatch)
    res = _turn([CHECK, CONFIRM])
    assert res["status"] == progress.WAITING_CONFIRMATION, res
    asked = res["confirmation"]["summary"]
    for part in (NAME, "畫面上讀到", "個人檔案", "使用者名稱", "授權範圍", "不用再問你",
                 "停下來再問你", "不代表允許發文"):
        assert part in asked, (part, asked)
    assert ran == ["social_accounts"]                 # nothing else ran while it waits
    assert aa.confirmed("facebook") == []             # signed in is not authorized: nothing kept yet

    # the one yes binds it; the turn goes on, checks again by itself and only then acts
    res = _yes([CHECK, OPEN_FORM, TYPE_NAME, ProviderResponse(text="名稱填好了。")])
    rows = aa.confirmed("facebook")
    assert len(rows) == 1 and rows[0]["name"] == NAME and rows[0]["profile_key"].startswith("p1:")
    assert ran == ["social_accounts", "social_accounts", "social_accounts", "browser_navigate", "browser_type"]
    assert res["status"] != progress.WAITING_CONFIRMATION        # no second question


def test_a_numeric_id_profile_is_named_as_such_in_the_question(monkeypatch):
    _facebook(monkeypatch, address="https://www.facebook.com/profile.php?id=100012345")
    _dispatch(monkeypatch)
    res = _turn([CHECK, CONFIRM])
    assert "數字編號" in res["confirmation"]["summary"]


# 2. no yes, nothing kept
def test_a_no_keeps_nothing(monkeypatch):
    _facebook(monkeypatch)
    _dispatch(monkeypatch)
    _turn([CHECK, CONFIRM])
    _yes([ProviderResponse(text="好，不記。")], approved=False)
    assert aa.confirmed("facebook") == []


# 3. while the question waits, nothing else runs - not even the form
def test_before_the_yes_the_form_is_not_opened(monkeypatch):
    _facebook(monkeypatch)
    ran = _dispatch(monkeypatch)
    res = _turn([CHECK, OPEN_FORM, CONFIRM])
    assert ran == ["social_accounts"] and res["status"] == progress.WAITING_CONFIRMATION


# 4. a question written in words is sent back to the one local question
def test_a_question_in_words_is_turned_into_the_one_question(monkeypatch):
    _facebook(monkeypatch)
    _dispatch(monkeypatch)
    res = _turn([CHECK, ProviderResponse(text=f"畫面上登入的是「{NAME}」，這是你的帳號嗎？"), CONFIRM])
    assert res["status"] == progress.WAITING_CONFIRMATION
    assert "畫面上讀到" in res["confirmation"]["summary"]


def test_outside_a_page_making_turn_the_offer_is_asked_once_too(monkeypatch):
    _facebook(monkeypatch)
    ran = _dispatch(monkeypatch)
    res = _turn([CHECK, ProviderResponse(text="讀到了你管理的粉絲專頁。"), CONFIRM], said="打開 Facebook 看我管理哪些粉絲專頁")
    assert res["status"] == progress.WAITING_CONFIRMATION and ran == ["social_accounts"]


# 5. afterwards: checked by itself, no question
def test_after_the_yes_a_later_turn_checks_by_itself_and_never_asks(monkeypatch):
    _facebook(monkeypatch)
    _dispatch(monkeypatch)
    _turn([CHECK, CONFIRM])
    _yes([ProviderResponse(text="記下了。")])
    aa.new_request(CONV)
    turn_context.set_owner_text("")
    ran = _dispatch(monkeypatch)
    res = _turn([CHECK, OPEN_FORM, TYPE_NAME, ProviderResponse(text="名稱填好了。")])
    assert res["status"] != progress.WAITING_CONFIRMATION and ran == ["social_accounts", "browser_navigate",
                                                                        "browser_type"]
    assert turn_context.account_check("facebook") == "ok"


# 6. another account later: stopped and asked once again; a different acting name too
@pytest.mark.parametrize("address, name", [(ME_OTHER, NAME), (ME, OTHER)])
def test_another_account_or_name_later_is_asked_again(monkeypatch, address, name):
    _facebook(monkeypatch)
    _dispatch(monkeypatch)
    _turn([CHECK, CONFIRM])
    _yes([ProviderResponse(text="記下了。")])
    aa.new_request(CONV)
    _facebook(monkeypatch, _comment_box(name, 40), address=address)
    ran = _dispatch(monkeypatch)
    again = ProviderResponse(tool_calls=[ToolCall("social_accounts", {"platform": "facebook", "action": "confirm",
                                                                      "name": name}, "c9")])
    res = _turn([CHECK, OPEN_FORM, again])
    assert res["status"] == progress.WAITING_CONFIRMATION and ran == ["social_accounts"]
    assert name in res["confirmation"]["summary"] and "畫面上讀到" in res["confirmation"]["summary"]


# 7. an identity that is unclear is never offered: the Page-making turn stops
@pytest.mark.parametrize("elements", [
    (_comment_box(NAME, 30), _comment_box(OTHER, 31)),                          # two acting identities
    (_comment_box(NAME, 30), _button(f"以{NAME}的身分留言，切換身分", rid=31)),     # the identity offers a switch
    (_button("在想些什麼？", rid=60),),                                          # nobody named as acting
])
def test_an_unclear_identity_is_never_offered_and_the_turn_stops(monkeypatch, elements):
    _facebook(monkeypatch, *elements)
    ran = _dispatch(monkeypatch)
    res = _turn([CHECK, CONFIRM, OPEN_FORM])
    assert res["status"] == progress.PARTIAL and ran == ["social_accounts"]
    assert "沒有打開建立表單" in res["friendly_message"]
    assert aa.confirmed("facebook") == []


# 8. a Page as the acting identity is not what the yes covers; a name alone is never the yes
def test_a_page_identity_or_a_bare_name_is_not_the_screens_account(monkeypatch):
    _facebook(monkeypatch)
    _dispatch(monkeypatch)
    turn_context.set_owner_text(MAKE_PAGE)
    v = safety.evaluate("social_accounts", {"platform": "facebook", "action": "confirm", "name": NAME})
    assert not v["allow"] and v["reason"] == "account_named_for_checking"   # no check read it this turn
    with cancellation.task_scope(CONV):
        social._accounts({"platform": "facebook"})
        page = safety.evaluate("social_accounts", {"platform": "facebook", "action": "confirm",
                                                   "name": "測試小店", "as": "page"})
    assert "畫面上讀到" not in str(page.get("summary") or "")


# 9. the P0 rules stay: before any check the form is not filled
def test_before_any_check_nothing_on_the_page_is_filled(monkeypatch):
    turn_context.set_owner_text(MAKE_PAGE)
    v = safety.evaluate("browser_type", {"target_ref": "page:0:1", "text": "測試小店"})
    assert not v["allow"] and v["reason"] == "account_not_verified"
