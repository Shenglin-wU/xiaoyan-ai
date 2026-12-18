"""小言 could be taught a skill and shown one. It could not notice.

That is the difference an assistant makes: asked for the same report three
Mondays running, a person says 「要我固定幫你做嗎？」 without being told to. This
counts what is already stored — no new recording, no watching — and offers once.

Conservative on purpose: three times rather than two, the same job rather than
the same words, never for anything risky, and never twice for the same habit.
"""

from __future__ import annotations

import uuid

import pytest

from app.agent import repetition


def _turns(*texts):
    return [{"role": "user", "content": t} for t in texts]


def test_the_same_job_asked_three_ways_is_one_habit():
    """Exact matching finds almost nothing: 本週 and 這週 differ by one character."""
    habit = repetition.find_habit(_turns(
        "幫我整理本週成交", "整理這週的成交", "麻煩整理本週成交一下"))
    assert habit["found"] is True
    assert habit["occurrences"] == 3


def test_twice_is_a_coincidence():
    assert repetition.find_habit(_turns("幫我整理本週成交", "整理這週的成交"))["found"] is False


def test_three_different_jobs_are_not_a_habit():
    assert repetition.find_habit(_turns("查台北房價", "幫我寫貼文", "打開記事本"))["found"] is False


@pytest.mark.parametrize("risky", ["把檔案刪掉", "幫我發文到臉書", "幫我轉帳"])
def test_nothing_risky_is_ever_proposed_as_a_routine(risky):
    assert repetition.find_habit(_turns(risky, risky, risky, risky))["found"] is False


def test_the_offer_is_a_question_and_quotes_them_back():
    habit = repetition.find_habit(_turns(
        "幫我整理本週成交", "整理這週的成交", "麻煩整理本週成交一下"))
    offer = repetition.offer(habit)
    assert "要我把它記成一個技能嗎" in offer
    assert "整理" in offer, "it should quote what they actually asked for"


def test_an_offer_is_made_once_and_not_again():
    """Offering after every repeat is nagging, not noticing."""
    from app.agent.router import _save_message

    conversation = "habit-test-" + uuid.uuid4().hex[:8]
    for text in ("幫我整理本週成交", "整理這週的成交", "麻煩整理本週成交一下"):
        _save_message(conversation, "user", text)
        _save_message(conversation, "assistant", "好")

    assert repetition.suggestion_for(conversation), "the third time earns an offer"
    assert repetition.suggestion_for(conversation) == "", "and only one"


def test_the_offer_only_rides_on_a_turn_that_is_the_habit(monkeypatch):
    """「換工作音樂」 asked three times; the offer then arrived on 「有收到我的訊息嗎」."""
    from app.agent import repetition
    from app.db import database

    history = [{"role": "user", "content": "換工作音樂"},
               {"role": "assistant", "content": "好"},
               {"role": "user", "content": "幫我換工作音樂"},
               {"role": "assistant", "content": "好"},
               {"role": "user", "content": "換一下工作音樂"},
               {"role": "assistant", "content": "好"}]
    offered = []
    monkeypatch.setattr(repetition, "already_offered", lambda key: False)
    monkeypatch.setattr(repetition, "remember_offer", lambda key: offered.append(key))

    monkeypatch.setattr(database, "recent_messages",
                        lambda cid, limit=8, **kw: history + [{"role": "user", "content": "有收到我的訊息嗎"}])
    assert repetition.suggestion_for("c") == ""
    assert offered == []

    monkeypatch.setattr(database, "recent_messages",
                        lambda cid, limit=8, **kw: history + [{"role": "user", "content": "換工作音樂"}])
    assert "換工作音樂" in repetition.suggestion_for("c")
