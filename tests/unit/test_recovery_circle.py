"""Noticing a circle and changing course (app.agent.recovery), replayed on the visual live test
dd9b748b's own sequence of screens and clicks. Offline: scripted model, stand-in tools."""

from __future__ import annotations

import pytest

from app.agent import executor, loop, progress, recovery, turn_context
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.tools import results

# What desktop_look said in the live run (its own words, two looks of each screen).
QUESTION_1 = {"window_title": "確認另存新檔", "visible_text": ["確認另存新檔", "會議紀錄_原始.txt 已經存在。",
                                                              "您要取代它嗎？", "是(Y)", "否(N)"],
              "dialogs": ["確認另存新檔：會議紀錄_原始.txt 已經存在。您要取代它嗎？"]}
QUESTION_2 = {"window_title": "確認另存新檔", "visible_text": ["確認另存新檔", "會議紀錄_原始.txt 已經存在。",
                                                              "您要取代它嗎？", "是(Y)", "否(N)"],
              "dialogs": ["會議紀錄_原始.txt 已經存在。 您要取代它嗎？"]}
SAVE_AS_1 = {"window_title": "另存新檔", "visible_text": [
    "另存新檔", "runtime > autonomous_live > visual_prepared_20261203 > test_files", "搜尋 test_files", "組合管理",
    "新增資料夾", "名稱", "修改日期", "類型", "大小", "會議紀錄_原始.txt", "2026/12/3 上午 10:28", "文字文件", "1 KB",
    "檔案名稱(N): C:\\Users\\example\\Desktop\\newxiaoyan\\runtime\\autonomous_live\\visual_prepared_20261203\\test_files\\會議紀錄_修改.txt",
    "存檔類型(T): 文字文件(*.txt)", "隱藏資料夾", "編碼(E): UTF-8", "存檔(S)", "取消"], "dialogs": []}
SAVE_AS_2 = {"window_title": "另存新檔", "visible_text": [
    "另存新檔", "runtime > autonomous_live > visual_prepared_20261203 > test_files", "搜尋 test_files", "組合管理",
    "新增資料夾", "名稱 修改日期 類型 大小", "會議紀錄_原始.txt 2026/12/3 上午 10:28 文字文件 1 KB",
    "檔案名稱(N): C:\\Users\\example\\Desktop\\newxiaoyan\\runtime\\autonomous_live\\visual_prepared_20261203\\test_files\\會議紀錄_修改.txt",
    "存檔類型(T): 文字文件(*.txt)", "隱藏資料夾", "編碼(E): UTF-8", "存檔(S)", "取消"], "dialogs": ["另存新檔"]}
NOTEPAD = {"window_title": "會議紀錄_原始.txt - 記事本",
           "visible_text": ["會議紀錄", "日期：2026-12-03", "地點：三樓會議室", "出席人數：5 人", "結論：待確認"]}


def _click(t: recovery.Tracker, label: str, rev: int):
    args = {"target_id": "v2", "look_revision": rev}
    verdict = t.before("desktop_click_visual", args, label=label)
    if verdict is None:
        t.acted("desktop_click_visual", args, label=label)
    return verdict


def test_two_looks_at_the_same_screen_are_one_state_and_different_screens_are_not():
    g = {k: recovery._bigrams(recovery.state_text("desktop_look", v))
         for k, v in (("q1", QUESTION_1), ("q2", QUESTION_2), ("s1", SAVE_AS_1), ("s2", SAVE_AS_2), ("n", NOTEPAD))}
    assert recovery.same_state(g["q1"], g["q2"]) and recovery.same_state(g["s1"], g["s2"])
    assert not recovery.same_state(g["q1"], g["s1"]) and not recovery.same_state(g["n"], g["s1"])


def test_the_live_circle_is_noticed_then_refused_then_stopped():
    t = recovery.Tracker()
    assert t.observed("desktop_look", QUESTION_1) == ""
    assert _click(t, "否(N)", 2) is None
    assert t.observed("desktop_look", SAVE_AS_1) == ""
    assert _click(t, "存檔(S)", 3) is None
    note = t.observed("desktop_look", QUESTION_2)                  # back at the question
    assert "和之前看過的一樣" in note and "否(N)" in note
    assert _click(t, "否(N)", 4) is None                           # backing out is never refused
    note = t.observed("desktop_look", SAVE_AS_2)                   # back at Save As
    assert "存檔(S)" in note
    first = _click(t, "存檔(S)", 5)                                 # the circle itself
    # Caught as the same intention (存檔 after the back-out from the replace question) - or, without
    # that, as the same action on the same screen; either way refused, not sent.
    assert first is not None and not first["stop"] and "沒有" in first["message"] and "做" in first["message"]
    assert first["data"].get("same_intention") or first["data"].get("repeated_action")
    second = _click(t, "存檔(S)", 5)
    assert second is not None and second["stop"] and "任務還沒有完成" in second["message"]
    assert "另存新檔" in second["message"]


