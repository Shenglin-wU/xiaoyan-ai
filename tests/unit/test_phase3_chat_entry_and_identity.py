"""Phase 3, second step, offline (2026-12-09): one way in, a permission that covers what it
named, an identity record that survives an interruption, a wrong account that stops at once.

The PRODUCT's real chat entry is used - `router.handle_chat`, the turn core every chat
message goes through - with the real assignment engine behind it. No model is asked: these
sentences are answered before one would be. STAND-INS, as in test_phase3_fb_page_mvp: the
screen (`FbPage` answers the browser tools), the job window, the clock and 「a new process」;
and - because the product has no binding step yet - the test ties the Page to the local
mock page's address itself. Nothing here says a real platform works."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.agent import assignment_route, router
from app.agent.skills import routine_reminder
from app.assignments import engine, permissions, store
from app.routines import store as routines
from app.runtime import notifications, run_ledger
from app.social import account_guard
from app.social import assignment as social_assignment
from tests.unit.test_phase3_fb_page_mvp import (URL, FbPage, _at, _monday, _notices, _run_day, desk)  # noqa: F401

OTHER = "陳大文（虛構的別人）"


def _say(conv: str, text: str) -> dict:
    out = router.handle_chat(text, conv)
    meta = out.get("meta") or {}
    assert meta.get("tool_loop") is not True and not str(meta.get("reason") or "").startswith("ai_"), out
    return out


def _hand_over(conv: str, page: str, topic: str = "看屋小技巧", when: str = "早上九點") -> dict:
    sentence = f"每天{when}幫我的 Facebook 粉絲專頁「{page}」發布一篇{topic}"
    before = len(store.all_assignments())
    asked = _say(conv, sentence)
    assert asked["meta"]["reason"] == "assignment_authorization_asked"
    assert len(store.all_assignments()) == before              # the question itself saves nothing
    done = _say(conv, "好")
    assert done["meta"]["reason"] == "assignment_created", done
    return next(a for a in store.all_assignments() if a["title"] == page)


def _bind(a: dict, desk: dict, screen: FbPage) -> dict:  # noqa: F811
    """Stand-in for the binding step the product does not have yet: the Page is tied to the
    local mock page, and the assignment is dated to the first morning."""
    start = _at(_monday(), 6)
    store.update(a["id"], spec={**a["spec"], "destination": {**a["spec"]["destination"], "entry_url": URL}},
                 created_at=start.timestamp(), resumed_at=start.timestamp())
    desk["screen"] = screen
    return store.get(a["id"])


def _draft(a: dict, when):
    return store.draft_for(a["id"], when.isoformat())


# ---- 1 / 2: the chat makes ONE assignment and no routine ---------------------------------

def test_01_the_chat_hand_over_makes_exactly_one_assignment():
    conv = "c1"
    first = _say(conv, "小言，每天幫我的 Facebook 粉絲專頁準備並發布一篇文章。")
    assert first["meta"]["reason"] == "assignment_needs_details" and not store.all_assignments()
    asked = _say(conv, "粉專叫「好宅日常」，寫看屋小技巧")
    assert asked["meta"]["reason"] == "assignment_authorization_asked" and not store.all_assignments()
    for part in ("Facebook粉專「好宅日常」", "每天 09:00", "一天最多 1 篇", "看屋小技巧", "授權到", "30 天"):
        assert part in asked["friendly_message"], part
    done = _say(conv, "好")
    (a,) = store.all_assignments()
    assert done["meta"]["assignment_id"] == a["id"]
    assert a["spec"]["publisher"] == "visible" and a["spec"]["destination"] == {
        "platform": "facebook", "kind": "page", "name": "好宅日常"}
    assert "還沒有正式綁定" in done["friendly_message"] and "更正" not in done["friendly_message"]
    # Said again: the one that is there, not a second.
    again = _say(conv, "每天早上九點幫我的 Facebook 粉絲專頁「好宅日常」發布一篇看屋小技巧")
    assert len(store.all_assignments()) == 1 and "沒有再建立第二個" in again["friendly_message"]
    assert assignment_route.waiting(conv) is None             # and no question left hanging


@pytest.mark.parametrize("sentence", [
    "每天早上九點幫我的 Facebook 粉絲專頁「好宅日常」發布一篇看屋小技巧",
    "幫我經營 FB 粉專「好宅日常」，每天早上九點發一篇看屋小技巧",
    "每天早上九點在脆發一篇房地產新聞",
])
def test_02_the_old_routine_is_never_booked_beside_it(sentence):
    conv = "c2"
    booked_before = [r["id"] for r in routines.list_routines()]        # whatever other tests left
    out = _say(conv, sentence)
    assert out["meta"]["reason"].startswith("assignment_")
    if out["meta"]["reason"] == "assignment_authorization_asked":
        _say(conv, "好")
    assert [r["id"] for r in routines.list_routines()] == booked_before   # no routine was booked
    assert len(store.all_assignments()) == 1


def test_02b_the_routine_reader_is_left_alone_for_everything_else():
    assert routine_reminder._eligible("每天早上八點提醒我吃藥")
    assert not routine_reminder._eligible("每天早上九點幫我的 Facebook 粉絲專頁「好宅日常」發布一篇看屋小技巧")
    out = _say("c2b", "每天早上八點提醒我吃藥")
    assert out["meta"]["reason"] == "routine_created" and not store.all_assignments()
    assert assignment_route.resolve("暫停", "c2b") is None            # a bare 「暫停」 is the music's
    assert assignment_route.resolve("現在幾點", "c2b") is None


# ---- 3: the authorisation is answered by its own next message, here, and only then -------

ASK = "每天早上九點幫我的 Facebook 粉絲專頁「好宅日常」發布一篇看屋小技巧"


def test_03a_a_yes_in_another_conversation_authorises_nothing():
    _say("c3a", ASK)
    assert assignment_route.resolve("好", "another-conversation") is None
    assert not store.all_assignments()
    assert assignment_route.waiting("c3a")                              # still this conversation's


def test_03b_a_yes_after_something_else_was_said_authorises_nothing():
    conv = "c3b"
    _say(conv, ASK)
    other = _say(conv, "長期任務的狀況")                               # something else, answered
    assert other["meta"]["reason"] == "assignment_status"
    assert assignment_route.resolve("好", conv) is None and not store.all_assignments()


def test_03c_a_yes_that_comes_too_late_authorises_nothing(monkeypatch):
    conv = "c3c"
    _say(conv, ASK)
    late = assignment_route.time.time() + assignment_route.ASK_VALID_S + 1
    monkeypatch.setattr(assignment_route.time, "time", lambda: late)
    assert assignment_route.resolve("好", conv) is None and not store.all_assignments()


def test_03d_a_yes_when_the_question_is_no_longer_the_last_thing_said():
    conv = "c3d"
    _say(conv, ASK)
    router._save_message(conv, "assistant", "要送出嗎？")              # 小言 has asked something else since
    assert assignment_route.resolve("好", conv) is None and not store.all_assignments()


def test_03e_a_no_makes_nothing_and_other_words_are_not_a_yes():
    conv = "c3e"
    _say(conv, ASK)
    said = _say(conv, "先不要")
    assert said["meta"]["reason"] == "assignment_declined" and not store.all_assignments()
    _say(conv, ASK)
    assert assignment_route.resolve("好像可以吧，我再想想", conv) is None and not store.all_assignments()


# ---- 4: a permission covers the Page, subject and rhythm it named, until it ends ---------

def test_04_two_pages_never_share_a_permission(desk):  # noqa: F811
    a = _hand_over("c4a", "好宅日常")
    out = _say("c4b", "每天早上九點幫我的 Facebook 粉絲專頁「巷口咖啡」發一篇手沖咖啡心得")   # no 「發布」
    b = next(x for x in store.all_assignments() if x["title"] == "巷口咖啡")
    assert out["meta"]["reason"] == "assignment_created"
    assert permissions.auto_publish_allowed(a["id"], "") and not permissions.auto_publish_allowed(b["id"], "")
    assert a["approval"]["scope"]["name"] == "好宅日常" and "scope" not in (b.get("approval") or {})
    # The permission is for 「好宅日常」: pointed at another Page, it no longer applies.
    screen = FbPage("另一個粉專")
    a = _bind(a, desk, screen)
    store.update(a["id"], spec={**a["spec"], "account": "另一個粉專",
                                "destination": {**a["spec"]["destination"], "name": "另一個粉專"}})
    _run_day(_monday())
    d = _draft(a, _at(_monday(), 9))
    assert d["status"] == engine.HELD and "粉專／帳號" in d["hold_reason"] and "不再適用" in d["hold_reason"]
    assert not permissions.auto_publish_allowed(a["id"], "") and not screen.posts
    assert screen.calls.count("browser_type") == 0


def test_04b_the_permission_ends_on_its_day(desk):  # noqa: F811
    a = _bind(_hand_over("c4c", "好宅日常"), desk, FbPage("好宅日常"))
    day = _monday()
    store.update(a["id"], approval={**a["approval"], "until": _at(day, 12).timestamp()})
    _run_day(day)                                                      # 09:00, inside it
    assert _draft(a, _at(day, 9))["status"] == engine.DONE
    _run_day(day + timedelta(days=1))                                  # the next day, after it ended
    late = _draft(a, _at(day + timedelta(days=1), 9))
    assert late["status"] == engine.HELD and "到期" in late["hold_reason"]
    assert len(desk["screen"].posts) == 1 and not permissions.auto_publish_allowed(a["id"], "")
    assert any("到期" in n["body"] for n in _notices("好宅日常"))


def test_04c_changing_what_was_authorised_takes_the_permission_back():
    a = _hand_over("c4d", "好宅日常")
    out = _say("c4d", "好宅日常改成每天晚上八點")
    assert "時間" in out["friendly_message"] and "改回每篇先給你看" in out["friendly_message"]
    assert not permissions.auto_publish_allowed(a["id"], "")


# ---- an unbound Page is never published to ------------------------------------------------

def test_a_page_known_only_by_the_name_the_owner_typed_is_prepared_never_published(desk):  # noqa: F811
    a = _hand_over("c0", "好宅日常")
    start = _at(_monday(), 6)
    store.update(a["id"], created_at=start.timestamp(), resumed_at=start.timestamp())
    desk["screen"] = screen = FbPage("好宅日常")
    _run_day(_monday())
    d = _draft(a, _at(_monday(), 9))
    assert d["status"] == engine.HELD and "還沒有正式綁定" in d["hold_reason"] and d["text"]
    assert screen.calls == [] and desk.get("windows") is None          # no window, nothing opened
    assert [n["kind"] for n in _notices("好宅日常")] == ["alert"]


# ---- 5 / 6 / 7: interrupted after the press ----------------------------------------------

class _Crash(BaseException):
    pass


def _press_then_close(a: dict, day, hour=9) -> str:
    engine.tick(_at(day, hour) - timedelta(minutes=50))

    def closed():
        raise _Crash()
    social_assignment._TEST_HOOKS["after_press"] = closed
    with pytest.raises(_Crash):
        engine.tick(_at(day, hour, 1))
    social_assignment._TEST_HOOKS.clear()
    key = engine._key(a, _at(day, hour))
    run_ledger._LIVE.discard(key)                       # stand-in for 「a new process」
    return key


def test_05_closed_after_the_press_it_is_never_pressed_again(desk):  # noqa: F811
    screen = FbPage("二手書店")
    a = _bind(_hand_over("c5", "二手書店", "本週選書心得"), desk, screen)
    day = _monday()
    key = _press_then_close(a, day)
    engine.tick(_at(day, 9, 6))
    engine.tick(_at(day, 9, 30))
    d = _draft(a, _at(day, 9))
    assert d["status"] == engine.DONE and d["identity_evidence"] == "kept" and d["recovered_after_restart"]
    assert screen.calls.count("browser_commit_action") == 1 and len(screen.posts) == 1
    assert "中斷前" in d["result"] and "已在畫面上核對發文身分是「二手書店」" in d["result"]
    assert d["screen"]["identity"]["account_after_restart"] == "same"   # looked at again after the restart
    (note,) = _notices("二手書店")
    assert note["kind"] == "task_done" and run_ledger.get(key)["status"] == run_ledger.DONE


def test_06_what_was_checked_is_kept_with_the_run_and_can_be_read(desk):  # noqa: F811
    a = _bind(_hand_over("c6", "好宅日常"), desk, FbPage("好宅日常"))
    day = _monday()
    key = _press_then_close(a, day)
    kept = run_ledger.evidence(key)                      # read while the run is still unfinished
    assert kept["job_id"] == key and kept["platform"] == "facebook" and kept["destination_kind"] == "page"
    assert kept["expected_identity"] == kept["identity_seen"] == "好宅日常"
    assert kept["identity_how"] == "strong" and kept["identity_at"] > 0
    assert kept["stage"] == "pressed" and kept["stage_at"] >= kept["identity_at"]
    used = kept["authorization"]
    assert used["by"] == "auto_publish" and used["scope"]["name"] == "好宅日常" and used["until"] > used["approved_at"]
    assert set(kept) <= set(run_ledger.EVIDENCE_KEYS)
    flat = str(kept)
    post = _draft(a, _at(day, 9))["text"]
    for word in ("密碼", "password", "驗證碼", "otp", "cookie", post[:12], "目前身分", "已登入"):
        assert word.lower() not in flat.lower()            # no secret, no page text, no post


def test_06b_a_run_that_was_not_interrupted_keeps_its_record_too(desk):  # noqa: F811
    b = _bind(_hand_over("c6b", "巷口咖啡", "手沖咖啡心得"), desk, FbPage("巷口咖啡"))
    day = _monday()
    _run_day(day)
    done = run_ledger.evidence(engine._key(b, _at(day, 9)))
    assert done["identity_seen"] == "巷口咖啡" and done["identity_how"] == "strong" and done["stage"] == "pressed"
    assert _draft(b, _at(day, 9))["status"] == engine.DONE


def test_07_without_the_identity_record_it_is_never_called_published(desk):  # noqa: F811
    screen = FbPage("親子共讀")
    a = _bind(_hand_over("c7", "親子共讀", "繪本共讀心得"), desk, screen)
    day = _monday()
    key = _press_then_close(a, day)
    run_ledger._update(key, evidence={})                 # the record of what was checked is gone
    engine.tick(_at(day, 9, 6))
    engine.tick(_at(day, 9, 30))
    d = _draft(a, _at(day, 9))
    assert d["status"] == engine.UNCERTAIN and d["identity_evidence"] == "missing"
    assert "身分證據不足" in d["result"] and "沒有再發一次" in d["result"]
    assert screen.calls.count("browser_commit_action") == 1 and len(screen.posts) == 1     # not sent again
    (note,) = _notices("親子共讀")
    assert note["kind"] == "alert" and "不確定" in note["title"] and "身分證據不足" in note["body"]
    assert run_ledger.get(key)["status"] == run_ledger.UNCERTAIN


def test_07b_another_account_on_screen_after_the_restart_is_not_done_either(desk):  # noqa: F811
    screen = FbPage("城市慢跑")
    a = _bind(_hand_over("c7b", "城市慢跑", "晨跑心得"), desk, screen)
    day = _monday()
    _press_then_close(a, day)
    screen.identity = OTHER                              # someone signed in to another account meanwhile
    engine.tick(_at(day, 9, 6))
    d = _draft(a, _at(day, 9))
    assert d["status"] == engine.UNCERTAIN and d["identity_evidence"] == "account_changed"
    assert store.get(a["id"])["status"] == store.PAUSED and account_guard.paused("facebook")
    assert screen.calls.count("browser_commit_action") == 1


# ---- 8: a wrong account stops at the first time -------------------------------------------

def test_08_the_wrong_account_stops_at_once_and_stays_stopped(desk):  # noqa: F811
    screen = FbPage("露營筆記", identity=OTHER, offered=(OTHER, "別人的粉專"))
    a = _bind(_hand_over("c8", "露營筆記", "露營裝備心得"), desk, screen)
    day = _monday()
    _run_day(day)
    d = _draft(a, _at(day, 9))
    assert d["status"] == engine.HELD and "沒有用別的身分發文" in d["hold_reason"]
    assert screen.calls.count("browser_type") == 0 and screen.calls.count("browser_commit_action") == 0
    assert screen.identity == OTHER and not screen.posts                 # nothing typed, nobody else's identity used
    assert store.get(a["id"])["status"] == store.PAUSED                  # at the FIRST time
    held = account_guard.paused("facebook")
    assert held and "不是這個任務授權的帳號" in held["reason"]
    assert len([n for n in _notices("露營筆記")]) == 1
    calls = len(screen.calls)
    _run_day(day + timedelta(days=1))                                    # the next slot: nothing is tried
    assert len(screen.calls) == calls and _draft(a, _at(day + timedelta(days=1), 9)) is None
    # The owner says to go on, still signed in to the wrong account: stopped again, at once.
    account_guard.resume("facebook")
    engine.resume(a["id"])
    _run_day(day + timedelta(days=2))
    assert store.get(a["id"])["status"] == store.PAUSED and not screen.posts
    assert screen.calls.count("browser_type") == 0
    # Signed in to the right account, then told to go on: the identity is read again, then it posts.
    screen.identity, screen.offered = "露營筆記", [OTHER, "露營筆記"]
    account_guard.resume("facebook")
    # STAND-IN for the platform's own account check (by the account's profile identifier).
    assert account_guard.note_account_verified("facebook", "測試帳號", by_profile=True)
    engine.resume(a["id"])
    _run_day(day + timedelta(days=3))
    ok = _draft(a, _at(day + timedelta(days=3), 9))
    assert ok["status"] == engine.DONE and ok["screen"]["identity"]["strength"] == "strong"
    assert len(screen.posts) == 1


class _NoIdentity(FbPage):
    """The page shows the composer but says nowhere who is posting."""

    def _page(self) -> str:
        return "\n".join(self.posts)


def test_08b_an_identity_that_cannot_be_read_stops_too_but_is_not_a_wrong_account(desk):  # noqa: F811
    screen = _NoIdentity("手作烘焙")
    a = _bind(_hand_over("c8b", "手作烘焙", "家庭烘焙心得"), desk, screen)
    _run_day(_monday())
    d = _draft(a, _at(_monday(), 9))
    assert d["status"] == engine.HELD and "看不出" in d["hold_reason"]
    assert screen.calls.count("browser_type") == 0 and not screen.posts
    assert store.get(a["id"])["status"] == store.ACTIVE and not account_guard.paused("facebook")
    assert "不是這個任務授權的帳號" not in d["hold_reason"]


# ---- 9 / 10: paused, revoked, stopped - from the chat -------------------------------------

def test_09_a_paused_assignment_publishes_nothing(desk):  # noqa: F811
    conv, screen = "c9", FbPage("好宅日常")
    a = _bind(_hand_over(conv, "好宅日常"), desk, screen)
    said = _say(conv, "暫停好宅日常")
    assert said["meta"]["reason"] == "assignment_changed" and store.get(a["id"])["status"] == store.PAUSED
    day = _monday()
    _run_day(day)
    assert screen.calls == [] and not screen.posts and _draft(a, _at(day, 9)) is None
    status = _say(conv, "好宅日常的狀況")
    assert "暫停中" in status["friendly_message"]
    _say(conv, "恢復好宅日常")
    store.update(a["id"], resumed_at=_at(day + timedelta(days=1), 6).timestamp())
    _run_day(day + timedelta(days=1))
    assert len(screen.posts) == 1                                          # and it goes on afterwards


def test_10_after_the_permission_is_taken_back_nothing_goes_out(desk):  # noqa: F811
    conv, screen = "c10", FbPage("好宅日常")
    a = _bind(_hand_over(conv, "好宅日常"), desk, screen)
    day = _monday()
    _run_day(day)
    assert len(screen.posts) == 1
    said = _say(conv, "好宅日常每篇都要先給我看")
    assert said["meta"]["reason"] == "assignment_changed" and not permissions.auto_publish_allowed(a["id"], "")
    _run_day(day + timedelta(days=1))
    waiting = _draft(a, _at(day + timedelta(days=1), 9))
    assert waiting["status"] == engine.NEEDS_APPROVAL and len(screen.posts) == 1
    # Stopped for good: asked first, and only this conversation's yes does it.
    asked = _say(conv, "永久停止好宅日常")
    assert asked["meta"]["reason"] == "assignment_confirmation_asked"
    assert store.get(a["id"])["status"] == store.ACTIVE
    _say(conv, "好")
    assert store.get(a["id"])["status"] == store.STOPPED
    calls = len(screen.calls)
    _run_day(day + timedelta(days=2))
    assert len(screen.calls) == calls and len(screen.posts) == 1
