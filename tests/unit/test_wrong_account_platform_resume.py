"""「恢復 Facebook 自動發文」 after a WRONG ACCOUNT (owner-approved change to the Phase 0 shared
guard, 2026-12-09).

A platform paused because the browser was signed in to an account that is not the authorised
one was an ordinary pause: the owner's go-ahead lifted it at once, with the wrong account
possibly still there. It now waits, like a security verification, for the signed-in account
to be checked again - and for this kind only a match by the account's OWN profile identifier
lifts it (a name the page shows, or an avatar, does not answer 「which account is this」).

The real account check reads the confirmed account's profile on the real site; nothing here
opens one. `note_account_verified(by_profile=...)` is called directly, as that check would
call it - so what is proved is the guard's rule, not that a real account was recognised."""

from __future__ import annotations

import json

import pytest

from app.social import account_guard as guard
# Imported here, not inside the tests: these helpers keep the real whole-page readers they
# found when they were imported, and during a test the suite has stood those in.
from tests.unit import test_account_first_confirm_then_auto_check as first
from tests.unit.test_profile_composer_whole_page import _furniture, _page

FB = "facebook"
URL = "https://www.facebook.com/"


def _wrong_account():
    assert guard.pause(FB, "登入的帳號不是這個任務授權的帳號", "畫面上是「別人」，不是「好宅日常」", kind=guard.WRONG_ACCOUNT)
    assert guard.paused(FB)["kind"] == guard.WRONG_ACCOUNT


def _refused() -> bool:
    """Every action the runtime counts as acting on a page is refused there."""
    answers = [guard.before(action, address=lambda: URL) is not None for action in sorted(guard._ACTING)]
    assert all(answers) or not any(answers), dict(zip(sorted(guard._ACTING), answers))
    return all(answers)


# 1. the right account, checked: it goes on
def test_the_owners_go_ahead_then_the_accounts_own_profile_lifts_it():
    _wrong_account()
    assert guard.resume(FB) is True
    assert guard.paused(FB) and guard.awaiting_account_check(FB) and _refused()      # not lifted by the word alone
    assert guard.note_account_verified(FB, "測試帳號", by_profile=True) is True
    assert guard.paused(FB) is None and not _refused()


# 2. the wrong account is still there: refused, from the first time
def test_without_a_check_that_passes_it_stays_paused_however_often_resume_is_said():
    _wrong_account()
    for _ in range(3):
        guard.resume(FB)
        assert guard.paused(FB) and _refused()
    assert "還沒有重新核對帳號" in guard.refusal(FB)["error_message"]


def test_a_check_that_passes_before_the_owner_said_to_resume_lifts_nothing():
    _wrong_account()
    assert guard.note_account_verified(FB, "測試帳號", by_profile=True) is False
    assert guard.paused(FB) and _refused()


# 3. a name the page shows, or an avatar, is not enough
def test_a_match_by_the_shown_name_only_does_not_lift_a_wrong_account_pause():
    _wrong_account()
    guard.resume(FB)
    assert guard.note_account_verified(FB, "測試帳號") is False                     # by_profile defaults to False
    assert guard.note_account_verified(FB, "測試帳號", by_profile=False) is False
    assert guard.paused(FB) and guard.awaiting_account_check(FB) and _refused()


# 4. a verification code in between: a security pause, and the earlier go-ahead is gone
def test_a_verification_that_appears_after_the_go_ahead_takes_it_back():
    _wrong_account()
    guard.resume(FB)
    assert guard.pause_for_wall(FB, "two_factor_required", "輸入驗證碼")
    entry = guard.paused(FB)
    assert entry["kind"] == guard.SECURITY_CHALLENGE and not entry.get("awaiting_account_check")
    assert guard.note_account_verified(FB, "測試帳號", by_profile=True) is False     # nobody said to resume THIS
    assert _refused()


def test_a_sign_in_wall_or_a_warning_does_not_downgrade_it():
    _wrong_account()
    assert guard.pause_for_wall(FB, "login_required", "登入") is False                # already paused: kept as it is
    assert guard.pause_for_wall(FB, "account_warning", "你的帳號受到限制") is False
    assert guard.paused(FB)["kind"] == guard.WRONG_ACCOUNT
    guard.resume(FB)
    assert guard.paused(FB) and _refused()


