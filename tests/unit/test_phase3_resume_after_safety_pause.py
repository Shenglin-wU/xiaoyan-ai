"""Going on after a pause made because of the ACCOUNT (2026-12-09).

「恢復」 used to lift the pause first and read the identity again only when the next post
came due. Now the owner's word starts a look: the pause ends only when that look confirms
the right account - a wrong one, an avatar alone, an identity that cannot be read, a page
that still asks to sign in or verify, a platform still held for a security verification, a
destination with no page to look at: each keeps the assignment paused and says why.

Through the product's real chat entry (`router.handle_chat`) and the real assignment
engine. STAND-INS: the screen (`FbPage`), the job window, the clock; the test ties the Page
to the mock address itself (the product has no binding step yet). The platform's own account
check after a security verification (Phase 0: the owner's confirmed account, read at its
profile) cannot run against a mock page: `account_guard.note_account_verified` is called by
the test in its place, and said so where it is."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.assignments import engine, permissions, store
from app.social import account_guard
from tests.unit.test_phase3_chat_entry_and_identity import OTHER, _bind, _draft, _hand_over, _say
from tests.unit.test_phase3_fb_page_mvp import FbPage, _at, _monday, _notices, _run_day, desk  # noqa: F401

PAGE = "露營筆記"


def _paused_for_the_wrong_account(desk, conv="r1"):  # noqa: F811
    screen = FbPage(PAGE, identity=OTHER, offered=(OTHER, "別人的粉專"))
    a = _bind(_hand_over(conv, PAGE, "露營裝備心得"), desk, screen)
    _run_day(_monday())
    a = store.get(a["id"])
    assert a["status"] == store.PAUSED and a["safety_pause"]["kind"] == "wrong_account"
    assert (account_guard.paused("facebook") or {}).get("kind") == "wrong_account"
    return a, screen


def _looks(screen) -> int:
    return screen.calls.count("browser_open_new_tab")


def _platform_checked() -> None:
    """The owner's go-ahead for the platform, then - STAND-IN - the platform's own account
    check passing by the account's profile identifier (it reads the confirmed account at its
    real profile; a mock page has none). Without it the platform, and so the task, stay held."""
    assert account_guard.resume("facebook")
    assert account_guard.awaiting_account_check("facebook")
    assert account_guard.note_account_verified("facebook", "測試帳號", by_profile=True)
    assert account_guard.paused("facebook") is None


# ---- the check comes first, the pause is lifted after it ---------------------------------

def test_resume_with_the_wrong_account_still_there_stays_paused(desk):  # noqa: F811
    a, screen = _paused_for_the_wrong_account(desk)
    before = _looks(screen)
    out = _say("r1", f"恢復{PAGE}")
    # The platform's own pause comes first: nothing is even opened while it stands.
    assert _looks(screen) == before and out["meta"]["reason"] == "assignment_not_changed"
    assert "還不能恢復" in out["friendly_message"] and "不是授權的帳號" in out["friendly_message"]
    # The owner says to resume the platform; the wrong account is still signed in, so no
    # account check passes - and the task stays where it is.
    account_guard.resume("facebook")
    out = _say("r1", f"恢復{PAGE}")
    a = store.get(a["id"])
    assert a["status"] == store.PAUSED and a["safety_pause"]["kind"] == "wrong_account"
    assert account_guard.paused("facebook") and _looks(screen) == before
    assert screen.calls.count("browser_type") == 0 and screen.calls.count("browser_commit_action") == 0


def test_lifting_the_platform_does_not_lift_the_task_and_the_task_still_looks_for_itself(desk):  # noqa: F811
    a, screen = _paused_for_the_wrong_account(desk)                       # the screen is still the other account
    _platform_checked()                                                   # (stand-in: as if the check had passed)
    assert store.get(a["id"])["status"] == store.PAUSED                   # the platform's lift is not the task's
    before = _looks(screen)
    out = _say("r1", f"恢復{PAGE}")
    assert _looks(screen) == before + 1                                   # the task looked for itself
    assert "還不能恢復" in out["friendly_message"] and OTHER in out["friendly_message"]
    assert store.get(a["id"])["status"] == store.PAUSED and screen.calls.count("browser_type") == 0


def test_resume_with_the_right_account_checks_first_and_then_goes_on(desk):  # noqa: F811
    a, screen = _paused_for_the_wrong_account(desk)
    screen.identity, screen.offered = PAGE, [OTHER, PAGE]                  # the owner signed in to the right one
    _platform_checked()
    before = _looks(screen)
    out = _say("r1", f"恢復{PAGE}")
    assert _looks(screen) == before + 1 and screen.calls.count("browser_type") == 0   # looked; typed nothing
    assert out["meta"]["reason"] == "assignment_changed" and "恢復前重新核對過帳號" in out["friendly_message"]
    a = store.get(a["id"])
    assert a["status"] == store.ACTIVE and not a.get("safety_pause") and not account_guard.paused("facebook")
    said = [h["message"] for h in store.history(a["id"]) if h.get("kind") == "safety_check"]
    assert said and "畫面明確標示發文身分是「露營筆記」" in said[-1]
    day = _monday() + timedelta(days=1)
    store.update(a["id"], resumed_at=_at(day, 6).timestamp())
    _run_day(day)
    assert _draft(a, _at(day, 9))["status"] == engine.DONE and len(screen.posts) == 1


class _AvatarOnly(FbPage):
    """The page shows this account's avatar and says nowhere who posts."""

    def _page(self) -> str:
        return "\n".join(self.posts)

    def _elements(self):
        return super()._elements() + [{"ref": "av", "role": "image", "name": f"{self.identity}的大頭貼照",
                                       "bounds": [10, 50, 40, 80]}]


