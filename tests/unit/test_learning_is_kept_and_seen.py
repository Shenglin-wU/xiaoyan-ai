"""Owner, 2026-11-10: 「我需要小言有學習能力」.

小言 already learned in a dozen places; three things made it not feel like learning:
a principle learned from a correction could be squeezed out of the prompt (or stored
without a word), a word heard wrong and corrected was heard wrong again the next day,
and nothing learned could be seen in one place.
"""

from __future__ import annotations

import concurrent.futures

from app.agent import lessons, tool_selection, user_memory
from app.db import database
from app.voice import learned_words, voice_lexicon


def _said(conv: str, *turns: tuple[str, str]) -> None:
    from app.db.models import Message

    database.init_db()
    with database.get_session() as s:
        for role, content in turns:
            s.add(Message(conversation_id=conv, role=role, content=content))
        s.commit()


# ── a learned principle always reaches the model ────────────────────────────
def _memories():
    lesson_rows = [{"kind": "preference", "key": f"rule:lesson:{i}", "value": f"原則{i}：這樣做"} for i in range(5)]
    profile = [{"kind": user_memory.PROFILE, "key": f"p{i}", "value": f"個人資料{i}"} for i in range(9)]
    facts = [{"kind": "fact", "key": "kid", "value": "女兒讀國三"},
             {"kind": "fact", "key": "x", "value": "不相關的事"}]
    return lesson_rows, profile, facts


def test_lessons_are_not_squeezed_out_by_a_long_profile():
    # 9 profile facts filled the limit of 8: every lesson - and the fact the message
    # names - was cut by the final slice.
    lesson_rows, profile, facts = _memories()
    chosen = user_memory.select_relevant("女兒讀國三要準備什麼", profile + lesson_rows + facts, limit=8)
    assert all(m in chosen for m in lesson_rows)
    assert all(m in chosen for m in profile)
    assert facts[0] in chosen                       # named in the message
    assert "從糾正學到的原則" in user_memory.recall_note(chosen)


def test_only_the_newest_lessons_ride_on_every_turn():
    many = [{"kind": "preference", "key": f"rule:lesson:{i}", "value": f"原則{i}"} for i in range(30)]
    stated = [{"kind": "preference", "key": "rule:以後檔名加日期", "value": "以後檔名前面加日期"}]
    chosen = user_memory.select_relevant("幫我做一份清單", many + stated, limit=8)
    kept = [m for m in chosen if m["key"].startswith("rule:lesson:")]
    assert kept == many[:user_memory.LESSONS_ON_EVERY_TURN]      # the list is newest first
    assert stated[0] in chosen                      # what the owner stated is never cut


def test_a_lesson_that_was_not_ready_is_said_with_the_next_reply():
    # It was stored and never mentioned: the owner did not know a rule had been made.
    slow: concurrent.futures.Future = concurrent.futures.Future()
    lessons._PENDING["late-1"] = slow
    assert lessons.collect("late-1", wait_s=0.01) == ""
    assert lessons.collect("late-1", wait_s=0.01) == ""          # still thinking
    slow.set_result("使用者說三點沒講上下午時，指的是下午三點")
    assert lessons.collect("late-1") == "使用者說三點沒講上下午時，指的是下午三點"
    assert lessons.collect("late-1") == ""                        # said once


# ── a word heard wrong and corrected is learned ─────────────────────────────
def test_a_correction_of_a_word_that_sounds_the_same_is_a_mishearing():
    heard = "這間開架一千三百八十萬"
    assert learned_words.spot("不是開架，是開價", heard) == ("開架", "開價")
    assert learned_words.spot("不是「開架」是「開價」啦", heard) == ("開架", "開價")
    assert learned_words.spot("我說開價不是開架", heard) == ("開架", "開價")
    assert learned_words.spot("是開價，不是開架", heard) == ("開架", "開價")
    assert learned_words.spot("不是台男是台南", "幫我查台男的天氣") == ("台男", "台南")
    assert learned_words.spot("不是小顏，是小言才對", "小顏早安") == ("小顏", "小言")
    # 捲舌 / 不捲舌 and ㄣ / ㄥ are the same to a recogniser.
    assert learned_words.sounds_alike("市價", "四嫁") and learned_words.sounds_alike("新竹", "星竹")


def test_a_change_of_mind_is_not_a_mishearing():
    assert learned_words.spot("不是三點是四點", "三點提醒我開會") is None
    assert learned_words.spot("是楊梅不是台北", "查台北的實價登錄") is None
    assert learned_words.spot("不是上午是下午", "明天上午開會") is None
    assert learned_words.spot("不是開架是開價", "幫我寫一篇文章") is None      # that word was never heard
    assert learned_words.spot("不是開價是開價", "這間開價多少") is None
    assert learned_words.spot("這不是我要的", "幫我查天氣") is None


def test_a_learned_word_leads_the_recognisers_hints_and_can_be_forgotten():
    assert "開價" not in voice_lexicon.stt_entity_prompt_snippet()
    learned_words.learn("開架", "開價")
    learned_words.learn("台男", "台南")
    snippet = voice_lexicon.stt_entity_prompt_snippet()
    assert snippet.index("台南") < snippet.index("開價") < snippet.index("Threads")    # newest first
    assert [d["meant"] for d in learned_words.listing()] == ["台南", "開價"]
    assert learned_words.forget("開價") == 1
    assert "開價" not in voice_lexicon.stt_entity_prompt_snippet()


def test_the_same_correction_twice_is_one_word_and_the_opposite_takes_it_back():
    learned_words.learn("開架", "開價")
    assert learned_words.learn("開架", "開價")["count"] == 2
    assert len(learned_words.listing()) == 1
    learned_words.learn("開價", "開架")             # the owner meant the other one after all
    assert [(d["heard"], d["meant"]) for d in learned_words.listing()] == [("開價", "開架")]


def test_the_turn_that_corrects_a_word_says_what_was_kept():
    _said("heard-1", ("user", "這間開架一千三百八十萬"), ("assistant", "好的，開架一千三百八十萬。"))
    assert learned_words.note_correction("heard-1", "不是開架，是開價")
    note = learned_words.collect("heard-1")
    assert "開價" in note and "開架" in note
    assert learned_words.collect("heard-1") == ""
    assert learned_words.hint_words() == ["開價"]
    # Not a correction of a word: nothing kept, nothing said.
    _said("heard-2", ("user", "三點提醒我開會"), ("assistant", "好。"))
    assert not learned_words.note_correction("heard-2", "不是三點是四點")
    assert learned_words.collect("heard-2") == ""


def test_the_router_learns_from_the_turn_and_says_so():
    import inspect

    from app.agent import router

    source = inspect.getsource(router)
    assert "learned_words.note_correction(conversation_id, message)" in source
    assert "learned_words.collect(conversation_id)" in source


# ── what was learned can be asked for ───────────────────────────────────────
def test_asking_what_was_learned_brings_the_tool():
    for said in ("你學到了什麼", "你有在學習嗎", "你有學習能力嗎？", "你最近學會了什麼", "忘掉你學的那個做法",
                 "你會不會自己學習", "把語氣恢復原本的"):
        assert "learned" in tool_selection.select_families(said), said
    for said in ("幫我查學區", "我想學英文，推薦方法", "今天天氣如何"):
        assert "learned" not in tool_selection.select_families(said), said