# 5. a restart changes nothing
def test_it_is_kept_on_disk_with_its_kind_and_the_go_ahead(monkeypatch):
    _wrong_account()
    on_disk = json.loads(guard._path().read_text(encoding="utf-8"))
    assert on_disk[FB]["kind"] == guard.WRONG_ACCOUNT
    guard.resume(FB)
    on_disk = json.loads(guard._path().read_text(encoding="utf-8"))
    assert on_disk[FB]["awaiting_account_check"] is True and on_disk[FB]["kind"] == guard.WRONG_ACCOUNT
    # What a new process reads is that file: still held, still asking for the account.
    assert guard.paused(FB)["kind"] == guard.WRONG_ACCOUNT and _refused()


# 6. a permission to publish is not a way past it
def test_a_valid_posting_permission_does_not_lift_it():
    from app.assignments import commands, permissions

    a = commands.say("每天早上九點幫我的 Facebook 粉絲專頁「好宅日常」發布一篇看屋小技巧", confirm=True, simulate=False)["assignment"]
    assert permissions.auto_publish_allowed(a["id"], "")
    _wrong_account()
    guard.resume(FB)
    assert permissions.auto_publish_allowed(a["id"], "") and guard.paused(FB) and _refused()
    assert guard.before("commit_action", address=lambda: URL)["error_type"] == guard.REFUSED
    # ... and reading the page is still allowed (the account check itself has to read).
    assert guard.before("snapshot", address=lambda: URL) is None


# 7. pauses that are not about which account it is: as before
@pytest.mark.parametrize("reason, wall", [("平台顯示帳號警告", "account_warning"), ("畫面要求登入或驗證", "login_required")])
def test_an_ordinary_pause_is_lifted_by_the_owners_word(reason, wall):
    assert guard.pause_for_wall(FB, wall, "x")
    assert guard.paused(FB)["kind"] == "warning"
    assert guard.resume(FB) is True and guard.paused(FB) is None and not _refused()


def test_a_wrong_account_replaces_an_ordinary_pause_but_never_a_security_one():
    guard.pause(FB, "平台顯示帳號警告", "x")
    assert guard.pause(FB, "登入的帳號不是這個任務授權的帳號", "y", kind=guard.WRONG_ACCOUNT) is True
    assert guard.paused(FB)["kind"] == guard.WRONG_ACCOUNT
    guard.forget_all()
    guard.pause_for_wall(FB, "security_challenge", "驗證碼")
    assert guard.pause(FB, "登入的帳號不是這個任務授權的帳號", "y", kind=guard.WRONG_ACCOUNT) is False
    assert guard.paused(FB)["kind"] == guard.SECURITY_CHALLENGE


def test_a_security_pause_is_lifted_by_the_bound_profile_only():
    """Tightened 2026-12-09: after the owner's go-ahead a security pause was lifted by the
    name or the avatar a page shows. It now takes what a wrong account takes."""
    guard.pause_for_wall(FB, "two_factor_required", "驗證碼")
    assert guard.note_account_verified(FB, "測試帳號", by_profile=True) is False     # nobody said to resume yet
    guard.resume(FB)
    assert guard.note_account_verified(FB, "測試帳號") is False
    assert guard.paused(FB) and guard.awaiting_account_check(FB) and _refused()
    assert guard.note_account_verified(FB, "測試帳號", by_profile=True) is True
    assert guard.paused(FB) is None and not _refused()


@pytest.mark.parametrize("platform, url", [("instagram", "https://www.instagram.com/"),
                                           ("threads", "https://www.threads.com/")])
@pytest.mark.parametrize("kind", ["security", "wrong_account", "unreadable"])
def test_where_the_account_cannot_be_checked_by_its_profile_nothing_lifts_a_safety_pause(platform, url, kind):
    if kind == "security":
        guard.pause_for_wall(platform, "two_factor_required", "驗證碼")
    elif kind == "wrong_account":
        guard.pause(platform, "登入的帳號不是這個任務授權的帳號", "x", kind=guard.WRONG_ACCOUNT)
    else:
        guard.pause(platform, "平台顯示帳號警告", "x")
        guard._path().write_text("{ broken", encoding="utf-8")
        guard._path().with_name(guard._path().name + ".bak").write_text("{{", encoding="utf-8")
    assert guard.reliable_check(platform) is False and guard.reliable_check(FB) is True
    assert guard.resume_problem(platform) == "no_reliable_account_check"
    assert guard.resume(platform) is False                                           # the go-ahead is not taken
    assert not guard.awaiting_account_check(platform)                                # ... and none lies waiting
    assert guard.note_account_verified(platform, "測試帳號", by_profile=True) is False
    assert guard.paused(platform)
    refused = guard.before("type", address=lambda: url)
    assert refused and "沒有可靠的方式" in refused["error_message"] and "自己在瀏覽器" in refused["error_message"]
    guard.forget_all()


