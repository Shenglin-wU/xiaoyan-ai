"""「我要他執行每天的發佈貼文 他很多問題 我感覺他無法執行成功」

Installed log, 2026-11-14 18:11-18:13 (0.1.96), replayed here sentence by sentence. What
was booked was 「幫我發最新的新聞」 - no platform, no subject - so at ten the next morning
it would have been a request for headlines. See app/routines/posting.py.
"""
from __future__ import annotations

import pytest

from app.agent import claim_gate, router, routine_intent, understanding
from app.agent.skills import routine_reminder
from app.assignments import store as assignments
from app.routines import posting, store

# Phase 3 (2026-12-09): a REPEATING job that posts to a social platform is no longer booked
# as a routine. It is handed to the assignment engine (app/agent/assignment_route), which
# keeps the account, the authorisation and the record of what went out. What this file
# pinned about the old booking is now pinned about the hand-over; the routine reader itself
# (reminders, jobs that are not posts) is unchanged.


@pytest.fixture(autouse=True)
def _clean():
    store.clear_all()
    posting.forget_all()
    yield
    store.clear_all()
    posting.forget_all()


def _enabled():
    return [r for r in store.list_routines() if r.get("enabled")]


def _talked_about_posting(conv):
    router._save_message(conv, "user", "早上十點幫我PO文")
    router._save_message(conv, "assistant", "BOSS，文案內容要發什麼？另外是要發在 Facebook 還是 Threads？")
    router._save_message(conv, "user", "Facebook，你就幫我發一篇，隨便發一個新聞，要最新的新聞")
    router._save_message(conv, "assistant", "已停止，沒有繼續操作。")


FIRST = "我要你每天早上十點幫我發最新的新聞"
WHOLE = "我要你每天早上十點幫我發最新的新聞然後是跟房地產相關的"


def test_the_platform_said_a_moment_ago_is_where_the_assignment_would_post():
    conv = "daily-post"
    _talked_about_posting(conv)
    out = router._resolve_routine_command(conv, FIRST)
    # Facebook was said a moment ago, so it is a Facebook hand-over - and a Page nobody named
    # is asked for; nothing is booked or saved meanwhile.
    assert out["meta"]["reason"] == "assignment_needs_details"
    assert "哪一個粉絲專頁" in out["friendly_message"]
    assert _enabled() == [] and assignments.all_assignments() == []


def test_the_whole_sentence_books_no_routine_either():
    conv = "daily-post-whole"
    _talked_about_posting(conv)
    router._resolve_routine_command(conv, FIRST)
    assert claim_gate.skill_may_claim("routine_reminder", WHOLE)       # 然後是…的 says which kind
    assert routine_reminder._eligible(WHOLE)
    out = router._resolve_routine_command(conv, WHOLE)
    assert out["meta"]["reason"] == "assignment_needs_details"
    assert _enabled() == [] and assignments.all_assignments() == []    # not one routine, not two


def test_a_real_second_request_is_still_a_second_request():
    assert not claim_gate.skill_may_claim("routine_reminder", "播周杰倫的稻香，然後提醒我十點睡覺")
    assert not claim_gate.may_claim("每天早上十點幫我發文然後幫我訂便當")
    assert not claim_gate.may_claim("打開記事本然後把字體放大")


def test_no_need_to_confirm_is_about_a_routine_booked_before_and_posts_nothing(monkeypatch):
    """A posting routine booked by an earlier version is still there on that computer: the
    words about it are still about it."""
    from app.agent import assignment_route

    monkeypatch.setattr(assignment_route, "hand_over", lambda *a, **k: None)     # as it was booked then
    conv = "daily-post-noask"
    _talked_about_posting(conv)
    router._resolve_routine_command(conv, WHOLE)
    said = "我不用確認，你可以直接發"
    assert routine_reminder._eligible(said)
    out = router._resolve_routine_command(conv, said)
    assert out["meta"]["reason"] == "routine_posts_without_asking"
    assert "每天 10:00" in out["friendly_message"] and "Facebook" in out["friendly_message"]
    assert len(_enabled()) == 1


def test_the_same_words_with_no_routine_just_booked_are_not_ours():
    assert not routine_reminder._eligible("我不用確認，你可以直接發")
    assert router._resolve_routine_command("nothing-booked", "我不用確認，你可以直接發") is None


