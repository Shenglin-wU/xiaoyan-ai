"""空泛請求(「幫我」)要問清楚,不能讓 loop 亂猜動作(bug:一句「幫我」就打開 YouTube)。"""
from __future__ import annotations

import pytest

from app.agent import vague_request as V


def test_vague_positive():
    for m in ["幫我", "幫我一下", "幫個忙", "幫忙", "請幫我", "麻煩你幫我一下"]:
        assert V.is_vague(m), m


def test_vague_negative_real_tasks_and_greetings():
    # 招呼語不算空泛(交給正常流程);帶實際任務也不算
    for m in ["幫我查天氣", "幫我播放YouTube", "幫我寫一封信", "幫我把桌面整理好",
              "查一下匯率", "今天天氣如何", "你好", "嗨", "在嗎", ""]:
        assert not V.is_vague(m), m


def test_router_vague_asks_and_does_not_run_loop(monkeypatch):
    from app.agent import router

    def boom(*a, **k):
        raise AssertionError("agent loop must NOT run for a vague 「幫我」")

    monkeypatch.setattr(router.loop, "run_tool_loop", boom, raising=False)
    env = router.handle_chat("幫我", conversation_id="vague-test")
    assert env["meta"]["reason"] == "vague_request_clarify"
    assert "做什麼" in env["friendly_message"]


def test_router_subjectless_lookup_asks_before_provider_or_old_task(monkeypatch):
    from app.agent import router

    monkeypatch.setattr(
        router,
        "select_provider",
        lambda: (_ for _ in ()).throw(
            AssertionError("subject-less lookup must not select a provider")
        ),
    )
    env = router.handle_chat("幫我查一下", conversation_id="missing-query-subject")

    assert env["status"] == router.progress.NEEDS_USER_ATTENTION
    assert env["meta"]["reason"] == "missing_lookup_subject"
    assert env["context_update"]["missing_information"] == ["查詢主題"]
    assert env["friendly_message"] == "你想查什麼？請告訴我主題或關鍵字。"


def test_bare_action_verb_with_no_object_is_vague():
    """A lone verb names no object, so it is as empty as a lone 「幫我」.

    These carry no 「幫」, so they used to skip this module entirely and reach the
    loop, which then invented an action rather than return empty-handed: a single
    「查」 spent 40s and answered with an unrelated route lookup from earlier
    context. That is precisely the guessing this module exists to prevent.
    """
    for text in ("查", "開", "關", "找", "寫", "搜尋", "打開", "幫我寫"):
        assert V.is_vague(text) is True, text


def test_a_verb_with_an_object_is_a_real_task():
    for text in ("查天氣", "打開 LINE", "幫我寫一封請假信", "關稅新規定是什麼",
                 "幫我算 1、2、3 的平均"):
        assert V.is_vague(text) is False, text


def test_bare_verb_is_separable_from_a_contentless_request():
    """The router can still resolve a bare verb against a candidate list on screen."""
    assert V.is_bare_action_verb("開") is True
    assert V.is_bare_action_verb("播") is True
    assert V.is_bare_action_verb("幫我") is False
    assert V.is_bare_action_verb("打開 LINE") is False


# 「今天」 typed on its own started the whole morning briefing with no question
# (owner, 2026-10-15: 「他出很多東西 沒有問我」).
def test_only_a_time_word_is_asked_about():
    for m in ["今天", "今天呢？", "明天的", "週末", "現在"]:
        assert V.is_vague(m), m
        assert V.bare_time_word(m) in V.clarify_reply(m)
    for m in ["今天天氣", "今天有什麼行程", "今天幾號", "幫我查今天新聞", "明天提醒我開會"]:
        assert not V.is_vague(m), m


def test_router_asks_about_a_fresh_today(monkeypatch):
    from app.agent import router

    def boom(*a, **k):
        raise AssertionError("a bare 「今天」 must not start the loop")

    monkeypatch.setattr(router.loop, "run_tool_loop", boom, raising=False)
    monkeypatch.setattr(router, "_talked_recently", lambda cid, minutes=30: False)
    env = router.handle_chat("今天", conversation_id="bare-today")
    assert env["meta"]["reason"] == "vague_request_clarify"
    assert "今天要我幫你做什麼" in env["friendly_message"]


def test_a_time_word_right_after_a_turn_is_a_follow_up(monkeypatch):
    from app.agent import router

    monkeypatch.setattr(router, "_talked_recently", lambda cid, minutes=30: True)
    seen = {}

    def loop_ran(*a, **k):
        seen["ran"] = True
        raise RuntimeError("stop here")

    monkeypatch.setattr(router, "_execute_turn_core", loop_ran)
    try:
        router.handle_chat("今天呢？", conversation_id="today-follow-up")
    except Exception:  # noqa: BLE001
        pass
    assert seen.get("ran"), "「明天台北天氣」 then 「今天呢」 continues instead of asking"


# 「使用者沒打完誤送出去 小言要會判斷 要會回問」 (owner, 2026-10-15).
@pytest.mark.parametrize("cut", ["幫我把桌面的", "查台北的", "幫我寄給", "幫我查台北、", "幫我寫一封",
                                 "幫我寫一封信給老師，", "然後"])
def test_a_message_sent_before_it_was_finished_is_asked_about(cut):
    assert V.is_vague(cut), cut
    assert "還沒打完" in V.clarify_reply(cut)


@pytest.mark.parametrize("whole", ["好的", "是的", "這是誰的", "我想想", "真的", "我要走了",
                                   "幫我寫一封信給老師說晚安", "幫我把桌面整理好",
                                   "今天有什麼行程？", "明天下午三點開會", "打開YouTube"])
def test_finished_sentences_are_left_alone(whole):
    assert not V.is_vague(whole), whole


def test_a_short_answer_to_xiaoyans_question_is_not_cut_off(monkeypatch):
    from app.agent import router

    monkeypatch.setattr(router, "_last_reply_was_a_question", lambda cid, minutes=30: True)
    seen = {}

    def went_on(*a, **k):
        seen["ran"] = True
        raise RuntimeError("stop here")

    monkeypatch.setattr(router, "_execute_turn_core", went_on)
    try:
        router.handle_chat("桌面的", conversation_id="answers-a-question")
    except Exception:  # noqa: BLE001
        pass
    assert seen.get("ran"), "「要存到哪裡？」 → 「桌面的」 is an answer"


def test_the_model_is_told_to_ask_too():
    from app.agent import loop

    assert "看起來沒說完" in loop.SYSTEM_PROMPT
