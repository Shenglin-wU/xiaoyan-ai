"""Owner, 2026-11-10: 「我需要小言有學習能力」 - one of the gaps told to them: a fixed
route that answered the wrong thing took the same sentence the same way the next day,
because 「不對」 taught only the model."""

from __future__ import annotations

import pytest

from app.agent import claim_gate, lessons, route_lessons, router, task_complexity

_ASKED = "幫我打開youtube 我要看最新房地產新聞"
_FIXED = {"status": "已完成", "friendly_message": "這是今天的六則房地產新聞：…", "steps": [], "confirmation": None,
          "meta": {"reason": "news_list", "tool_loop": False}, "metrics": {"llm_rounds": 0}}
_BY_MODEL = {"status": "已完成", "friendly_message": "已經在 YouTube 播最新的房地產新聞了。", "steps": [],
             "confirmation": None, "meta": {}, "metrics": {"llm_rounds": 2}}
_WRONG_JOB = lambda system, user: "做錯事"                        # noqa: E731
_A_DETAIL = lambda system, user: "細節"                           # noqa: E731


def _fixed():
    return {**_FIXED, "meta": dict(_FIXED["meta"]), "metrics": dict(_FIXED["metrics"])}


def test_a_bare_no_after_a_fixed_answer_is_thought_over_and_kept_when_the_job_was_wrong():
    route_lessons.note_reply("c1", _ASKED, _fixed())
    assert route_lessons.correction("c1", "不對", call=_WRONG_JOB) == _ASKED
    assert route_lessons.goes_to_model("anything") is True, "forced for the rest of this turn"
    assert "不對" in route_lessons.loop_note(_ASKED) and "六則房地產新聞" in route_lessons.loop_note(_ASKED)
    assert "先想清楚" in route_lessons.collect("c1", _BY_MODEL, wait_s=5)
    route_lessons.end_turn()
    assert route_lessons.goes_to_model("今天天氣怎麼樣") is False
    assert route_lessons.goes_to_model("幫我打開 YouTube 我要看最新房地產新聞") is True
    assert claim_gate.may_claim(_ASKED) is False and claim_gate.skill_may_claim("youtube_play", _ASKED) is False
    assert "六則房地產新聞" in route_lessons.loop_note(_ASKED), "told to the model on a later day too"


def test_a_bare_no_to_an_answer_that_read_the_sentence_right_keeps_its_shortcut():
    """「幫我算 3600 的百分之十五」 → 540 → 「不對」: thought over now, not kept."""
    route_lessons.note_reply("c1", "幫我算 3600 的百分之十五", {**_fixed(), "friendly_message": "3,600 × 15 ÷ 100 = 540"})
    assert route_lessons.correction("c1", "不對", call=_A_DETAIL) == "幫我算 3600 的百分之十五"
    assert route_lessons.collect("c1", _BY_MODEL, wait_s=5) == ""
    route_lessons.end_turn()
    assert route_lessons.listing() == [] and claim_gate.may_claim("幫我算 3600 的百分之十五") is True


def test_nothing_is_promised_when_the_same_shortcut_answered_again():
    route_lessons.note_reply("c2", _ASKED, _fixed())
    route_lessons.correction("c2", "不對", call=_WRONG_JOB)
    assert route_lessons.collect("c2", _fixed(), wait_s=5) == ""


@pytest.mark.parametrize("verdict,kept", [("做錯事", True), ("細節", False), (None, False)])
def test_a_correction_with_words_is_kept_only_when_the_job_was_wrong(verdict, kept):
    route_lessons.note_reply("c1", _ASKED, _fixed())
    assert route_lessons.correction("c1", "不對，我是要你在 YouTube 播給我看", call=lambda s, u: verdict) == ""
    note = route_lessons.collect("c1", _BY_MODEL, wait_s=5)
    assert bool(note) is kept and route_lessons.goes_to_model(_ASKED) is kept