def test_an_ordinary_pause_there_is_still_lifted_by_the_owners_word():
    for platform in ("instagram", "threads"):
        guard.pause(platform, "平台顯示帳號警告", "x")
        assert guard.resume_problem(platform) == "" and guard.resume(platform) is True
        assert guard.paused(platform) is None


def test_the_resume_tool_says_plainly_that_it_cannot(_accounts_clean):
    from app.tools import social

    guard.pause_for_wall("threads", "two_factor_required", "驗證碼")
    out = social._schedule({"action": "resume", "platform": "threads"})
    assert not out.success and out.error_type == "no_reliable_account_check"
    assert "還不能恢復" in out.error_message and "名稱或大頭貼不算" in out.error_message
    assert guard.paused("threads") and not guard.awaiting_account_check("threads")
    guard.pause_for_wall(FB, "two_factor_required", "驗證碼")
    out = social._schedule({"action": "resume", "platform": "facebook"})
    assert out.success and out.data["awaiting_account_check"] is True and "個人檔案" in out.summary
    assert guard.paused(FB)


def test_the_notice_tells_the_owner_what_happened_and_that_a_check_comes_first():
    from app.runtime import notifications

    notifications.clear()
    _wrong_account()
    rows = notifications.list_notifications(limit=10)
    rows = rows.get("notifications") if isinstance(rows, dict) else rows
    body = " ".join(str(r.get("body") or "") for r in rows)
    assert "不是你授權的帳號" in body and "不會自己重新登入" in body and "先重新核對" in body


# -- through the account check itself (the tool the owner's 「讀一次帳號」 runs) -------------
# The pages are stand-ins (made-up names and addresses; nothing is opened); the check, the
# binding to the profile and the guard are the product's own.
def _tool_pages(monkeypatch):
    from app.social import identity, pages
    from app.tools import social

    monkeypatch.setattr(pages, "open_and_read", lambda url, **kw: {"ok": True, "text": "你管理的粉絲專頁", "controls": [],
                                                                    "title": "Facebook"})
    monkeypatch.setattr(pages, "read_here", lambda **kw: {"ok": True, "text": "x", "controls": [], "title": "Facebook"})
    monkeypatch.setattr(identity, "remember_pages", lambda p, names, *a, **k: list(names))
    monkeypatch.setattr(social, "PAGE_SETTLE_S", 0.0)
    return social


@pytest.fixture
def _accounts_clean():
    from app.browser import task_binding, work_window
    from app.safety import action_authorization as aa

    for m in (work_window, task_binding, aa):
        m.reset_for_tests()
    yield
    for m in (work_window, task_binding, aa):
        m.reset_for_tests()


def test_the_account_check_by_its_own_profile_lifts_it(monkeypatch, _accounts_clean):
    first._bind(monkeypatch)                                     # the owner confirmed this account once, by its profile
    _wrong_account()
    guard.resume(FB)
    social = _tool_pages(monkeypatch)
    _page(monkeypatch, _furniture() + [first._comment_box(first.NAME, 40)], address=first.ME)
    res = social._accounts({"platform": "facebook"})
    check = res.data["account"]["check"]
    assert res.data["account"]["status"] == "ok" and check["basis"] == "profile_identifier" and check["profile_match"] == "same"
    assert guard.paused(FB) is None and "恢復了" in res.summary


def test_another_account_signed_in_keeps_it_paused(monkeypatch, _accounts_clean):
    first._bind(monkeypatch)
    _wrong_account()
    guard.resume(FB)
    social = _tool_pages(monkeypatch)
    _page(monkeypatch, _furniture() + [first._comment_box(first.NAME, 40)], address=first.ME_OTHER)   # same name, another profile
    res = social._accounts({"platform": "facebook"})
    assert res.data["account"]["status"] != "ok"
    assert guard.paused(FB) and guard.awaiting_account_check(FB) and _refused()