def test_working_through_a_list_is_not_a_circle():
    lst = {"window_title": "訂單清單", "visible_text": ["訂單清單", "A001 王先生", "A002 陳小姐", "A003 林先生"]}
    t = recovery.Tracker()
    for label, detail in (("A001 王先生", "A001"), ("A002 陳小姐", "A002"), ("A003 林先生", "A003")):
        t.observed("desktop_look", lst)
        assert _click(t, label, 1) is None
        t.observed("desktop_look", {"window_title": "訂單 " + detail, "visible_text": ["訂單 " + detail, "金額 1,200"]})
        assert _click(t, "返回", 2) is None


def test_acting_without_looking_first_is_not_judged_and_escape_is_always_allowed():
    t = recovery.Tracker()
    assert t.before("desktop_press_key", {"key": "ctrl+s"}) is None
    t.acted("desktop_press_key", {"key": "ctrl+s"})
    assert t.before("desktop_press_key", {"key": "ctrl+s"}) is None    # no look in between: nothing known
    t.observed("desktop_look", QUESTION_1)
    t.acted("desktop_press_key", {"key": "escape"})
    t.observed("desktop_look", QUESTION_2)
    assert t.before("desktop_press_key", {"key": "escape"}) is None


def test_the_same_action_from_a_different_screen_is_not_a_repeat():
    t = recovery.Tracker()
    t.observed("desktop_look", SAVE_AS_1)
    _click(t, "存檔(S)", 1)
    t.observed("desktop_look", NOTEPAD)
    assert _click(t, "存檔(S)", 2) is None


@pytest.fixture
def visual_tools_offered(monkeypatch):
    from app.tools import contracts, manifest, registry

    registry.ensure_loaded()
    for name in ("desktop_look", "desktop_click_visual"):
        monkeypatch.setattr(registry._REGISTRY[name], "state", contracts.STABLE)
        monkeypatch.setattr(registry._REGISTRY[name], "has_integration_test", True)
    real = manifest.has_passing_test
    monkeypatch.setattr(manifest, "has_passing_test",
                        lambda n, v=None: n in ("desktop_look", "desktop_click_visual") or real(n, v))


def test_in_the_loop_the_circle_ends_without_another_model_request(monkeypatch, visual_tools_offered):
    looks = iter([QUESTION_1, SAVE_AS_1, QUESTION_2, SAVE_AS_2])
    labels = {"2": "否(N)", "3": "存檔(S)", "4": "否(N)", "5": "存檔(S)"}
    ran = []

    def run_tool(name, args, **kw):
        ran.append((name, dict(args or {})))
        if name == "desktop_look":
            return results.ok("看過畫面", dict(next(looks)), executed=True, verified=True)
        return results.ok("點了", {}, executed=True, verified=True, verification_evidence=["foreground_changed"])

    monkeypatch.setattr(executor, "run_tool", run_tool)
    from app.tools import desktop_look

    monkeypatch.setattr(desktop_look, "target_label", lambda a: labels.get(str(a.get("look_revision")), ""))

    def look(n):
        return ProviderResponse(tool_calls=[ToolCall("desktop_look", {"question": f"q{n}"}, f"l{n}")])

    def click(rev, n):
        return ProviderResponse(tool_calls=[ToolCall("desktop_click_visual", {"target_id": "v2", "look_revision": rev}, f"c{n}")])

    script = [look(1), click(2, 1), look(2), click(3, 2), look(3), click(4, 3), look(4), click(5, 4), click(5, 5),
              ProviderResponse(text="這句不應該被要求產生")]
    provider = ScriptedProvider(script)
    owner = "用記事本打開測試檔，把出席人數加 2，另存新檔"
    turn_context.set_owner_text(owner)
    try:
        res = loop.run_tool_loop(provider, owner, conversation_id="circle-1")
    finally:
        turn_context.set_owner_text("")
    clicks = [a.get("look_revision") for n, a in ran if n == "desktop_click_visual"]
    assert clicks == [2, 3, 4]                                      # the repeated 存檔 was never sent
    assert res["status"] == progress.PARTIAL and "任務還沒有完成" in res["friendly_message"]
    steps = res.get("steps") or []
    assert any(s.get("error_type") == "same_action_on_the_same_screen" for s in steps)
    assert any("和之前看過的一樣" in str(s.get("summary") or "") for s in steps if s.get("tool") == "desktop_look")