class _NoIdentity(FbPage):
    def _page(self) -> str:
        return "\n".join(self.posts)


@pytest.mark.parametrize("page_class, words", [(_AvatarOnly, "不能只憑大頭貼"), (_NoIdentity, "讀不到目前的發文身分")])
def test_an_avatar_or_no_identity_at_all_confirms_nothing(desk, page_class, words):  # noqa: F811
    a, _ = _paused_for_the_wrong_account(desk)
    desk["screen"] = screen = page_class(PAGE)                             # the right name, but not SAID by the page
    _platform_checked()
    out = _say("r1", f"恢復{PAGE}")
    assert words in out["friendly_message"]
    assert store.get(a["id"])["status"] == store.PAUSED
    assert screen.calls.count("browser_type") == 0


def test_a_page_that_still_asks_to_sign_in_keeps_the_pause(desk):  # noqa: F811
    screen = FbPage("綠手指園藝", condition="login")
    a = _bind(_hand_over("r2", "綠手指園藝", "陽台種菜心得"), desk, screen)
    _run_day(_monday())
    assert store.get(a["id"])["safety_pause"]["kind"] == "sign_in"
    out = _say("r2", "恢復綠手指園藝")
    assert "還不能恢復" in out["friendly_message"] and "登入" in out["friendly_message"]
    assert store.get(a["id"])["status"] == store.PAUSED
    screen.condition = "ok"                                                # the owner signed in
    account_guard.resume("facebook")
    out = _say("r2", "恢復綠手指園藝")
    assert store.get(a["id"])["status"] == store.ACTIVE, out["friendly_message"]


# ---- a security verification: the platform's own account check comes first ---------------

def test_after_a_verification_the_task_resumes_only_after_the_platforms_account_check(desk):  # noqa: F811
    screen = FbPage("手作烘焙", condition="verification")
    a = _bind(_hand_over("r3", "手作烘焙", "家庭烘焙心得"), desk, screen)
    _run_day(_monday())
    assert store.get(a["id"])["safety_pause"]["kind"] == "security_challenge"
    looked = _looks(screen)
    # 1. The verification page is still there: refused, and it did not even need to look.
    out = _say("r3", "恢復手作烘焙")
    assert "帳號安全驗證" in out["friendly_message"] and store.get(a["id"])["status"] == store.PAUSED
    assert _looks(screen) == looked
    # 2. The owner finished the verification and the page is clean - the platform's own
    #    account check has not been made: still refused.
    screen.condition = "ok"
    out = _say("r3", "恢復手作烘焙")
    assert store.get(a["id"])["status"] == store.PAUSED and "還不能恢復" in out["friendly_message"]
    # 3. The owner's go-ahead for the platform alone lifts nothing either (Phase 0's rule).
    account_guard.resume("facebook")
    assert account_guard.awaiting_account_check("facebook")
    out = _say("r3", "恢復手作烘焙")
    assert store.get(a["id"])["status"] == store.PAUSED
    # 4. STAND-IN for Phase 0's account check (it reads the owner's confirmed account at its
    #    real profile, which a mock page does not have): once THAT has passed, the task's own
    #    look runs, confirms the Page identity, and only then the task goes on.
    assert account_guard.note_account_verified("facebook", "測試帳號") is False   # a name is not that check
    assert account_guard.note_account_verified("facebook", "測試帳號", by_profile=True)
    out = _say("r3", "恢復手作烘焙")
    assert _looks(screen) == looked + 1
    assert store.get(a["id"])["status"] == store.ACTIVE, out["friendly_message"]


