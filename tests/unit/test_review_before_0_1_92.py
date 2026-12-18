"""What an independent review found before 0.1.92 was built (2026-11-12), outside the
background jobs (those are in test_background_jobs.py) and the slip-of-the-tongue rules
(test_a_slip_of_the_tongue_is_put_right.py). Each case here was reproduced first.
"""
from __future__ import annotations

import pytest

from app.agent import (completion_claim, confirmation_resolver, direct_local_tasks, memory_tidy, memory_versions,
                       user_memory)
from app.browser import site_profiles
from app.db import database
from app.tools import memory as memory_tool
from app.voice import wake_names


@pytest.fixture()
def clean_memory():
    database.init_db()
    with memory_versions.bulk():
        database.clear_user_memories()
    for path in memory_versions._files():
        path.unlink()
    database.set_setting("user_default_region", None)
    yield
    with memory_versions.bulk():
        database.clear_user_memories()
    for path in memory_versions._files():
        path.unlink()
    database.set_setting("user_default_region", None)


def _values():
    return sorted(m["value"] for m in database.list_user_memories())


# -- a short yes / no ------------------------------------------------------------------
@pytest.mark.parametrize("said", ["刪掉", "刪除", "繼續", "這個", "開始", "發布", "對了", "好像不太對"])
def test_another_actions_verb_is_not_a_yes_to_this_question(said):
    """「要送出嗎？」 answered 「刪掉」 sent the LINE message: the shared reader fell back on
    the confirmation reader, whose yes words include the verbs of what IT confirms."""
    assert confirmation_resolver.short_answer(said) == ""
    assert direct_local_tasks._line_answer(said) == ""


@pytest.mark.parametrize("said,kind", [
    ("好", "yes"), ("好喔", "yes"), ("可以吧", "yes"), ("嗯好", "yes"), ("要", "yes"),
    ("不用了", "no"), ("算了", "no"), ("好，取消", "no"), ("不要了", "no"),
])
def test_the_words_every_yes_or_no_question_takes(said, kind):
    assert confirmation_resolver.short_answer(said) == kind


def test_the_line_question_keeps_its_own_verbs():
    assert direct_local_tasks._line_answer("好的，送出") == "yes"
    assert direct_local_tasks._line_answer("送出") == "yes"
    assert direct_local_tasks._line_answer("先不要，別傳") == "no"
    for said in ("不發", "別發", "留著"):                      # were a no before the shared reader changed
        assert direct_local_tasks._line_answer(said) == "no"


@pytest.mark.parametrize("said", ["去吧", "做吧", "就這樣"])
def test_a_yes_that_ends_in_a_particle_is_still_a_yes(said):
    """The particle was taken off before the word was looked up, so these answered nothing."""
    assert confirmation_resolver.short_answer(said) == "yes"


@pytest.mark.parametrize("said,value", [
    ("記住：每週五整理記憶卡的照片", "每週五整理記憶卡的照片"),
    ("記住我每個月要備份記憶卡", "備份記憶卡"),
])
def test_a_fact_about_a_memory_card_is_still_a_fact(said, value):
    facts = user_memory.extract(said)["facts"]
    assert any(value in str(f.get("value")) for f in facts), facts


def test_remember_this_and_tidy_keeps_the_fact():
    facts = user_memory.extract("記住我住桃園楊梅，然後把記憶整理一下")["facts"]
    assert any(f.get("key") == "home_region" for f in facts), facts


# -- memory: what is and is not a command to forget -------------------------------------
@pytest.mark.parametrize("said", ["把記憶裡重複的刪掉", "把記憶中過時的清除", "把記憶還原到刪除之前",
                                  "幫我整理記憶，重複的刪掉", "記憶有哪些版本可以還原"])
def test_looking_after_memory_is_not_a_command_to_forget(said, clean_memory):
    """The first wiped ALL memory; the third would have deleted every fact holding 「之前」."""
    database.upsert_user_memory(user_memory.FACT, "a", "主人之前住在台北", confidence=0.9, source="stated")
    database.upsert_user_memory(user_memory.FACT, "b", "主人吃素", confidence=0.9, source="stated")

    parsed = user_memory.extract(said)
    result = user_memory.capture(said)

    assert not parsed["clear_all"] and not parsed["forget"] and not parsed["facts"]
    assert not result["cleared"] and not result["forgotten"]
    assert _values() == ["主人之前住在台北", "主人吃素"]


@pytest.mark.parametrize("said", ["把記憶清空", "把你的記憶全部刪掉", "把記憶裡的東西都清掉", "清除所有記憶"])
def test_clearing_everything_still_clears_everything(said):
    assert user_memory.extract(said)["clear_all"]


def test_one_sentence_is_one_version(clean_memory):
    """Three facts in a sentence made three versions, and 「還原記憶」 took back the last."""
    database.upsert_user_memory(user_memory.FACT, "a", "主人吃素", confidence=0.9, source="stated")
    before = len(memory_versions._files())

    with memory_versions.bulk():
        pass
    memory_versions.snapshot("before_change")
    with memory_versions.bulk():
        user_memory._capture({"clear_all": False, "forget": [], "refused": [], "facts": [
            {"kind": user_memory.FACT, "key": "x", "value": "主人養了一隻貓", "confidence": 0.9, "source": "stated"},
            {"kind": user_memory.FACT, "key": "y", "value": "主人的車是白色的", "confidence": 0.9, "source": "stated"}]})

    assert len(memory_versions._files()) - before == 1
    target = memory_versions.pick()
    assert memory_versions.restore(target["id"])["ok"] and _values() == ["主人吃素"]


