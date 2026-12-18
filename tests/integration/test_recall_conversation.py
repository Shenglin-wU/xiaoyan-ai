"""recall_conversation through the real executor: past messages, any conversation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.agent import executor
from app.db import database
from app.db.models import Message
from app.tools import manifest


def _say(conv, role, text, days_ago=0):
    # Aware, as the app's own models write it: sqlmodel 0.0.4x refuses a naive datetime
    # (a fresh install today gets that version).
    at = datetime.now(timezone.utc) - timedelta(days=days_ago)
    with database.get_session() as s:
        s.add(Message(conversation_id=conv, role=role, content=text, created_at=at))
        s.commit()


def _run(args):
    return executor.run_tool("recall_conversation", args, confirmed=False)


def test_older_messages_from_any_conversation_are_found():
    database.init_db()
    _say("recall-old", "user", "幫我找中壢好吃的拉麵", days_ago=6)
    _say("recall-old", "assistant", "推薦你「麵屋輝」，在中壢火車站附近，湯頭很濃。", days_ago=6)
    _say("recall-new", "user", "今天天氣如何", days_ago=0)
    _say("bench-check-x", "user", "拉麵測試不該出現", days_ago=0)

    r = _run({"query": "拉麵"})
    assert r.success and r.verified
    texts = " ".join(h["text"] for h in r.data["hits"])
    assert any("拉麵" in h["text"] for h in r.data["hits"])
    assert "不該出現" not in texts                          # benchmark checks are skipped

    both = _run({"query": "麵屋輝"})
    assert both.success and both.data["hits"][0]["who"] == "小言"

    week = _run({"days_back": 7, "query": "中壢"})
    assert week.data["hits"] and week.data["span"]
    today_only = _run({"from_day": "今天", "query": "拉麵"})
    # This test's own six-day-old messages, by their own words: another test's messages of
    # today that also say 中壢 (the whole run shares one database) are not what is asked.
    assert not any("中壢好吃" in h["text"] or "麵屋輝" in h["text"] for h in today_only.data["hits"])

    manifest.record([{"tool_name": "recall_conversation",
                      "test_name": "test_older_messages_from_any_conversation_are_found",
                      "passed": True}])


def test_nothing_found_and_nothing_asked_are_honest():
    database.init_db()
    none = _run({"query": "完全不存在的字串xyz"})
    assert none.success and none.data["hits"] == [] and "找不到" in none.summary
    empty = _run({})
    assert not empty.success and empty.error_type == "no_query"


def test_a_hit_carries_the_other_half_and_a_wildcard_is_no_word():
    database.init_db()
    _say("recall-pair", "user", "推薦我新竹的咖哩", days_ago=4)
    _say("recall-pair", "assistant", "可以試試「咖哩小館」，在新竹東門市場。", days_ago=4)
    r = _run({"query": "新竹 咖哩"})
    asked = [h for h in r.data["hits"] if h["who"] == "使用者"]
    assert asked and "咖哩小館" in asked[0]["reply"]
    day = _run({"query": "*", "days_back": 5})
    assert day.success and day.data["query"] == [] and day.data["hits"]


def test_a_secret_in_an_old_message_is_not_brought_back():
    database.init_db()
    _say("recall-secret", "user", "我的 Gmail 密碼是 hunter2abc 幫我記一下", days_ago=1)
    r = _run({"query": "Gmail"})
    assert r.data["hits"] and all("hunter2abc" not in h["text"] for h in r.data["hits"])
    assert "沒有帶出來" in r.data["hits"][0]["text"]



def test_many_benchmark_messages_do_not_hide_the_owners():
    """199 benchmark messages filled the newest-rows window and the owner's were never seen."""
    database.init_db()
    _say("orb", "user", "提醒我週五交報告", days_ago=1)
    for i in range(60):
        _say(f"bench-noise-{i}", "user", f"測試訊息 {i}")
    r = _run({"query": "*", "days_back": 3})
    assert r.success and any("交報告" in h["text"] for h in r.data["hits"])
