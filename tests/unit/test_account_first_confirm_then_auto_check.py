"""The owner confirms a social account ONCE; afterwards 小言 checks it by itself (2026-12-05).

The live /me reads showed: /me opens the signed-in account's own profile (a username or a
numeric-id address), and the comment boxes on it name who acts (「以○○的身分留言」). Neither
alone is proof - a display name cannot tell two same-name accounts apart, a username can be
changed, and nothing here says which Page acts. So:

* first time: the check reads the account's own profile + the name the page says acts and
  OFFERS it; only the owner's yes to a question naming it records it, bound to that profile as
  a keyed hash (the address is never kept);
* afterwards every check compares that profile and name by itself: the same profile and name
  is ok; another profile (another account, a changed username, a same-name account), another
  name, an acting identity that is not that one person, or no profile read - stop and ask again;
* two accounts of one display name are two records, told apart by their profile;
* the owner can see and revoke what was confirmed.

Made-up names and addresses; nothing on this computer is opened, no model is called.
"""

from __future__ import annotations

import json
import logging

import pytest

from app.agent import loop, safety, turn_context
from app.browser import task_binding, work_window
from app.safety import action_authorization as aa
from app.social import identity, pages
from app.tools import social
from tests.unit.test_profile_composer_whole_page import _button, _furniture, _page
from tests.unit.test_profile_main_heading import _El

NAME = "王小明"
OTHER = "陳大華"
PAGE = "小明的店"
ME = "https://www.facebook.com/wang.xiaoming.77"
ME_OTHER = "https://www.facebook.com/wang.xiaoming.2024"
ME_ID = "https://www.facebook.com/profile.php?id=100012345"


@pytest.fixture(autouse=True)
def _clean():
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    aa.reset_for_tests()
    yield
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    aa.reset_for_tests()
    turn_context.set_owner_text("")


def _comment_box(name, rid):
    return _El(50004, f"以{name}的身分留言", top=1500, rid=rid, offscreen=True)


def _check(monkeypatch, *extra, address=ME, **kw):
    _page(monkeypatch, _furniture() + list(extra), address=address, **kw)
    check: dict = {}
    out = social._profile_account("facebook", {"ok": True, "title": "Facebook"}, check)
    return out, check


def _confirm_from_screen(name=NAME):
    return social._accounts({"platform": "facebook", "action": "confirm", "name": name, "as": "person"})


def _bind(monkeypatch, name=NAME, address=ME):
    out, _ = _check(monkeypatch, _comment_box(name, 30), _comment_box(name, 31), address=address)
    assert out["status"] in ("seen", "mismatch")      # a first account, or one beside another confirmed one
    res = _confirm_from_screen(name)
    assert res.data["bound_to_profile"] is True
    return res


# 1. first time: offered, never recorded by itself
def test_the_first_check_offers_the_screens_account_and_records_nothing(monkeypatch):
    out, check = _check(monkeypatch, _comment_box(NAME, 30), _comment_box(NAME, 31))
    assert out["status"] == "seen" and out.get("first_confirmation") is True
    assert NAME in out["note"] and "問你一次" in out["note"] and "確認這是我的帳號" not in out["note"]
    assert check["profile_read"] is True and check["acting_identity"] == "one"
    assert check["profile_match"] == "none_bound" and check["reason"] == "first_confirmation"
    assert aa.confirmed("facebook") == []                      # nothing kept until the owner says yes
    assert aa.candidate(task_binding.task_key(), "facebook", NAME)


# 2. the owner's yes binds that profile, as a keyed hash
def test_the_owners_yes_binds_the_profile_and_keeps_no_address(monkeypatch):
    res = _bind(monkeypatch)
    rows = aa.confirmed("facebook")
    assert len(rows) == 1 and rows[0]["name"] == NAME and rows[0]["profile_key"].startswith("p1:")
    stored = json.dumps(aa._store(), ensure_ascii=False)                     # noqa: SLF001
    assert "wang.xiaoming" not in stored and "facebook.com" not in stored
    assert "bound_to_profile" in res.verification_evidence
    assert aa.candidate(task_binding.task_key(), "facebook") is None          # used once


# 3. afterwards: checked by itself
def test_the_same_profile_and_name_later_is_ok_without_asking(monkeypatch):
    _bind(monkeypatch)
    out, check = _check(monkeypatch, _comment_box(NAME, 40))
    assert out["status"] == "ok" and out["confirmed_as"] == NAME and out["verified_as"] == "person"
    assert check["basis"] == "profile_identifier" and check["profile_match"] == "same"


def test_a_numeric_id_profile_is_bound_and_checked_the_same_way(monkeypatch):
    _bind(monkeypatch, address=ME_ID)
    out, _ = _check(monkeypatch, _comment_box(NAME, 40), address=ME_ID)
    assert out["status"] == "ok"
    out, check = _check(monkeypatch, _comment_box(NAME, 40), address=ME)
    assert out["status"] == "mismatch" and check["reason"] == "profile_differs"


