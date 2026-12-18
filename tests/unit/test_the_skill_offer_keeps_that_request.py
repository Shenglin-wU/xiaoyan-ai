"""「要我把它記成一個技能嗎？」 has to mean something when it is answered.

「我是要他記住檢查大腦 他怎麼會變房屋速記?」: the offer was only a sentence, so the
answer 「技能」 was read as a new question and 小言 listed an unrelated skill.
"""
from __future__ import annotations

from app.agent import repetition


def test_an_answer_to_the_offer_is_recognised():
    assert repetition.answer_to_offer("好") == "yes"
    assert repetition.answer_to_offer("技能") == "yes"
    assert repetition.answer_to_offer("幫我記起來") == "yes"
    assert repetition.answer_to_offer("不用") == "no"


def test_a_new_request_is_not_an_answer():
    for text in ("檢查大腦", "你覺得呢", "幫我查一下今天的天氣", "要我把它記成技能嗎？"):
        assert repetition.answer_to_offer(text) == "", text


def test_the_kept_request_becomes_the_skill_that_was_repeated():
    sentence = repetition.teach_sentence("檢查大腦")
    assert "檢查大腦" in sentence

    from app.agent.skills import teach_skill

    parsed = teach_skill.parse_teach(sentence)
    assert parsed and parsed["name"] == "檢查大腦"
    assert parsed["definition"]


def test_the_offer_is_remembered_and_cleared(monkeypatch):
    stored: dict = {}
    monkeypatch.setattr("app.db.database.set_setting",
                        lambda k, v: stored.__setitem__(k, v))
    monkeypatch.setattr("app.db.database.get_setting",
                        lambda k, d=None: stored.get(k, d))

    repetition.remember_pending("c1", {"example": "檢查大腦", "key": "檢查大腦"})
    assert repetition.pending_offer("c1")["example"] == "檢查大腦"
    assert repetition.pending_offer("other") == {}
    repetition.clear_pending()
    assert repetition.pending_offer("c1") == {}