def test_a_correction_is_taken_back_whole(clean_memory):
    """A correction is a delete and a write; each kept its own version, and the way back
    led to the moment between them - the old value gone, the new one not yet there."""
    database.upsert_user_memory(user_memory.FACT, "a", "太太生日是 3 月 14 日", confidence=0.9, source="stated")

    done = memory_tool._update({"action": "replace", "old": "太太生日", "text": "太太生日是 3 月 15 日"})
    assert done.success and _values() == ["太太生日是 3 月 15 日"]

    back = memory_versions.restore(memory_versions.pick()["id"])

    assert back["ok"] and _values() == ["太太生日是 3 月 14 日"]


def test_a_restore_takes_the_region_setting_with_it(clean_memory):
    user_memory.capture("我住在桃園市楊梅區")
    assert database.get_setting("user_default_region", None)
    kept = memory_versions.snapshot("manual")
    user_memory.capture("忘記我住哪裡")
    assert not database.get_setting("user_default_region", None)

    assert memory_versions.restore(kept["id"])["ok"]

    assert database.get_setting("user_default_region", None) == "桃園市楊梅區"


# -- memory tidy -------------------------------------------------------------------------
def test_the_same_words_under_two_profile_keys_are_two_facts(clean_memory):
    database.upsert_user_memory(user_memory.PROFILE, "home_region", "桃園市楊梅區", confidence=0.9, source="stated")
    database.upsert_user_memory(user_memory.PROFILE, "work_region", "桃園市楊梅區", confidence=0.9, source="stated")
    database.upsert_user_memory(user_memory.FACT, "a", "主人吃素", confidence=0.9, source="stated")
    database.upsert_user_memory(user_memory.FACT, "b", "主人吃素。", confidence=0.9, source="stated")

    result = memory_tidy.tidy(ask=lambda prompt: '{"same": [], "outdated": [], "not_a_fact": []}')

    kept = {(m["kind"], m["key"]) for m in database.list_user_memories()}
    assert (user_memory.PROFILE, "home_region") in kept and (user_memory.PROFILE, "work_region") in kept
    assert len(result["merged"]) == 1                              # the two 「主人吃素」


def test_a_tidy_never_takes_a_profile_row_away(clean_memory):
    import json
    import re

    database.upsert_user_memory(user_memory.PROFILE, "home_region", "桃園市楊梅區", confidence=0.5, source="inferred")
    database.upsert_user_memory(user_memory.FACT, "a", "主人住在桃園市楊梅區的社區", confidence=0.5, source="inferred")

    def ask(prompt):
        n = {v: int(re.search(r"^\[(\d+)\] [^\n]*" + re.escape(v) + "$", prompt, re.M).group(1))
             for v in ("桃園市楊梅區", "主人住在桃園市楊梅區的社區")}
        return json.dumps({"same": [{"keep": n["主人住在桃園市楊梅區的社區"], "drop": [n["桃園市楊梅區"]]}],
                           "outdated": [{"n": n["桃園市楊梅區"], "why": "過期"}], "not_a_fact": []})

    memory_tidy.tidy(ask=ask)

    assert any(m["key"] == "home_region" for m in database.list_user_memories())


@pytest.mark.parametrize("a,b,one", [
    ("主人的電話是 0912345678", "主人的電話是 0912345679", False),      # a digit apart
    ("主人喜歡吃香菜", "主人不喜歡吃香菜", False),
    ("主人每週三開會", "主人每週五開會", False),
    ("主人吃素", "主人吃素，不吃蛋", False),
    ("主人住在桃園楊梅", "主人住在桃園楊梅的社區", True),
])
def test_two_things_the_owner_said_are_one_only_when_one_holds_the_other(a, b, one):
    assert memory_tidy._alike({"value": a}, {"value": b}) is one


# -- the called name in typed text ------------------------------------------------------
def test_typed_the_last_word_after_a_comma_is_not_the_name():
    said = "幫我寫一張卡片給我女兒，小華"
    assert wake_names.strip_called_name(said, ["小言"], need_separator=True) == said
    assert wake_names.strip_called_name("幫我查天氣，小言", ["小言"]) == "幫我查天氣"          # spoken: still taken off


def test_typed_the_name_on_a_line_of_its_own_is_taken_off():
    assert wake_names.strip_called_name("小言\n幫我查天氣", ["小言"], need_separator=True) == "幫我查天氣"
    assert wake_names.strip_called_name("小言台北天氣", ["小言"], need_separator=True) == "小言台北天氣"


# -- a site's own name -------------------------------------------------------------------
@pytest.mark.parametrize("address,site", [
    ("term.ptt.cc", "ptt.cc"), ("www.ptt.cc/bbs", "ptt.cc"), ("https://www.591.com.tw/x", "591.com.tw"),
    ("www.books.com.tw", "books.com.tw"), ("bbc.co.uk", "bbc.co.uk"), ("m.youtube.com", "youtube.com"),
    ("http://192.168.1.5:8800/a", "192.168.1.5"), ("http://[::1]:8800/", "[::1]"), ("localhost:8800", "localhost"),
])
def test_a_sites_own_name(address, site):
    assert site_profiles.registrable(address) == site


# -- what backs 「記下了」 ----------------------------------------------------------------
def test_looking_at_the_versions_does_not_back_a_claim_to_have_remembered():
    assert not completion_claim.step_kept_something(
        {"success": True, "tool": "memory_versions", "verification_evidence": ["versions_read:3"]})
    assert completion_claim.step_kept_something(
        {"success": True, "tool": "memory_versions", "verification_evidence": ["memory_reread", "version_matched"]})
    assert completion_claim.step_kept_something({"success": True, "tool": "memory_update"})
    assert completion_claim.step_kept_something({"success": True, "tool": "reminder_create"})
    assert not completion_claim.step_kept_something({"success": False, "tool": "memory_update"})
