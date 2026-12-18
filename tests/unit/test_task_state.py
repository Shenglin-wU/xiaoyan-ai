"""Task State (§5) unit tests."""

from app.agent import task_state as ts
from app.agent import understanding as u


def test_build_new_task():
    o = u.understand("幫我調查桃園市楊梅區中正路275巷附近的實價登錄")
    s = ts.build(None, o, "c1")
    assert s["goal"] and s["entities"]["city"] == "桃園市"
    assert s["task_id"]
    assert s["conversation_id"] == "c1"


def test_followup_carries_task_id_and_entities():
    o1 = u.understand("幫我調查桃園市楊梅區中正路275巷附近的實價登錄")
    s1 = ts.build(None, o1, "c1")
    o2 = u.understand("第二個", context={"last_candidates": [{"name": "A"}, {"name": "B"}],
                                       "previous_intent": "open_result"})
    s2 = ts.build(s1, o2, "c1")
    # same task continues; prior entities carried (city not restated in "第二個")
    assert s2["task_id"] == s1["task_id"]
    assert s2["entities"].get("city") == "桃園市"


def test_fresh_instruction_starts_new_task():
    o1 = u.understand("打開記事本")
    s1 = ts.build(None, o1, "c1")
    o2 = u.understand("幫我播放一些放鬆的音樂")  # self-contained, not a follow-up
    s2 = ts.build(s1, o2, "c1")
    assert s2["task_id"] != s1["task_id"]


def test_update_after_turn_records_progress():
    s = {"goal": "x", "completed_subgoals": []}
    res = {"status": "已完成", "friendly_message": "好了",
           "steps": [{"success": True, "summary": "已開啟網頁", "tool": "browser_navigate"}],
           "context_update": {"active_browser_url": "http://a", "snapshot_revision": 3}}
    s2 = ts.update_after_turn(s, res)
    assert s2["active_browser_url"] == "http://a"
    assert s2["last_snapshot_revision"] == 3
    assert "已開啟網頁" in s2["completed_subgoals"]
    assert s2["last_tool_result"]["tool"] == "browser_navigate"


def test_compact_context_is_short_and_relevant():
    s = {"goal": "整理中正路附近的實價登錄",
         "entities": {"city": "桃園市", "road": "中正路", "location_text": "桃園市中正路"},
         "completed_subgoals": ["已開啟網頁"], "success_conditions": ["附上來源"]}
    txt = ts.compact_context(s)
    assert "目標" in txt and "中正路" in txt
    assert "location_text" not in txt  # internal field not leaked
    assert len(txt) < 300
