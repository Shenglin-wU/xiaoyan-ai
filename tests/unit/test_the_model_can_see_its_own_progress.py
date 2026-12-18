"""The graph tracked every step and the model never saw any of it.

task_graph recorded which subtask was current, which were verified, and what
evidence each carried — and none of it reached the model, so it had no way to
know it was two steps into a three-step job. That is how a run ended with the
question typed into ChatGPT and never sent: nothing in front of it said a step
was outstanding.

Worse, the graph the loop read came from understanding.task_graph, a key that is
never set. So the loop's graph was always empty and the graph completion gate
never ran either. Both existed; neither did anything.
"""

from __future__ import annotations

from app.agent import router, task_graph, understanding
from app.agent.loop import _with_progress


def _profile(message: str) -> dict:
    u = understanding.understand(message, {})
    u.setdefault("original_text", message)
    return router._task_profile(u)


def test_a_consultation_carries_a_real_plan_into_the_loop():
    graph = _profile("幫我用 GPT 問台灣房市")["task_graph"]
    assert len(graph["subtasks"]) == 3
    assert graph["execution_required"] is True
    assert task_graph.completion_decision(graph)["completed"] is False


def test_the_plan_reads_as_steps_a_person_would_recognise():
    note = task_graph.progress_note(_profile("幫我用 GPT 問台灣房市")["task_graph"])
    assert "共 3 步" in note
    assert "把問題輸入並送出" in note
    assert "不要收尾" in note, "the point is that it may not stop mid-way"
    assert "open_service" not in note, "internal action names are not for the reply"


def test_conversation_carries_no_plan_and_no_progress_line():
    graph = _profile("早安")["task_graph"]
    assert graph["execution_required"] is False
    assert task_graph.progress_note(graph) == ""


def test_progress_advances_only_on_verified_execution():
    graph = _profile("幫我用 GPT 問台灣房市")["task_graph"]
    graph = task_graph.note_tool_result(graph, signature="s1", success=True, verified=False,
                                        executed=True, tool="browser_navigate", input_hash="h")
    assert "目前在第 1 步" in task_graph.progress_note(graph), "executed is not finished"

    graph = task_graph.note_tool_result(graph, signature="s2", success=True, verified=True,
                                        executed=True, tool="browser_navigate", input_hash="h2")
    note = task_graph.progress_note(graph)
    assert "目前在第 2 步" in note and "已完成並驗證" in note


def test_the_progress_line_is_replaced_each_round_not_stacked():
    """Appending would leave every earlier state in the context, stale ones
    indistinguishable from the current one.

    The message is built by the PROVIDER, not here: the first version wrote
    {role, content} directly, which is the OpenAI shape, and Gemini answered
    400 「Unknown name "content"」 — breaking every live call on the default brain.
    The previous line is removed by identity for the same reason: this code does
    not get to know what shape the message is in.
    """
    from app.agent import loop

    class _Gemini:
        def append_user_nudge(self, messages, text):
            messages.append({"role": "user", "parts": [{"text": text}]})

    provider = _Gemini()
    messages = [{"role": "user", "parts": [{"text": "原始問題"}]}]
    previous = loop._with_progress(provider, messages, "進度：第 1 步", None)
    previous = loop._with_progress(provider, messages, "進度：第 2 步", previous)

    assert len(messages) == 2
    assert messages[0]["parts"][0]["text"] == "原始問題"
    assert "content" not in messages[-1], "the provider owns the message shape"
    assert "第 2 步" in messages[-1]["parts"][0]["text"]
    assert "第 1 步" not in str(messages)


class _Probe:
    """Records exactly what the loop hands the provider."""

    name = "openai"
    model = "probe"

    def __init__(self):
        self.rounds = []

    def build_initial_messages(self, system, user, history=None):
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def generate(self, messages, tools, on_delta=None, on_activity=None):
        from app.agent.providers.base import ProviderResponse

        self.rounds.append(list(messages))
        return ProviderResponse(text="好的。")

    def append_assistant(self, messages, resp):
        messages.append({"role": "assistant", "content": resp.text or ""})

    def append_user_nudge(self, messages, text):
        messages.append({"role": "user", "content": text})


