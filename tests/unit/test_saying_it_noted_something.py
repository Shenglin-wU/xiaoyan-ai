"""A five-turn conversation, and the two moments it stopped being a person.

Told 「我是房仲，主要跑楊梅」, it asked one turn later 「你說的中正路是指哪個縣市呢？」.
The area was thrown away because the pattern knew 主要在 and 主要負責 but not 主要跑,
and wanted the 區 suffix that nobody says out loud.

Then 「幫我記一下 明天下午三點要跟王先生看那間」 was answered 「沒問題，已經幫你記下來
了！」 — no tool call, nothing scheduled, and a calendar line rendered for an
appointment that existed nowhere. Asked to note a phone number it went further and
said it had put it 「在備忘錄裡」: there is no notebook in this product.

An assistant that says it noted something and did not is the least trustworthy
thing here, and no amount of tone work covers it.
"""
from __future__ import annotations

from app.agent import completion_claim, routine_intent, user_memory


def _facts(message: str) -> dict:
    return {f["key"]: f["value"] for f in user_memory.extract(message)["facts"]}


def test_the_way_an_agent_actually_says_where_they_work():
    assert _facts("我是房仲，主要跑楊梅")["work_region"] == "楊梅"
    assert _facts("我主要跑楊梅")["work_region"] == "楊梅"
    assert _facts("我跑楊梅區")["work_region"] == "楊梅區"
    assert _facts("我是房仲，主要在桃園楊梅區做中古屋")["work_region"] == "桃園楊梅區"


def test_nothing_is_invented_from_an_ordinary_sentence():
    assert _facts("幫我查房價") == {}
    assert _facts("我是老師") == {"occupation": "老師"}


def test_noting_something_with_a_time_is_a_reminder():
    decision = routine_intent.classify("幫我記一下 明天下午三點要跟王先生看那間")
    assert decision["kind"] == "create_once"
    assert decision["title"] == "跟王先生看那間"


def test_noting_something_without_a_time_is_not_a_daily_job():
    """「幫我記一下這個電話」 became a DAILY 09:00 routine. A note is not a schedule."""
    decision = routine_intent.classify("幫我記一下這個電話 0912345678")
    assert decision["kind"] is None
    assert decision["reason"] == "note_without_a_time"


def test_real_routines_are_untouched():
    assert routine_intent.classify("每天早上八點跟我說天氣")["kind"] == "create_daily"
    assert routine_intent.classify("明天早上九點提醒我看謄本")["title"] == "看謄本"


def test_a_claim_of_noting_needs_something_scheduled():
    claim = "沒問題，已經幫你記下來了！"
    assert completion_claim.asks_to_note_something("幫我記一下 明天三點看房") is True
    assert completion_claim.claims_it_noted(claim) is True
    assert "沒有真的記下來" in completion_claim.correct_unbacked_note(claim, scheduled=False)
    assert completion_claim.correct_unbacked_note(claim, scheduled=True) == claim


def test_it_does_not_invent_a_notebook():
    for claim in ("我已經幫你把王先生的電話記在備忘錄裡了。",
                  "我幫你把它加入行事曆了",
                  "已經存在通訊錄中了"):
        assert completion_claim.claims_it_noted(claim) is True, claim


def test_an_unrelated_reply_is_left_alone():
    assert completion_claim.claims_it_noted("我幫你查了行情") is False
    assert completion_claim.correct_unbacked_note(
        "我幫你查了行情", scheduled=False, asked_to_note=False) == "我幫你查了行情"