def test_a_verification_page_seen_at_the_look_is_a_security_pause_again(desk):  # noqa: F811
    a, screen = _paused_for_the_wrong_account(desk, conv="r4")
    screen.identity, screen.condition = PAGE, "verification"               # right account, but it asks for a code
    _platform_checked()
    before = list(screen.calls)
    out = _say("r4", f"恢復{PAGE}")
    assert "還不能恢復" in out["friendly_message"]
    assert store.get(a["id"])["status"] == store.PAUSED
    assert (account_guard.paused("facebook") or {}).get("kind") == account_guard.SECURITY_CHALLENGE
    # The look opened the page and read it: no key, no click, no typing on a verification page.
    assert screen.calls[len(before):] == ["browser_open_new_tab", "browser_snapshot", "browser_read_page"]


# ---- nothing else gets past it ------------------------------------------------------------

def test_a_restart_a_valid_permission_or_an_approved_post_do_not_get_past_it(desk):  # noqa: F811
    a, screen = _paused_for_the_wrong_account(desk, conv="r5")
    screen.identity = PAGE                                                 # even with the right account now
    # What is on disk is all a new process has.
    kept = next(x for x in store.all_assignments() if x["id"] == a["id"])
    assert kept["status"] == store.PAUSED and kept["safety_pause"]["kind"] == "wrong_account"
    assert permissions.auto_publish_allowed(a["id"], "")                   # the permission is still valid
    held = _draft(a, _at(_monday(), 9))
    engine.approve_draft(held["id"])                                       # the owner approves that very post
    calls = len(screen.calls)
    for d in range(1, 4):
        _run_day(_monday() + timedelta(days=d))
    engine.tick(_at(_monday(), 9, 30))
    assert len(screen.calls) == calls and not screen.posts                 # nothing was opened, nothing posted
    # Platform-level resume alone does not make the task go on either.
    account_guard.resume("facebook")
    _run_day(_monday() + timedelta(days=4))
    assert store.get(a["id"])["status"] == store.PAUSED and not screen.posts
    # 「暫停」 said by the owner on top of it does not turn it into an ordinary pause.
    _say("r5", f"暫停{PAGE}")
    assert store.get(a["id"])["safety_pause"]["kind"] == "wrong_account"
    screen.identity = OTHER
    out = _say("r5", f"恢復{PAGE}")
    assert store.get(a["id"])["status"] == store.PAUSED and "還不能恢復" in out["friendly_message"]


def test_a_page_that_was_never_bound_has_nothing_to_check(desk):  # noqa: F811
    a = _hand_over("r6", "好宅日常")
    engine.pause(a["id"], "登入的帳號不是這個任務授權的帳號", kind="wrong_account")
    out = _say("r6", "恢復好宅日常")
    assert "還沒有正式綁定" in out["friendly_message"] and store.get(a["id"])["status"] == store.PAUSED
    assert desk.get("windows") is None                                     # no window was opened


def test_when_the_look_itself_cannot_be_made_the_pause_stays(desk, monkeypatch):  # noqa: F811
    a, screen = _paused_for_the_wrong_account(desk, conv="r7")
    screen.identity = PAGE
    _platform_checked()
    from app.social import visible_publisher as vp

    def broken(*a_, **k):
        raise RuntimeError("the window could not be read")
    monkeypatch.setattr(vp, "find_on_screen", broken)
    out = _say("r7", f"恢復{PAGE}")
    assert "核對出錯" in out["friendly_message"] and store.get(a["id"])["status"] == store.PAUSED
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "isolated")              # no visible browser to look with
    monkeypatch.undo()


# ---- an ordinary pause is the owner's, as before -----------------------------------------

def test_the_owners_own_pause_and_resume_need_no_look(desk):  # noqa: F811
    screen = FbPage("好宅日常")
    a = _bind(_hand_over("r8", "好宅日常"), desk, screen)
    _say("r8", "暫停好宅日常")
    assert store.get(a["id"])["status"] == store.PAUSED and not store.get(a["id"]).get("safety_pause")
    out = _say("r8", "恢復好宅日常")
    assert store.get(a["id"])["status"] == store.ACTIVE and "恢復了" in out["friendly_message"]
    assert screen.calls == [] and desk.get("windows") is None              # nothing was opened to do it
    assert "核對" not in out["friendly_message"]


def test_a_simulated_assignment_resumes_as_it_always_did():
    from app.assignments import commands

    a = commands.say("幫我經營 FB 粉專「模擬粉專」，每天早上九點發一篇看屋小技巧")["assignment"]
    engine.pause(a["id"], "平台顯示帳號受限", kind="account_warning")
    engine.resume(a["id"])
    assert store.get(a["id"])["status"] == store.ACTIVE