# 4. a same-name account, or a changed username: another profile -> stop and ask
def test_a_same_name_account_with_another_profile_is_stopped(monkeypatch):
    _bind(monkeypatch)
    out, check = _check(monkeypatch, _comment_box(NAME, 40), address=ME_OTHER)
    assert out["status"] == "mismatch" and check["profile_match"] == "different"
    assert check["reason"] == "profile_differs" and "不一樣" in out["note"]
    assert aa.candidate(task_binding.task_key(), "facebook", NAME)    # offered to confirm again


# 5. the same profile, a different name the page says acts -> stop and ask
def test_the_same_profile_acting_under_another_name_is_stopped(monkeypatch):
    _bind(monkeypatch)
    out, check = _check(monkeypatch, _comment_box(OTHER, 40))
    assert out["status"] == "mismatch" and check["reason"] == "name_changed"


# 6. bound: a name alone never confirms it again
@pytest.mark.parametrize("extra, address, reason", [
    ([_comment_box(NAME, 40)], "https://www.facebook.com/me", "profile_not_read"),            # /me did not move
    ([_comment_box(NAME, 40)], "https://www.facebook.com/login/?next=%2Fme", "profile_not_read"),
    ([], ME, "no_acting_identity"),                                                           # nothing says who acts
    ([_comment_box(NAME, 40), _comment_box(PAGE, 41)], ME, "acting_identity_ambiguous"),      # a Page acting too
    ([_button(f"{NAME}，在想些什麼？", rid=50)], ME, "no_acting_identity"),                      # the composer name only
])
def test_a_bound_account_is_not_confirmed_by_a_name_alone(monkeypatch, extra, address, reason):
    _bind(monkeypatch)
    out, check = _check(monkeypatch, *extra, address=address)
    assert out["status"] == "unknown" and check["reason"] == reason
    assert check["profile_match"] == "not_read"


def test_words_in_a_post_do_not_count_as_who_acts(monkeypatch):
    _bind(monkeypatch)
    post = _El(50020, f"今天以{PAGE}的身分留言給大家", top=900, rid=60)
    out, _ = _check(monkeypatch, post, _comment_box(NAME, 40))
    assert out["status"] == "ok"


# 7. two accounts of one display name are two records
def test_two_same_name_accounts_are_told_apart_by_their_profile(monkeypatch):
    _bind(monkeypatch, address=ME)
    _bind(monkeypatch, address=ME_OTHER)
    rows = aa.confirmed("facebook")
    assert len(rows) == 2 and len({r["profile_key"] for r in rows}) == 2
    for address in (ME, ME_OTHER):
        out, _ = _check(monkeypatch, _comment_box(NAME, 40), address=address)
        assert out["status"] == "ok"
    out, check = _check(monkeypatch, _comment_box(NAME, 40), address="https://www.facebook.com/someone.else.9")
    assert out["status"] == "mismatch" and check["reason"] == "profile_differs"


# 8. a name the owner only typed never replaces or weakens a bound record
def test_a_name_only_confirmation_never_replaces_a_bound_one(monkeypatch):
    _bind(monkeypatch)
    aa.confirm("facebook", NAME)
    rows = aa.confirmed("facebook")
    assert len(rows) == 1 and rows[0].get("profile_key")


def test_a_name_only_confirmation_is_bound_once_the_profile_is_confirmed(monkeypatch):
    aa.confirm("facebook", NAME)                                 # an older, name-only confirmation
    out, check = _check(monkeypatch, _comment_box(NAME, 30))
    assert out["status"] == "seen" and check["reason"] == "confirmed_without_profile"
    _confirm_from_screen()
    rows = aa.confirmed("facebook")
    assert len(rows) == 1 and rows[0].get("profile_key")


# 9. never confirmed by the AI on its own
def test_confirming_always_asks_the_owner_and_names_the_screens_account(monkeypatch):
    _check(monkeypatch, _comment_box(NAME, 30))
    v = safety.evaluate("social_accounts", {"platform": "facebook", "action": "confirm", "name": NAME})
    assert v["allow"] and v["requires_confirmation"] and "畫面上讀到" in v["summary"]
    v = safety.evaluate("social_accounts", {"platform": "facebook", "action": "confirm", "name": OTHER})
    assert v["requires_confirmation"] and "畫面上讀到" not in v["summary"]     # not what the screen showed


def test_in_a_page_making_turn_the_screens_account_is_asked_once_and_a_name_alone_never(monkeypatch):
    turn_context.set_owner_text("自己打開 Facebook，確認登入的是不是「王小明」，一致的話幫我建立粉絲專頁")
    _check(monkeypatch, _comment_box(NAME, 30))
    v = safety.evaluate("social_accounts", {"platform": "facebook", "action": "confirm", "name": NAME})
    assert v["allow"] and v["requires_confirmation"] and "畫面上讀到" in v["summary"]   # the one question
    aa.note_candidate(task_binding.task_key(), "facebook", "", "", "")       # no screen account
    v = safety.evaluate("social_accounts", {"platform": "facebook", "action": "confirm", "name": NAME})
    assert not v["allow"] and v["reason"] == "account_named_for_checking"   # the name to check: never kept


