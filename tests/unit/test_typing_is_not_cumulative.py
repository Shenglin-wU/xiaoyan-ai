"""小言 opened the user's real ChatGPT, typed the question — and typed it again.

The prompt box held 「請分析一下2026年台灣房市的現況與未來趨勢請分析一下2026年台灣房市
的現況與未來趨勢」, and the question was never sent. Two separate faults:

Typing is cumulative, so repeating it is not a no-op. type_text reported success
from "n characters were sent", never from observing them land, so a type that had
in fact worked could be retried and doubled. Selecting first makes it idempotent.

And a consultation had no requested_actions, so the Task Graph carried
execution_required=False — a gate that passes immediately. The run could stop
with the question sitting unsent and nothing objected.
"""

from __future__ import annotations

from app.agent import task_graph, understanding
from app.browser import existing_browser_executor as executor


def test_typing_replaces_so_a_repeat_cannot_double_the_text(monkeypatch):
    sent, keys = [], []
    monkeypatch.setattr(executor.keyboard, "send_text_guarded",
                        lambda t, interval=0.0, window=None, guard=None: ((sent.append(t), len(t))[1], ""))
    monkeypatch.setattr(executor.keyboard, "press_key", lambda k: (keys.append(k), True)[1])

    executor.type_text("請分析台灣房市")
    executor.type_text("請分析台灣房市")

    assert keys == ["ctrl+a", "ctrl+a"], "each entry selects what is there first"
    assert sent == ["請分析台灣房市", "請分析台灣房市"]


def test_appending_is_still_possible_when_it_is_what_was_asked_for(monkeypatch):
    keys = []
    monkeypatch.setattr(executor.keyboard, "send_text_guarded",
                        lambda t, interval=0.0, window=None, guard=None: (len(t), ""))
    monkeypatch.setattr(executor.keyboard, "press_key", lambda k: (keys.append(k), True)[1])

    result = executor.type_text("補一句", replace=False)

    assert keys == [], "no selection, so the existing value is kept"
    assert result["replaced"] is False


def test_a_consultation_carries_the_steps_it_owes():
    u = understanding.understand("幫我用 GPT 問台灣房市", {})
    assert u["requested_actions"] == ["open_service", "ask_question", "read_answer"]
    graph = task_graph.build("t", "幫我用 GPT 問台灣房市", "L2", u)
    assert graph["execution_required"] is True
    assert task_graph.completion_decision(graph)["completed"] is False


def test_a_publish_turn_keeps_its_own_gate_even_when_it_names_a_service():
    u = understanding.understand("幫我用 GPT 寫一篇房市貼文，然後發到 Facebook", {})
    assert "read_answer" not in u["requested_actions"], "publish has its own gate and authorization"


def test_talking_about_a_service_owes_no_steps():
    assert understanding.understand("ChatGPT 是什麼", {})["requested_actions"] == []
