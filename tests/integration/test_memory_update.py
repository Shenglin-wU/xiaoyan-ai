"""memory_update through the real executor: remember, correct, forget, refuse a card.

Live, 「不對，她生日是 3 月 15 日」 was answered 「已幫您更正」 with nothing written.
"""

from __future__ import annotations

from app.agent import executor
from app.db import database
from app.tools import manifest


def _values():
    return [m["value"] for m in database.list_user_memories()]


def test_remember_correct_and_forget_really_change_memory():
    database.init_db()
    for m in database.list_user_memories():
        if "測試老婆" in str(m.get("value")):
            database.delete_user_memory(m["id"])

    r = executor.run_tool("memory_update", {"action": "remember", "text": "測試老婆的生日是 3 月 14 日"})
    assert r.success and r.verified and "測試老婆的生日是 3 月 14 日" in _values()

    r = executor.run_tool("memory_update", {"action": "replace", "old": "3 月 14 日",
                                            "text": "測試老婆的生日是 3 月 15 日"})
    assert r.success and r.verified, (r.error_type, r.summary)
    assert "測試老婆的生日是 3 月 15 日" in _values() and "測試老婆的生日是 3 月 14 日" not in _values()

    r = executor.run_tool("memory_update", {"action": "forget", "old": "測試老婆"})
    assert r.success and r.verified and not [v for v in _values() if "測試老婆" in v]

    r = executor.run_tool("memory_update", {"action": "remember", "text": "我的信用卡號是 4111 1111 1111 1111"})
    assert not r.success and r.error_type == "secret_refused" and not [v for v in _values() if "4111" in v]

    r = executor.run_tool("memory_update", {"action": "replace", "old": "從來沒有這筆", "text": "新的"})
    assert not r.success and r.error_type == "memory_not_found"

    manifest.record([{"tool_name": "memory_update",
                      "test_name": "test_remember_correct_and_forget_really_change_memory", "passed": True}])