def test_what_is_not_a_correction_of_a_fixed_answer_teaches_nothing():
    route_lessons.note_reply("c1", _ASKED, _BY_MODEL)                 # the model answered: lessons learn there
    assert route_lessons.correction("c1", "不對", call=_WRONG_JOB) == ""
    route_lessons.note_reply("c1", _ASKED, _fixed())
    assert route_lessons.correction("c1", "那明天呢", call=_WRONG_JOB) == ""   # an ordinary next request
    route_lessons.note_reply("c1", _ASKED, _fixed())
    assert route_lessons.correction("c1", "不對", busy=True, call=_WRONG_JOB) == ""   # a task runs or waits
    question = {**_fixed(), "friendly_message": "要查哪個城市的天氣？", "meta": {"reason": "weather_needs_place"}}
    route_lessons.note_reply("c1", _ASKED, question)                  # 小言 asked: 「不對」 is not about a route
    assert route_lessons.correction("c1", "不對", call=_WRONG_JOB) == ""
    route_lessons.note_reply("c1", "好", _fixed())                     # too short to be a request
    assert route_lessons.correction("c1", "不對", call=_WRONG_JOB) == ""
    assert route_lessons.collect("c1", _BY_MODEL, wait_s=5) == "" and route_lessons.listing() == []


def test_it_can_be_listed_and_forgotten():
    route_lessons.note_reply("c1", _ASKED, _fixed())
    route_lessons.correction("c1", "不對", call=_WRONG_JOB)
    route_lessons.collect("c1", _BY_MODEL, wait_s=5)
    route_lessons.end_turn()
    assert [m["request"] for m in route_lessons.listing()] == [_ASKED]
    assert route_lessons.forget("房地產") == 1 and route_lessons.goes_to_model(_ASKED) is False


def test_a_shortcut_decision_is_handed_to_the_loop():
    shortcut = task_complexity.classify("3600 的百分之十五是多少")
    assert task_complexity.is_provider_forbidden(shortcut)
    handed = task_complexity.handed_to_the_model(shortcut)
    assert handed.level == task_complexity.TaskComplexity.L2 and handed.owner == "agent_loop"
    assert handed.escalated_from == shortcut.owner
    loop = task_complexity.classify("幫我寫一篇介紹台灣夜市的短文")
    assert task_complexity.handed_to_the_model(loop) is loop


def test_through_the_router_a_bare_no_reruns_the_earlier_request(monkeypatch):
    seen = []

    def decide(message, conversation_id, **kwargs):
        seen.append((message, kwargs["_route_decision"].owner))
        return _fixed() if len(seen) == 1 else {**_BY_MODEL, "meta": {}, "metrics": {"llm_rounds": 2}}

    monkeypatch.setattr(router, "_execute_turn_decision", decide)
    monkeypatch.setattr(lessons, "enabled", lambda: True)
    monkeypatch.setattr(lessons, "_default_call", lambda system, user: "無")     # no principle to keep
    monkeypatch.setattr(route_lessons, "judge", lambda *a, **k: True)
    router._execute_turn_core("3600 的百分之十五是多少", "conv-route-lesson")
    reply = router._execute_turn_core("不對", "conv-route-lesson")
    assert seen[1][0] == "3600 的百分之十五是多少", "the earlier request, not the word 不對"
    assert seen[0][1] != "agent_loop" and seen[1][1] == "agent_loop"
    assert "先想清楚" in reply["friendly_message"] and reply["meta"].get("route_lesson") is True
    assert route_lessons.goes_to_model("3600的百分之十五是多少") is True
    router._execute_turn_core("今天星期幾", "conv-route-lesson")
    assert seen[2][0] == "今天星期幾", "nothing stays forced for the next turn"


def test_with_learning_off_a_bare_no_is_still_thought_over_and_nothing_is_kept(monkeypatch):
    seen = []
    monkeypatch.setattr(router, "_execute_turn_decision",
                        lambda message, conversation_id, **k: (seen.append(message), _fixed())[1])
    router._execute_turn_core("3600 的百分之十五是多少", "conv-off")
    router._execute_turn_core("不對", "conv-off")
    assert seen == ["3600 的百分之十五是多少"] * 2 and route_lessons.listing() == []