def test_a_candidate_is_this_conversations_and_short_lived(monkeypatch):
    _check(monkeypatch, _comment_box(NAME, 30))
    task = task_binding.task_key()
    assert aa.candidate(task, "facebook", NAME) and not aa.candidate("another-conversation", "facebook", NAME)
    monkeypatch.setattr(aa, "CLOCK", lambda: 10 ** 12)
    assert aa.candidate(task, "facebook", NAME) is None
    assert _confirm_from_screen().data["bound_to_profile"] is False


# 10. another install / Windows user cannot match this one's profile
def test_the_profile_key_depends_on_this_installs_secret(monkeypatch):
    from app.security import keystore

    monkeypatch.setattr(keystore, "get_or_create_app_secret", lambda: "a" * 64)
    one = aa.profile_key("facebook", "username", "wang.xiaoming.77")
    assert one == aa.profile_key("facebook", "username", "WANG.xiaoming.77")
    monkeypatch.setattr(keystore, "get_or_create_app_secret", lambda: "b" * 64)
    assert aa.profile_key("facebook", "username", "wang.xiaoming.77") != one
    assert "wang" not in one


# 11. the owner sees and revokes it
def test_the_owner_sees_and_revokes_what_was_confirmed(monkeypatch):
    _bind(monkeypatch)
    seen = social._accounts({"platform": "facebook", "action": "confirmed"})
    assert NAME in seen.summary and "個人檔案" in seen.summary
    assert "profile_key" not in json.dumps(seen.data, ensure_ascii=False)
    gone = social._accounts({"platform": "facebook", "action": "forget", "name": NAME})
    assert gone.data["removed"] == 1 and gone.verified
    out, check = _check(monkeypatch, _comment_box(NAME, 40))
    assert out["status"] == "seen" and check["reason"] == "first_confirmation"


# 12. the whole check: another profile in a page-making turn - asked once, nothing else runs;
#     logs no name or address
def test_a_different_account_holds_a_page_making_turn_on_one_question_and_logs_nothing(monkeypatch, caplog):
    _bind(monkeypatch)
    _page(monkeypatch, _furniture() + [_comment_box(NAME, 40)], address=ME_OTHER)
    monkeypatch.setattr(pages, "open_and_read", lambda url, **kw: {"ok": True, "text": "你管理的粉絲專頁", "controls": [],
                                                                    "title": "Facebook"})
    monkeypatch.setattr(pages, "read_here", lambda **kw: {"ok": True, "text": "x", "controls": [], "title": "Facebook"})
    monkeypatch.setattr(identity, "remember_pages", lambda p, names, *a, **k: list(names))
    monkeypatch.setattr(social, "PAGE_SETTLE_S", 0.0)
    turn_context.set_owner_text("自己打開 Facebook，確認登入的是我的帳號，然後幫我建立粉絲專頁「測試小店」")
    with caplog.at_level(logging.INFO, logger="app.tools.social"):
        res = social._accounts({"platform": "facebook"})
    account = res.data["account"]
    assert account["status"] == "mismatch" and account["check"]["reason"] == "profile_differs"
    logged = " ".join(r.getMessage() for r in caplog.records)
    assert "profile_match=different" in logged
    assert NAME not in logged and "wang" not in logged and "facebook.com/" not in logged
    ctx: dict = {}
    loop._note_account_check(ctx, "social_accounts", res)
    assert not ctx.get("account_stop") and ctx["account_offer"] == {"platform": "facebook", "name": NAME}
    assert turn_context.account_check("facebook") == "mismatch"
    nav = safety.evaluate("browser_navigate", {"url": "https://www.facebook.com/pages/create/"})
    assert not nav["allow"] and nav["reason"] == "account_not_verified"     # not even the form opens
    ask = safety.evaluate("social_accounts", {"platform": "facebook", "action": "confirm", "name": NAME})
    assert ask["requires_confirmation"] and "畫面上讀到" in ask["summary"]


def test_the_same_account_lets_a_page_making_turn_go_on(monkeypatch):
    _bind(monkeypatch)
    _page(monkeypatch, _furniture() + [_comment_box(NAME, 40)], address=ME)
    monkeypatch.setattr(pages, "open_and_read", lambda url, **kw: {"ok": True, "text": "你管理的粉絲專頁", "controls": [],
                                                                    "title": "Facebook"})
    monkeypatch.setattr(identity, "remember_pages", lambda p, names, *a, **k: list(names))
    turn_context.set_owner_text("自己打開 Facebook，確認登入的是我的帳號，然後幫我建立粉絲專頁「測試小店」")
    res = social._accounts({"platform": "facebook"})
    assert res.data["account"]["status"] == "ok"
    ctx: dict = {}
    loop._note_account_check(ctx, "social_accounts", res)
    assert not ctx.get("account_stop")
    assert safety.evaluate("browser_type", {"target_ref": "p", "text": "測試小店"})["allow"]