def test_a_post_with_nowhere_to_go_is_asked_about_not_booked():
    conv = "daily-post-where"
    out = router._resolve_routine_command(conv, "每天早上十點幫我發文")
    assert out["meta"]["reason"] == "routine_post_needs_platform"
    assert "哪個平台" in out["friendly_message"] and "還沒排" in out["friendly_message"]
    assert _enabled() == []
    assert routine_reminder._eligible("Facebook")
    answered = router._resolve_routine_command(conv, "Facebook")
    # The platform is known now: it is a Facebook hand-over, and the Page is asked for.
    assert answered["meta"]["reason"] == "assignment_needs_details"
    assert _enabled() == [] and assignments.all_assignments() == []


def test_a_platform_named_in_the_sentence_needs_no_context():
    out = router._resolve_routine_command("daily-threads", "每天早上九點在脆發一篇房地產新聞")
    assert _enabled() == []                                             # no routine beside it
    (a,) = assignments.all_assignments()
    assert a["spec"]["platform"] == "threads" and a["spec"]["topics"] == ["房地產新聞"]
    assert a["spec"]["publisher"] == "visible" and "entry_url" not in a["spec"]["destination"]
    assert not (a.get("approval") or {}).get("auto_publish")            # 「發一篇」 authorises nothing
    said = out["friendly_message"]
    assert "Threads" in said and "還沒有正式綁定" in said and "不會發布" in said


@pytest.mark.parametrize("instruction", [
    "在 Facebook 發文：我要你每天早上十點幫我發最新的新聞然後是跟房地產相關的",
    "在 Facebook 發文：每天早上十點幫我發文",
    "每天早上九點在脆發一篇房地產新聞",
])
def test_at_its_time_the_stored_instruction_is_a_post_to_a_named_platform(instruction, monkeypatch):
    """That is what lets a booked post go out without asking (router._routine_post)."""
    from app.runtime import proactive

    u = understanding.understand(instruction, {})
    assert u.get("content_task_level") in posting.POST_LEVELS, u.get("content_task_level")
    assert u.get("target_platform")
    monkeypatch.setattr(proactive, "executing_routine", lambda: True)
    assert router._routine_post(u)


def test_what_is_not_a_post_is_booked_as_it_always_was():
    out = router._resolve_routine_command("daily-news", "每天早上十點給我房地產新聞")
    assert "我會直接執行" in out["friendly_message"]
    out = router._resolve_routine_command("daily-pill", "每天早上八點提醒我吃藥")
    assert "我會提醒你" in out["friendly_message"]
    # 「發最新的新聞」 with nothing said about posting stays what it was.
    out = router._resolve_routine_command("daily-plain", FIRST)
    (routine,) = [r for r in _enabled() if "新聞" in r["instruction"] and "給我" not in r["instruction"]]
    assert routine["instruction"] == FIRST


def test_a_reminder_is_never_read_as_a_post():
    conv = "daily-remind"
    _talked_about_posting(conv)
    out = router._resolve_routine_command(conv, "每天早上九點提醒我發文")
    assert "我會提醒你" in out["friendly_message"]
    (routine,) = _enabled()
    assert routine["instruction"].startswith("提醒我：")


def test_the_title_drops_the_you():
    assert routine_intent.classify(FIRST)["title"] == "發最新的新聞"


def test_a_routine_run_does_the_job_and_says_why_a_post_did_not_go_out():
    """Installed, 11-17..11-20: the routine 「我要你每天早上十點幫我發最新的新聞」 ran every
    morning and was answered as a NEW booking (「排程已經完全鎖定」) with nothing posted -
    it names no platform - and once with 「對外發文必須由你點頭確認」."""
    from app.agent import router
    from app.runtime import proactive

    _u, _ts, plain = router._prepare_turn("幫我整理今天的房市新聞", "c_routine_plain", [])
    assert "例行工作" not in plain
    token = proactive._EXECUTING_ROUTINE.set(True)
    try:
        u, _ts, note = router._prepare_turn("我要你每天早上十點幫我發最新的新聞", "c_routine_run", [])
    finally:
        proactive._EXECUTING_ROUTINE.reset(token)
    assert "不要再設定" in note and "例行工作" in note
    assert "這次沒發出去" in note and "不要說對外發文必須由使用者確認" in note
    token = proactive._EXECUTING_ROUTINE.set(True)
    try:
        _u, _ts, chore = router._prepare_turn("每天早上幫我整理今天的房市新聞", "c_routine_chore", [])
    finally:
        proactive._EXECUTING_ROUTINE.reset(token)
    assert "例行工作" in chore and "這次沒發出去" not in chore
