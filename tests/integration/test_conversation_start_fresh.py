"""conversation_start_fresh through the real executor and the real database.

Owner, 2026-11-09: 「把我們的對話清空 但保留log」 - 小言 answered that the owner should
press a 「開啟新對話」 button the orb does not have. Now the conversation starts again:
history and context read only what comes after, nothing is deleted, recall still finds
the old messages, and undo brings them back.
"""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from app.agent import cancellation, executor, router
from app.db import database
from app.tools import conversation_fresh, manifest


def _conv(n: int = 4) -> str:
    cid = "fresh-" + uuid.uuid4().hex[:8]
    for i in range(n):
        router._save_message(cid, "user", f"第{i}題 關於拉麵店的問題")
        router._save_message(cid, "assistant", f"第{i}個回答 拉麵店在中壢")
    return cid


def _run(cid: str, args: dict):
    cancellation.set_active(cid)
    try:
        return executor.run_tool("conversation_start_fresh", args, confirmed=False)
    finally:
        cancellation.set_active(None)


def test_clearing_hides_the_conversation_and_keeps_every_record():
    cid = _conv()
    database.save_task_state(cid, {"goal": "找拉麵店"})
    r = _run(cid, {})
    assert r.success and r.executed and r.verified, r
    assert r.data["start_fresh"] == "clear" and r.data["hidden"] == 8
    assert database.recent_messages(cid, limit=30) == []
    assert database.get_task_state(cid) == {}
    # nothing deleted: the words are still found by recall
    found = [m for m in database.search_messages(["拉麵店"], limit=50) if m["conversation_id"] == cid]
    assert len(found) == 8
    # the conversation goes on from here
    router._save_message(cid, "assistant", "好，對話清空了")
    assert [m["content"] for m in database.recent_messages(cid)] == ["好，對話清空了"]
    # the panel's history endpoint reads the same
    from app.main import app

    hist = TestClient(app).get("/api/chat/history", params={"conversation_id": cid}).json()
    assert [m["content"] for m in hist["messages"]] == ["好，對話清空了"]
    step = {"tool": "conversation_start_fresh", "success": True,
            "verification_evidence": list(r.verification_evidence)}
    assert conversation_fresh.meta_from_steps([step]) == {"start_fresh": "clear"}

    manifest.record([{"tool_name": "conversation_start_fresh",
                      "test_name": "test_clearing_hides_the_conversation_and_keeps_every_record",
                      "passed": True}])


def test_undo_brings_the_last_clearing_back_and_only_that():
    cid = _conv(2)
    _run(cid, {})
    router._save_message(cid, "user", "新的開始")
    _run(cid, {"action": "clear"})
    assert database.recent_messages(cid, limit=30) == []
    back = _run(cid, {"action": "undo"})
    assert back.success and back.data["start_fresh"] == "undo"
    assert [m["content"] for m in database.recent_messages(cid, limit=30)] == ["新的開始"]
    _run(cid, {"action": "undo"})
    assert len(database.recent_messages(cid, limit=30)) == 5
    assert _run(cid, {"action": "undo"}).error_type == "nothing_to_undo"


def test_another_conversation_is_untouched_and_no_conversation_clears_nothing():
    mine, other = _conv(1), _conv(1)
    _run(mine, {})
    assert len(database.recent_messages(other)) == 2
    cancellation.set_active(None)
    r = executor.run_tool("conversation_start_fresh", {}, confirmed=False)
    assert r.error_type == "no_conversation"


def test_it_runs_without_asking():
    from app.agent import safety

    verdict = safety.evaluate("conversation_start_fresh", {"action": "clear"})
    assert verdict["allow"] and not verdict["requires_confirmation"] and verdict["risk"] == "low"
