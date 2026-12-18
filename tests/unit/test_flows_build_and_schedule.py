"""小言 drafts a flow from a goal, and a scheduled flow actually runs.

「我希望她可以自己形成工作流…也要會自己建立工作流」. Two things were missing:
a flow could only be created by dictating every step, and a routine that said
「每天九點跑我的週報流程」 never ran the flow when it fired - the stored sentence went
to the model instead, because the flow skill stood aside for anything that looked
like a booking, including its own booking coming back.
"""
from __future__ import annotations

import types

import pytest

from app.agent.skills import flow_command
from app.flows import compose


class _Response:
    def __init__(self, text: str):
        self.text = text


class _Provider:
    def __init__(self, text: str):
        self.text = text
        self.asked = []

    def build_initial_messages(self, system, user):
        self.asked.append((system, user))
        return [system, user]

    def generate(self, messages, tools):
        return _Response(self.text)


def test_a_goal_becomes_an_ordered_list_of_steps():
    provider = _Provider("1. 讀桌面的帶看紀錄.xlsx\n2. 算每個物件的帶看次數\n"
                         "3. 做成表格存到輸出資料夾")
    out = compose.propose("每週把帶看紀錄整理成表格", name="週報", provider=provider)
    assert out["steps"] == ["讀桌面的帶看紀錄.xlsx", "算每個物件的帶看次數",
                            "做成表格存到輸出資料夾"]


def test_a_drafted_step_never_acts_on_the_world_by_itself():
    provider = _Provider("1. 讀桌面的帶看紀錄.xlsx\n2. 把報表寄給老闆\n3. 存到輸出資料夾")
    out = compose.propose("整理帶看紀錄", name="週報", provider=provider)
    assert out["steps"] == ["讀桌面的帶看紀錄.xlsx", "存到輸出資料夾"]


def test_without_a_provider_nothing_is_invented():
    out = compose.propose("整理帶看紀錄", name="週報", provider=None)
    assert out["steps"] == []
    assert out["reason"] in {"no_provider", "provider_failed"}


def test_the_draft_is_only_saved_after_the_owner_says_yes(monkeypatch):
    saved = {}
    monkeypatch.setattr("app.flows.compose.propose",
                        lambda goal, name="", provider=None: {
                            "steps": ["讀桌面的成交.xlsx", "算每坪均價"], "reason": ""})
    monkeypatch.setattr("app.flows.store.save",
                        lambda name, steps: saved.update({"name": name, "steps": steps})
                        or {"name": name, "steps": steps, "replaced": False})

    drafted = flow_command.run("建立一個流程叫週報，幫我整理每週的成交資料", "conv-draft")
    assert drafted["meta"]["reason"] == "flow_drafted"
    assert saved == {}, "nothing is stored before the owner answers"

    kept = flow_command.run("可以", "conv-draft")
    assert kept["meta"]["reason"] == "flow_saved"
    assert saved["name"] == "週報" and len(saved["steps"]) == 2


def test_saying_no_to_a_draft_stores_nothing(monkeypatch):
    monkeypatch.setattr("app.flows.compose.propose",
                        lambda goal, name="", provider=None: {
                            "steps": ["讀檔案", "做表格"], "reason": ""})
    monkeypatch.setattr("app.flows.store.save",
                        lambda name, steps: pytest.fail("must not save"))

    flow_command.run("建立一個流程叫週報，幫我整理每週的成交資料", "conv-no")
    declined = flow_command.run("不要", "conv-no")
    assert declined["meta"]["reason"] == "flow_draft_declined"


def test_a_fired_routine_runs_the_flow_it_names(monkeypatch):
    booking = "每天早上九點跑我的週報流程"
    assert flow_command._eligible(booking, {"conversation_id": "c"}) is False

    monkeypatch.setattr("app.runtime.proactive.executing_routine", lambda: True)
    assert flow_command._eligible(booking, {"conversation_id": "c"}) is True


