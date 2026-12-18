"""Auto memory (2026-10-22, item 7 of the GitHub list): what the owner mentioned in
passing is kept once a day, a fact that changed keeps its old value with the date, and
recall offers the facts that fit the question."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from app.agent import memory_digest, memory_history, user_memory
from app.db import database

TAIPEI = timezone(timedelta(hours=8))


@pytest.fixture(autouse=True)
def _clean(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_history, "_path", lambda: tmp_path / "history.jsonl")
    for m in database.list_user_memories():
        database.delete_user_memory(m["id"], record=False)
    memory_digest._LAST_TRY["at"] = 0.0
    yield
    for m in database.list_user_memories():
        database.delete_user_memory(m["id"], record=False)


def _say(conversation: str, text: str, when: datetime) -> None:
    from app.db.models import Message

    database.ensure_conversation(conversation) if hasattr(database, "ensure_conversation") else None
    with database.get_session() as s:
        s.add(Message(conversation_id=conversation, role="user", content=text,
                      created_at=when.astimezone(timezone.utc)))
        s.commit()


def test_a_changed_or_forgotten_fact_keeps_its_old_value():
    row = database.upsert_user_memory("fact", "home", "我住桃園楊梅", source="stated")
    database.upsert_user_memory("fact", "home", "我住新竹竹北", source="stated")
    database.delete_user_memory(row["id"])
    found = memory_history.entries()
    assert [(e["old"], e["new"]) for e in found] == [("我住桃園楊梅", "我住新竹竹北"), ("我住新竹竹北", "")]
    note = memory_history.note_for("我以前住哪？")
    assert "我住桃園楊梅" in note and "改成「我住新竹竹北」" in note
    assert memory_history.note_for("今天天氣如何") == ""


def test_a_correction_through_the_tool_reads_old_to_new():
    from app.tools import memory as memory_tool

    memory_tool._update({"action": "remember", "text": "我老婆的生日是 3 月 14 日"})
    memory_tool._update({"action": "replace", "old": "3 月 14 日", "text": "我老婆的生日是 3 月 15 日"})
    last = memory_history.entries()[-1]
    assert last["old"] == "我老婆的生日是 3 月 14 日" and last["new"] == "我老婆的生日是 3 月 15 日"


def test_yesterday_s_passing_mentions_are_kept_once(monkeypatch):
    now = datetime(2026, 10, 22, 8, 0, tzinfo=TAIPEI)
    _say("c1", "幫我查會考日期，我女兒今年國三", now - timedelta(hours=20))
    _say("routine-9", "每天早上報天氣", now - timedelta(hours=20))
    _say("c1", "今天的事", now)                                    # today: not yet
    database.upsert_user_memory("fact", "car", "我開 Toyota Altis", source="stated")
    asked = []

    def ask(prompt):
        asked.append(prompt)
        return json.dumps({"facts": [
            {"text": "主人的女兒今年國三", "replaces": ""},
            {"text": "我開 Toyota Altis", "replaces": ""},                 # already kept
            {"text": "主人的網銀密碼是 abc12345", "replaces": ""},          # a secret
        ]})

    told = []
    monkeypatch.setattr(database, "get_setting", lambda k, d=None: d)
    monkeypatch.setattr(database, "set_setting", lambda k, v: told.append(("set", k, v)))
    facts = memory_digest.run(now, ask=ask, tell=lambda f: told.append(f))
    assert [f["text"] for f in facts] == ["主人的女兒今年國三"]
    assert "我女兒今年國三" in asked[0] and "每天早上報天氣" not in asked[0] and "今天的事" not in asked[0]
    assert "我開 Toyota Altis" in asked[0]                                # the kept facts are shown
    kept = {m["value"]: m["source"] for m in database.list_user_memories()}
    assert kept["主人的女兒今年國三"] == "inferred" and not any("密碼" in v for v in kept)
    assert ("set", memory_digest.LAST_RUN_KEY, "2026-10-22") in told and told[-1] == facts


def test_a_guess_replaces_a_guess_but_never_what_the_owner_said(monkeypatch):
    database.upsert_user_memory("fact", "a", "主人在台北上班", source="inferred")
    database.upsert_user_memory("fact", "b", "我住桃園楊梅", source="stated")
    reply = json.dumps({"facts": [{"text": "主人改到新竹上班", "replaces": "主人在台北上班"},
                                  {"text": "主人住新竹", "replaces": "我住桃園楊梅"}]})
    facts = memory_digest.digest(["我調到新竹上班了", "最近都住新竹"], ask=lambda p: reply)
    values = {m["value"] for m in database.list_user_memories()}
    assert "主人在台北上班" not in values and "主人改到新竹上班" in values
    assert "我住桃園楊梅" in values and "主人住新竹" in values           # kept beside, not replaced
    assert facts[0]["replaced"] == "主人在台北上班"


def test_it_runs_once_a_day_after_three_and_retries_a_failure(monkeypatch):
    store = {}
    monkeypatch.setattr(database, "get_setting", lambda k, d=None: store.get(k, d))
    monkeypatch.setattr(database, "set_setting", lambda k, v: store.__setitem__(k, v))
    assert not memory_digest.due(datetime(2026, 10, 22, 2, 30, tzinfo=TAIPEI))
    assert memory_digest.due(datetime(2026, 10, 22, 3, 5, tzinfo=TAIPEI))
    monkeypatch.setattr(memory_digest, "said_yesterday", lambda now=None: ["我女兒國三"])

    def broken(prompt):
        raise OSError("network")

    assert memory_digest.run(datetime(2026, 10, 22, 9, tzinfo=TAIPEI), ask=broken) == []
    assert memory_digest.due(datetime(2026, 10, 22, 9, tzinfo=TAIPEI))       # not marked: tried again
    memory_digest._LAST_TRY["at"] = 0.0
    memory_digest.run(datetime(2026, 10, 22, 9, tzinfo=TAIPEI), ask=lambda p: '{"facts": []}')
    assert not memory_digest.due(datetime(2026, 10, 22, 23, tzinfo=TAIPEI))


def test_recall_offers_the_facts_that_fit_the_question():
    for i in range(12):
        database.upsert_user_memory("fact", f"x{i}", f"主人喜歡第 {i} 號口味的冰淇淋", source="inferred")
    database.upsert_user_memory("fact", "kid", "主人的女兒今年國三，明年考會考", source="inferred")
    note = user_memory.recall("會考是哪一天？我女兒要考")
    assert "女兒今年國三" in note and "從對話記下的" in note


def test_the_scheduler_tick_starts_the_daily_digest(monkeypatch):
    import threading

    from app.runtime import proactive

    ran = threading.Event()
    monkeypatch.setattr(memory_digest, "due", lambda now=None: True)
    monkeypatch.setattr(memory_digest, "run", lambda *a, **k: ran.set() or [])
    proactive.tick(handler=lambda message, conversation_id: {"outcome": "done"})
    assert ran.wait(5)
