"""memory_versions through the real executor, the real database and real version files.

Owner, 2026-11-12: 「記憶整理加上版本還原」. Memory only ever grew: the same thing kept
twice in other words, guesses that a later statement made pointless, fragments that
were never a fact - and no way to have yesterday's memory back. The model's reading of
the rows is scripted here (it answers by what each row says); everything else is real.
"""
from __future__ import annotations

import json
import re

import pytest

from app.agent import executor, memory_tidy, memory_versions, user_memory
from app.db import database
from app.tools import manifest


def _values() -> list[str]:
    return sorted(m["value"] for m in database.list_user_memories())


def _seed() -> None:
    database.clear_user_memories()
    for path in memory_versions._files():
        path.unlink()
    keep = database.upsert_user_memory
    keep(user_memory.FACT, "tc1", "我平常使用繁體中文", confidence=0.9, source="explicit")
    keep(user_memory.FACT, "tc2", "我喜歡用繁體中文回覆", confidence=0.9, source="explicit")
    keep(user_memory.FACT, "agent", "我是房仲", confidence=0.5, source="inferred")
    keep("profile", "occupation", "房仲，在範例房屋", confidence=0.8, source="stated")
    keep(user_memory.FACT, "report", "主人下週三要交季報", confidence=0.5, source="inferred")
    keep("preference", "frag", "看範例社區2", confidence=0.7, source="stated")
    keep(user_memory.FACT, "wife1", "我老婆喜歡吃芒果", confidence=0.9, source="explicit")
    keep(user_memory.FACT, "wife2", "我老婆喜歡吃芒果。", confidence=0.5, source="inferred")
    keep("preference", "rule:excel", "以後 Excel 的檔名都加上日期", confidence=0.8, source="stated")


def _scripted(prompt: str) -> str:
    """What a careful reader would answer, found by what each numbered row says."""
    number = {}
    for n, text in re.findall(r"^\[(\d+)\] [^｜]+｜[^｜]*｜(.+)$", prompt, re.M):
        number[text.strip()] = int(n)
    assert "以後 Excel 的檔名都加上日期" not in number          # a rule is not a memory fact
    return json.dumps({
        "same": [{"keep": number["我是房仲"], "drop": [number["房仲，在範例房屋"]]},          # the wrong way round
                 {"keep": number["我平常使用繁體中文"], "drop": [number["我喜歡用繁體中文回覆"]]}],
        "outdated": [{"n": number["主人下週三要交季報"], "why": "日期已經過了"}],
        "not_a_fact": [{"n": number["看範例社區2"], "why": "只是一次性的指令"}],
    }, ensure_ascii=False)


@pytest.fixture()
def seeded(monkeypatch):
    _seed()
    monkeypatch.setattr(memory_tidy, "_ask", _scripted)
    yield
    database.clear_user_memories()


def _run(args: dict):
    return executor.run_tool("memory_versions", args, confirmed=False)


def test_a_tidy_merges_drops_guesses_and_leaves_what_the_owner_said(seeded):
    before = _values()

    r = _run({"action": "tidy"})

    assert r.success and r.executed and r.verified, r
    now = _values()
    # the same words twice: one is left, the one the owner said
    assert now.count("我老婆喜歡吃芒果") == 1 and "我老婆喜歡吃芒果。" not in now
    # the guess goes, the owner's own statement stays - whichever the model wanted kept
    assert "我是房仲" not in now and "房仲，在範例房屋" in now
    # a guess past its date goes
    assert "主人下週三要交季報" not in now
    # two things the owner said in different words are NOT merged unasked, and a stated
    # fragment is not removed: both are named as doubts
    assert "我喜歡用繁體中文回覆" in now and "看範例社區2" in now
    doubts = [d["value"] for d in r.data["doubts"]]
    assert "看範例社區2" in doubts and "我喜歡用繁體中文回覆" in doubts
    assert "以後 Excel 的檔名都加上日期" in now                       # rules are never touched
    assert "還原記憶" in r.summary and "看範例社區2" in r.summary
    assert len(before) - len(now) == 3

    manifest.record([{"tool_name": "memory_versions",
                      "test_name": "test_a_tidy_merges_drops_guesses_and_leaves_what_the_owner_said",
                      "passed": True}])


def test_a_tidy_can_be_taken_back_and_the_taking_back_too(seeded):
    before = _values()
    _run({"action": "tidy"})
    tidied = _values()
    assert tidied != before

    listed = _run({"action": "list"})
    assert listed.success and any(v["reason"] == "整理前" for v in listed.data["versions"])

    back = _run({"action": "restore"})
    assert back.success and back.verified, back
    assert _values() == before
    assert "我是房仲" in back.data["back"]

    again = _run({"action": "restore"})                         # the way back from the way back
    assert again.success and _values() == tidied


def test_a_fact_forgotten_by_mistake_comes_back(seeded):
    assert executor.run_tool("memory_update", {"action": "forget", "old": "芒果"}, confirmed=False).success
    assert not any("芒果" in v for v in _values())

    back = _run({"action": "restore"})

    assert back.success and "我老婆喜歡吃芒果" in _values()


def test_memory_as_it_stood_yesterday(seeded, monkeypatch):
    from datetime import timedelta

    real_now = memory_versions._now
    yesterday_noon = real_now().replace(hour=12, minute=0, second=0, microsecond=0) - timedelta(days=1)
    monkeypatch.setattr(memory_versions, "_now", lambda: yesterday_noon)
    database.upsert_user_memory(user_memory.FACT, "y", "我昨天說我住楊梅", confidence=0.9, source="stated")
    early_today = real_now().replace(hour=3, minute=5, second=0, microsecond=0)
    monkeypatch.setattr(memory_versions, "_now", lambda: early_today)
    memory_versions.snapshot("before_digest")                   # the day's first version: how yesterday ended
    monkeypatch.setattr(memory_versions, "_now", real_now)
    database.upsert_user_memory(user_memory.FACT, "t", "今天才記的一件事", confidence=0.9, source="stated")

    back = _run({"action": "restore", "days_ago": 1})

    assert back.success, back
    now = _values()
    assert "我昨天說我住楊梅" in now and "今天才記的一件事" not in now


def test_with_nothing_to_go_back_to_it_says_so(seeded):
    for path in memory_versions._files():
        path.unlink()
    r = _run({"action": "restore"})
    assert not r.success and r.error_type == "version_not_found"
    assert _run({"action": "restore", "version": "20200101-000000"}).error_type == "version_not_found"


def test_when_the_model_cannot_be_asked_only_identical_words_are_merged(seeded, monkeypatch):
    monkeypatch.setattr(memory_tidy, "_ask", lambda prompt: None)

    r = _run({"action": "tidy"})

    assert r.success
    now = _values()
    assert "我老婆喜歡吃芒果。" not in now and "我是房仲" in now and "主人下週三要交季報" in now
    assert "連不上 AI" in r.summary