def test_the_scheduler_firing_the_booking_runs_the_saved_flow(monkeypatch):
    """End to end through the one agent path, with only the steps stubbed."""
    from app.agent import router
    from app.flows import runner, store
    import app.runtime.proactive as proactive

    store.save(name="排程測試流", steps=["查今天天氣", "把結果存成文字檔"])
    monkeypatch.setattr(runner, "run", lambda flow, owner_conversation_id="": {
        "outcome": runner.COMPLETED, "total_steps": 2, "stopped_at": {},
        "completed_steps": [{"index": 1, "instruction": "查今天天氣", "summary": "ok"},
                            {"index": 2, "instruction": "把結果存成文字檔", "summary": "ok"}]})

    token = proactive._EXECUTING_ROUTINE.set(True)
    try:
        env = router.handle_chat("每天早上九點跑我的排程測試流流程",
                                 "xiaoyan-routine-flow-test")
    finally:
        proactive._EXECUTING_ROUTINE.reset(token)

    assert env["meta"]["reason"] == "flow_run"
    assert "跑完了" in env["friendly_message"]


def test_the_owner_can_change_a_draft_before_saying_yes(monkeypatch):
    saved = {}
    monkeypatch.setattr("app.flows.compose.propose",
                        lambda goal, name="", provider=None: {
                            "steps": ["讀桌面的成交.xlsx", "算每坪均價", "做成表格"], "reason": ""})
    monkeypatch.setattr("app.flows.store.save",
                        lambda name, steps: saved.update({"name": name, "steps": steps})
                        or {"name": name, "steps": steps, "replaced": False})

    drafted = flow_command.run("建立一個流程叫週報，幫我整理每週的成交資料", "conv-edit")
    assert "第 2 步換成" in drafted["friendly_message"]
    assert flow_command._eligible("第2步換成算每坪成交總價", {"conversation_id": "conv-edit"})
    changed = flow_command.run("第2步換成算每坪成交總價", "conv-edit")
    assert changed["meta"]["reason"] == "flow_draft_changed"
    flow_command.run("刪掉第三步", "conv-edit")
    flow_command.run("再加一步：存到桌面", "conv-edit")
    assert saved == {}, "changes are not a yes"
    flow_command.run("可以", "conv-edit")
    assert saved["steps"] == ["讀桌面的成交.xlsx", "算每坪成交總價", "存到桌面"]


def test_a_change_to_a_step_that_is_not_there_is_not_a_change():
    steps = ["讀檔案", "做表格"]
    assert flow_command._edit_draft("第5步換成寄出去", steps) is None
    assert flow_command._edit_draft("刪掉第1步", ["只有一步"]) is None
    assert flow_command._edit_draft("第二步要怎麼做", steps) is None


def test_yes_to_the_flows_own_question_reaches_the_flow(monkeypatch):
    """「這樣可以嗎？」 is the flow's own question: its 「可以」 is not left to the model,
    which had answered 「已為您建立」 with nothing saved."""
    from app.agent import router

    saved = {}
    monkeypatch.setattr("app.flows.compose.propose",
                        lambda goal, name="", provider=None: {
                            "steps": ["讀檔案", "做表格"], "reason": ""})
    monkeypatch.setattr("app.flows.store.save",
                        lambda name, steps: saved.update({"name": name, "steps": steps})
                        or {"name": name, "steps": steps, "replaced": False})
    monkeypatch.setattr(router, "_answers_xiaoyans_question", lambda cid, msg: True)
    monkeypatch.setattr(router, "_save_message", lambda *a, **k: None)
    monkeypatch.setattr(router, "_with_conv", lambda env, cid, **k: env)

    flow_command.run("建立一個流程叫週報，幫我整理每週的成交資料", "conv-own-q")
    env = router._dispatch_skill("可以", "conv-own-q")
    assert env is not None and env["meta"]["reason"] == "flow_saved"
    assert saved["name"] == "週報"