def test_an_account_known_only_by_its_name_keeps_it_paused_and_says_why(monkeypatch, _accounts_clean):
    from app.safety import action_authorization as aa
    aa.confirm("facebook", first.NAME)                           # an older, name-only confirmation: no profile bound
    _wrong_account()
    guard.resume(FB)
    social = _tool_pages(monkeypatch)
    _page(monkeypatch, _furniture(), address=first.ME, on_screen=[f"{first.NAME}，在想些什麼？"])
    res = social._accounts({"platform": "facebook"})
    assert res.data["account"]["status"] == "ok"                 # the page names the account - by its shown name only
    assert res.data["account"]["check"].get("basis") != "profile_identifier"
    assert "還沒有恢復" in res.summary
    assert guard.paused(FB) and guard.awaiting_account_check(FB) and _refused()


# -- a page that merely shows the account lifts nothing ---------------------------------------
@pytest.mark.parametrize("make", ["wrong_account", "security"])
def test_a_page_read_that_shows_the_accounts_name_or_avatar_lifts_nothing(_accounts_clean, make):
    """After the owner's go-ahead, any clean read of the platform used to check the account
    by what the page shows - its name, even its avatar - and lift a security pause. No page
    read lifts anything now: only the account check by the bound profile does."""
    from app.safety import action_authorization as aa

    aa.confirm("facebook", first.NAME)
    named = [{"role": "button", "name": f"{first.NAME}，在想些什麼？"}]
    avatar = [{"role": "link", "name": f"{first.NAME}的大頭貼照"}]
    for elements in (named, avatar):
        guard.forget_all()
        if make == "wrong_account":
            _wrong_account()
        else:
            guard.pause_for_wall(FB, "two_factor_required", "驗證碼")
        guard.resume(FB)
        guard.after({"url": URL, "elements": elements, "text": "首頁"}, address=lambda: URL, scheduled=False)
        assert guard.paused(FB) and guard.awaiting_account_check(FB) and _refused()
    assert not hasattr(guard, "_check_account_again")


def test_the_account_tool_by_name_only_does_not_lift_a_security_pause_either(monkeypatch, _accounts_clean):
    from app.safety import action_authorization as aa

    aa.confirm("facebook", first.NAME)                           # name-only: no profile bound
    guard.pause_for_wall(FB, "two_factor_required", "驗證碼")
    guard.resume(FB)
    social = _tool_pages(monkeypatch)
    _page(monkeypatch, _furniture(), address=first.ME, on_screen=[f"{first.NAME}，在想些什麼？"])
    res = social._accounts({"platform": "facebook"})
    assert res.data["account"]["status"] == "ok" and "還沒有恢復" in res.summary and "帳號安全驗證" in res.summary
    assert guard.paused(FB) and guard.awaiting_account_check(FB)


def test_the_account_tool_by_the_bound_profile_lifts_a_security_pause(monkeypatch, _accounts_clean):
    first._bind(monkeypatch)
    guard.pause_for_wall(FB, "two_factor_required", "驗證碼")
    guard.resume(FB)
    social = _tool_pages(monkeypatch)
    _page(monkeypatch, _furniture() + [first._comment_box(first.NAME, 40)], address=first.ME)
    res = social._accounts({"platform": "facebook"})
    assert res.data["account"]["check"]["basis"] == "profile_identifier"
    assert guard.paused(FB) is None and "恢復了" in res.summary


# -- while a verification, a sign-in page or a warning is still there, nothing is lifted --------
WARNING_PAGE = "王小明\n你的帳號已被暫時限制\n貼文 關於 相片"
CODE_PAGE = "輸入確認碼\n為了保護你的帳號，我們已將 6 位數確認碼傳送至以 36 結尾的手機號碼。\n繼續\n重新傳送確認碼"
SIGN_IN_PAGE = "登入 Facebook\n電子郵件地址或手機號碼\n密碼\n登入\n忘記密碼？\n建立新帳號"
CLEAN_PAGE = "王小明\n貼文 關於 朋友 相片\n以王小明的身分留言\n編輯個人檔案"