def _progress_seen(message: str, conversation_id: str) -> list[str]:
    from app.agent import loop

    u = understanding.understand(message, {})
    u.setdefault("original_text", message)
    probe = _Probe()
    loop.run_tool_loop(probe, message, conversation_id=conversation_id,
                       task_profile=router._task_profile(u), max_steps=1)
    first = probe.rounds[0] if probe.rounds else []
    return [str(m.get("content")) for m in first
            if str(m.get("content", "")).startswith("【進度】")]


def test_the_loop_actually_hands_the_progress_to_the_provider():
    """Every other piece of this existed already and none of it reached the model."""
    seen = _progress_seen("幫我用 GPT 問台灣房市", "progress-probe-1")
    assert seen, "the plan must be in front of the model, not only in the graph"
    assert "共 3 步" in seen[0] and "第 1 步" in seen[0]


def test_a_conversation_turn_is_not_given_a_progress_line():
    assert _progress_seen("早安", "progress-probe-2") == []


def test_a_step_advances_only_on_evidence_that_fits_it():
    """A step used to advance on ANY verified tool, so three steps meant only
    「three verified tool calls happened」. A web search would tick off 「open the
    site the user named」, and a task genuinely finished in two calls would be
    reported unfinished."""
    graph = _profile("幫我用 GPT 問台灣房市")["task_graph"]
    for index, tool in enumerate(("web_search", "data_analyze", "create_document")):
        graph = task_graph.note_tool_result(graph, signature=f"s{index}", success=True,
                                            verified=True, executed=True, tool=tool,
                                            input_hash=f"h{index}")
    assert task_graph.completion_decision(graph)["completed"] is False
    assert "打開" in task_graph.progress_note(graph), "still on the first step"


def test_the_real_sequence_completes_however_long_it_takes():
    graph = _profile("幫我用 GPT 問台灣房市")["task_graph"]
    for index, tool in enumerate(("browser_bring_to_front", "browser_navigate",
                                  "browser_click", "browser_type",
                                  "browser_press_key", "browser_read_page")):
        graph = task_graph.note_tool_result(graph, signature=f"s{index}", success=True,
                                            verified=True, executed=True, tool=tool,
                                            input_hash=f"h{index}")
    assert task_graph.completion_decision(graph)["completed"] is True


def test_opening_the_site_without_asking_stops_on_the_asking_step():
    """The real failure: ChatGPT open, question typed, never sent."""
    graph = _profile("幫我用 GPT 問台灣房市")["task_graph"]
    graph = task_graph.note_tool_result(graph, signature="s", success=True, verified=True,
                                        executed=True, tool="browser_navigate",
                                        input_hash="h")
    assert task_graph.step_label(task_graph.current(graph)) == "把問題輸入並送出"


def test_a_step_with_no_declared_tools_accepts_anything():
    """Only the steps that name their evidence are constrained; the rest keep the
    previous behaviour rather than being silently blocked."""
    assert task_graph.step_accepts({"action": "compose"}, "anything_at_all") is True
    assert task_graph.step_accepts(None, "anything_at_all") is True


def test_pressing_a_key_is_not_asking_a_question():
    """A live run opened ChatGPT, pressed keys, took screenshots, never typed the
    question — and all three steps showed done, because press_key matched
    「把問題輸入並送出」. A keypress with nothing entered submits nothing."""
    assert task_graph.step_accepts({"action": "ask_question"}, "browser_press_key") is False
    assert task_graph.step_accepts({"action": "ask_question"}, "browser_type") is True


def test_a_snapshot_is_not_having_read_the_answer():
    """Perceiving the page is what every step needs; it is not the answer."""
    assert task_graph.step_accepts({"action": "read_answer"}, "browser_snapshot") is False
    assert task_graph.step_accepts({"action": "read_answer"}, "browser_read_page") is True


def test_the_run_that_never_typed_does_not_complete():
    graph = _profile("幫我用 GPT 問台灣房市")["task_graph"]
    for index, tool in enumerate(("browser_navigate", "browser_snapshot",
                                  "browser_press_key", "browser_screenshot",
                                  "browser_switch_tab")):
        graph = task_graph.note_tool_result(graph, signature=f"s{index}", success=True,
                                            verified=True, executed=True, tool=tool,
                                            input_hash=f"h{index}")
    assert task_graph.completion_decision(graph)["completed"] is False
    assert task_graph.step_label(task_graph.current(graph)) == "把問題輸入並送出"