def test_what_still_stands_in_the_way_is_read_with_the_readers_every_other_check_uses():
    assert guard.trouble_shown(WARNING_PAGE) == "account_warning"
    assert guard.trouble_shown(CODE_PAGE) == guard.SECURITY_CHALLENGE
    assert guard.trouble_shown(SIGN_IN_PAGE) == "login_required"
    assert guard.trouble_shown(CLEAN_PAGE) == ""
    article = "新聞：詐騙集團要你唸出簡訊驗證碼 " + "警方提醒，任何人要你提供驗證碼都是詐騙。" * 40
    assert guard.trouble_shown(article) == ""                    # talk about codes is not a verification


@pytest.mark.parametrize("make", ["wrong_account", "security"])
@pytest.mark.parametrize("trouble", ["account_warning", "security_challenge", "login_required", "unreadable"])
def test_the_right_account_does_not_lift_it_while_trouble_is_still_shown(make, trouble):
    if make == "wrong_account":
        _wrong_account()
    else:
        guard.pause_for_wall(FB, "two_factor_required", "驗證碼")
    guard.resume(FB)
    assert guard.note_account_verified(FB, "測試帳號", by_profile=True, page_trouble=trouble) is False
    assert guard.paused(FB) and _refused()
    assert guard.note_account_verified(FB, "測試帳號", by_profile=True, page_trouble="") is True


@pytest.mark.parametrize("make", ["wrong_account", "security"])
@pytest.mark.parametrize("page, said", [(WARNING_PAGE, "帳號警告"), (CODE_PAGE, "安全驗證"), (SIGN_IN_PAGE, "要求登入")])
def test_the_account_tool_lifts_nothing_while_the_profile_page_still_shows_it(monkeypatch, _accounts_clean, make,
                                                                               page, said):
    """The account IS the bound one (matched by its profile) - and the page it was read on
    still shows a warning, a verification or a sign-in form."""
    from app.social import pages

    first._bind(monkeypatch)
    if make == "wrong_account":
        _wrong_account()
    else:
        guard.pause_for_wall(FB, "two_factor_required", "驗證碼")
    guard.resume(FB)
    social = _tool_pages(monkeypatch)
    monkeypatch.setattr(pages, "open_and_read", lambda url, **kw: {
        "ok": True, "title": "Facebook", "controls": [],
        "text": page if kw.get("same_tab") else "你管理的粉絲專頁"})          # the profile read is the troubled one
    _page(monkeypatch, _furniture() + [first._comment_box(first.NAME, 40)], address=first.ME)
    res = social._accounts({"platform": "facebook"})
    assert res.data["account"]["check"]["basis"] == "profile_identifier"      # the right account, by its profile
    assert guard.paused(FB) and _refused(), res.summary
    assert "還沒有恢復" in res.summary and said in res.summary


# -- a lesser pause never replaces a careful one -------------------------------------------------
@pytest.mark.parametrize("make, kind", [("wrong_account", "wrong_account"), ("security", "security_challenge")])
@pytest.mark.parametrize("wall", ["account_warning", "login_required"])
def test_a_warning_after_the_go_ahead_takes_it_back_and_keeps_the_careful_kind(make, kind, wall):
    """It used to turn the pause into an ordinary one - which the next 「恢復」 lifted at once,
    with no account check at all."""
    if make == "wrong_account":
        _wrong_account()
    else:
        guard.pause_for_wall(FB, "two_factor_required", "驗證碼")
    guard.resume(FB)
    assert guard.pause_for_wall(FB, wall, "你的帳號已被暫時限制") is True      # seen after the go-ahead
    entry = guard.paused(FB)
    assert entry["kind"] == kind and not entry.get("awaiting_account_check")
    assert guard.note_account_verified(FB, "測試帳號", by_profile=True) is False   # that go-ahead is gone
    guard.resume(FB)                                                              # said again
    assert guard.paused(FB) and guard.awaiting_account_check(FB) and _refused()   # still waits for the check
    assert guard.note_account_verified(FB, "測試帳號") is False
    assert guard.note_account_verified(FB, "測試帳號", by_profile=True) is True


def test_an_ordinary_pause_replaced_by_another_ordinary_one_is_still_ordinary():
    guard.pause_for_wall(FB, "account_warning", "x")
    guard.pause_for_wall(FB, "login_required", "y")
    assert guard.paused(FB)["kind"] == "warning"
    assert guard.resume(FB) is True and guard.paused(FB) is None
