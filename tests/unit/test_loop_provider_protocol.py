"""The conversation the loop sends must be one every provider API accepts.

Each test drives the REAL loop against a REAL provider adapter (Claude / OpenAI /
Gemini) whose HTTP stream is scripted offline, records every request body, and
checks it the way the provider would: a tool call answered by exactly one result
before anything else, no empty assistant turn, tools declared whenever the history
holds tool calls, the system prompt present. No network, no keys, no browser.
"""

from __future__ import annotations

import copy
import json
import threading
import time
import uuid

import pytest

from app.agent import loop
from app.agent.providers import base
from app.agent.providers.claude import ClaudeAgentProvider
from app.agent.providers.gemini import GeminiAgentProvider
from app.agent.providers.openai_compat import OpenAIAgentProvider
from app.tools.results import ToolResult


# ── scripted HTTP stream ────────────────────────────────────────────────────
class _Stream:
    def __init__(self, lines, status=200):
        self._lines = lines
        self.status_code = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        if self.status_code != 200:
            import httpx

            request = httpx.Request("POST", "https://example.invalid")
            raise httpx.HTTPStatusError("err", request=request,
                                        response=httpx.Response(self.status_code, request=request))

    def read(self):
        return b""

    def iter_lines(self):
        lines = self._lines() if callable(self._lines) else self._lines
        for line in lines:
            yield line


class _Server:
    """Hands out one scripted stream per request and records each body."""

    def __init__(self, streams):
        self.streams = list(streams)
        self.bodies: list[dict] = []

    def client(self, **_kw):
        server = self

        class _Client:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def stream(self, method, url, json=None, headers=None, **_k):
                server.bodies.append(copy.deepcopy(json))
                if not server.streams:
                    raise AssertionError("an unexpected extra request was sent")
                item = server.streams.pop(0)
                if isinstance(item, BaseException):
                    raise item
                return _Stream(item)

        return _Client()


def _sse(events):
    return ["data: " + json.dumps(e, ensure_ascii=False) for e in events]


def claude_text(text, stop="end_turn"):
    events = [{"type": "message_start", "message": {"usage": {}}}]
    if text:
        events += [{"type": "content_block_start", "index": 0,
                    "content_block": {"type": "text", "text": ""}},
                   {"type": "content_block_delta", "index": 0,
                    "delta": {"type": "text_delta", "text": text}}]
    if stop:
        events.append({"type": "message_delta", "delta": {"stop_reason": stop}})
        events.append({"type": "message_stop"})
    return _sse(events)


def claude_tools(calls, stop="tool_use", raw_json=None):
    events = [{"type": "message_start", "message": {"usage": {}}}]
    for i, (cid, name, args) in enumerate(calls):
        events.append({"type": "content_block_start", "index": i,
                       "content_block": {"type": "tool_use", "id": cid, "name": name}})
        events.append({"type": "content_block_delta", "index": i,
                       "delta": {"type": "input_json_delta",
                                 "partial_json": raw_json if raw_json is not None
                                 else json.dumps(args, ensure_ascii=False)}})
    events.append({"type": "message_delta", "delta": {"stop_reason": stop}})
    return _sse(events)


def openai_text(text, finish="stop"):
    chunk = {"choices": [{"delta": {"content": text}, "finish_reason": finish}]}
    return _sse([chunk])


def openai_tools(calls, finish="tool_calls"):
    deltas = [{"index": i, "id": cid, "function": {"name": name,
                                                  "arguments": json.dumps(args)}}
              for i, (cid, name, args) in enumerate(calls)]
    return _sse([{"choices": [{"delta": {"tool_calls": deltas}, "finish_reason": finish}]}])


def gemini_text(text, finish="STOP"):
    return _sse([{"candidates": [{"content": {"parts": [{"text": text}] if text else []},
                                  "finishReason": finish}]}])


def gemini_tools(calls):
    parts = [{"functionCall": {"name": name, "args": args}} for _cid, name, args in calls]
    return _sse([{"candidates": [{"content": {"parts": parts}, "finishReason": "STOP"}]}])


# ── what each API accepts ───────────────────────────────────────────────────
def check_claude(body):
    msgs = body["messages"]
    assert msgs[0]["role"] == "user", msgs[0]
    has_tool_use = False
    for i, m in enumerate(msgs):
        content = m["content"]
        if isinstance(content, list):
            for block in content:
                if block.get("type") == "text":
                    assert block["text"].strip(), f"empty text block in message {i}"
        if m["role"] != "assistant":
            continue
        assert content, f"empty assistant turn at {i}"
        ids = [b["id"] for b in content if isinstance(b, dict) and b.get("type") == "tool_use"]
        if not ids:
            continue
        has_tool_use = True
        nxt = msgs[i + 1]
        assert nxt["role"] == "user" and isinstance(nxt["content"], list), (
            f"tool_use at {i} is followed by {nxt!r}, not its tool_result")
        first = nxt["content"][:len(ids)]
        assert [b.get("type") for b in first] == ["tool_result"] * len(ids), nxt
        assert sorted(b["tool_use_id"] for b in first) == sorted(ids)
    if has_tool_use:
        assert body.get("tools"), "a history with tool_use needs tools declared"


def check_openai(body):
    msgs = body["messages"]
    i = 0
    while i < len(msgs):
        m = msgs[i]
        if m["role"] == "assistant":
            assert str(m.get("content") or "").strip() or m.get("tool_calls"), \
                f"empty assistant turn at {i}"
            ids = [c["id"] for c in m.get("tool_calls") or []]
            for c in m.get("tool_calls") or []:
                json.loads(c["function"]["arguments"])       # must parse
            answers = msgs[i + 1:i + 1 + len(ids)]
            assert [a["role"] for a in answers] == ["tool"] * len(ids), (
                f"tool_calls at {i} not immediately answered: {answers!r}")
            assert sorted(a["tool_call_id"] for a in answers) == sorted(ids)
            i += 1 + len(ids)
            continue
        i += 1


def check_gemini(body):
    contents = body["contents"]
    assert contents[0]["role"] == "user"
    assert body.get("system_instruction"), "Gemini request without the system prompt"
    for i, c in enumerate(contents):
        for part in c["parts"]:
            if set(part) <= {"text", "thoughtSignature"}:
                assert str(part.get("text") or "").strip(), f"empty text part at {i}"
        calls = [p["functionCall"]["name"] for p in c["parts"] if "functionCall" in p]
        if c["role"] == "model" and calls:
            nxt = contents[i + 1]
            names = [p["functionResponse"]["name"] for p in nxt["parts"]
                     if "functionResponse" in p]
            assert nxt["role"] == "user" and names == calls, (calls, nxt)


# ── the local side (no tools really run) ────────────────────────────────────
_SCHEMAS = [
    {"name": "file_write", "description": "write", "parameters_schema": {
        "type": "object", "properties": {"path": {"type": "string"}}}},
    {"name": "file_list", "description": "list", "parameters_schema": {
        "type": "object", "properties": {"path": {"type": "string"}}}},
    {"name": "web_fetch", "description": "fetch", "parameters_schema": {
        "type": "object", "properties": {"url": {"type": "string"}}}},
]


@pytest.fixture
def local(monkeypatch):
    """Fixed schemas, a permissive safety verdict and a recording executor."""
    from app.agent import executor, safety

    ran: list[tuple[str, dict]] = []
    results: dict[str, ToolResult] = {}

    def run_tool(name, arguments, **_kw):
        ran.append((name, dict(arguments or {})))
        return results.get(name) or ToolResult(success=True, summary="ok", executed=True,
                                               verified=True)

    monkeypatch.setattr(loop, "_cached_schemas", lambda metrics=None: list(_SCHEMAS))
    monkeypatch.setattr(executor, "run_tool", run_tool)
    monkeypatch.setattr(safety, "evaluate", lambda *a, **k: {
        "allow": True, "requires_confirmation": False, "risk": "low", "summary": ""})
    return {"ran": ran, "results": results}


def _serve(monkeypatch, streams) -> _Server:
    server = _Server(streams)
    monkeypatch.setattr("app.providers.http_client_factory.make_httpx_client", server.client)
    return server


def _conv():
    return "conv-" + uuid.uuid4().hex[:10]


PROVIDERS = {
    "claude": (lambda: ClaudeAgentProvider("k", "claude-test"), claude_tools, claude_text,
               check_claude),
    "openai": (lambda: OpenAIAgentProvider("k", "gpt-test"), openai_tools, openai_text,
               check_openai),
    "gemini": (lambda: GeminiAgentProvider("k", "gemini-3.5-flash"), gemini_tools, gemini_text,
               check_gemini),
}


# 1 ── a nudge never lands between a tool call and its result ─────────────────
@pytest.mark.parametrize("name", list(PROVIDERS))
def test_refusal_nudge_comes_after_every_tool_result(monkeypatch, local, name):
    make, tools, text, check = PROVIDERS[name]
    local["results"]["file_list"] = ToolResult(
        success=False, error_type="outside_workspace",
        error_message="這個資料夾不在你授權的範圍內。")
    server = _serve(monkeypatch, [
        tools([("c1", "file_list", {"path": "C:/x"}), ("c2", "web_fetch", {"url": "https://a.tw"})]),
        text("那個資料夾不在授權範圍內。"),
    ])
    env = loop.run_tool_loop(make(), "看一下那個資料夾", conversation_id=_conv())
    assert len(server.bodies) == 2
    for body in server.bodies:
        check(body)
    assert env["friendly_message"]


# 2 ── every call gets a result: strategy switch + restricted turn ────────────
@pytest.mark.parametrize("name", list(PROVIDERS))
def test_a_strategy_switch_still_answers_the_calls_after_it(monkeypatch, local, name):
    make, tools, text, check = PROVIDERS[name]
    monkeypatch.setattr(loop.strategy_controller, "decide_next", lambda **k: {
        "stop": False, "strategy": "web_read", "reason": "repeat", "message": "換方法"})
    pair = [("a1", "file_list", {"path": "D:/same"}), ("a2", "web_fetch", {"url": "https://b.tw"})]
    server = _serve(monkeypatch, [tools(pair), tools(pair), tools(pair), text("換個來源查到了。")])
    loop.run_tool_loop(make(), "整理資料", conversation_id=_conv())
    assert len(server.bodies) == 4
    for body in server.bodies:
        check(body)
    # web_fetch after the switch in round 3 was not run, but it was answered
    assert [n for n, _ in local["ran"]].count("web_fetch") == 2


@pytest.mark.parametrize("name", list(PROVIDERS))
def test_restricted_turn_runs_the_allowed_call_and_refuses_the_other(monkeypatch, local, name):
    make, tools, text, check = PROVIDERS[name]
    server = _serve(monkeypatch, [
        tools([("r1", "web_fetch", {"url": "https://c.tw"}), ("r2", "file_write", {"path": "x"})]),
        text("我讀了那一頁，重點如下。"),
    ])
    env = loop.run_tool_loop(
        make(), "分析這個網頁", conversation_id=_conv(),
        task_profile={"tool_access_policy": {"mode": "read_only", "allowed_tools": ["web_fetch"]}})
    assert [n for n, _ in local["ran"]] == ["web_fetch"]        # the allowed call ran
    for body in server.bodies:
        check(body)
    assert any(s["tool"] == "file_write" and s["error_type"] == "tool_not_available_this_turn"
               for s in env["steps"])


def test_answer_every_call_orders_results_and_names_the_skip():
    from app.agent.providers.base import ToolCall

    got = []

    class P:
        def append_tool_results(self, messages, outcomes):
            got.extend(outcomes)

    calls = [ToolCall("a", {}, "1"), ToolCall("b", {}, "2"), ToolCall("c", {}, "3")]
    ran = ToolResult(success=True, executed=True)
    loop._answer_every_call(P(), [], calls, {1: loop._outcome(ran, calls[1])}, "停下來了")
    assert [o["call_id"] for o in got] == ["1", "2", "3"]
    assert [o["name"] for o in got] == ["a", "b", "c"]
    assert "停下來了" in got[0]["content"] and got[1]["success"] is True


# 4 ── a failed or cut-off stream is not a finished answer ────────────────────
def test_claude_error_event_mid_stream_is_classified(monkeypatch):
    events = [{"type": "message_start", "message": {"usage": {}}},
              {"type": "content_block_start", "index": 0, "content_block": {"type": "text"}},
              {"type": "content_block_delta", "index": 0,
               "delta": {"type": "text_delta", "text": "答案是"}},
              {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}]
    _serve(monkeypatch, [_sse(events)])
    p = ClaudeAgentProvider("k", "m")
    with pytest.raises(base.ProviderStreamError) as err:
        p.generate(p.build_initial_messages("s", "hi"), [])
    assert err.value.kind == "overloaded"


def test_openai_and_gemini_error_chunks_are_classified(monkeypatch):
    _serve(monkeypatch, [_sse([{"choices": [{"delta": {"content": "一半"}}]},
                               {"error": {"code": 429, "message": "Rate limit reached"}}])])
    p = OpenAIAgentProvider("k", "m")
    with pytest.raises(base.ProviderStreamError) as err:
        p.generate(p.build_initial_messages("s", "hi"), [])
    assert err.value.kind == "rate_limited" and err.value.code == 429

    _serve(monkeypatch, [_sse([{"candidates": [{"content": {"parts": [{"text": "一半"}]}}]},
                               {"error": {"code": 503, "status": "UNAVAILABLE",
                                          "message": "The model is overloaded."}}])])
    g = GeminiAgentProvider("k", "gemini-3.5-flash")
    with pytest.raises(base.ProviderStreamError) as err:
        g.generate(g.build_initial_messages("s", "hi"), [])
    assert err.value.kind == "overloaded"


@pytest.mark.parametrize("name", list(PROVIDERS))
def test_a_stream_without_its_stop_signal_is_incomplete(monkeypatch, local, name):
    make, _tools, text, _check = PROVIDERS[name]
    stop = {"claude": None, "openai": None, "gemini": None}[name]
    lines = (claude_text("今天的重點是", stop=stop) if name == "claude"
             else text("今天的重點是", stop))
    _serve(monkeypatch, [lines])
    env = loop.run_tool_loop(make(), "講個重點", conversation_id=_conv())
    assert env["status"] != loop.progress.DONE
    assert "截斷" in env["friendly_message"]


# 5 + 12 ── wrap-ups work, send no wasted request, and declare the tools ───────
def test_step_limit_wrapup_is_the_models_own_words(monkeypatch, local):
    server = _serve(monkeypatch, [
        claude_tools([("s1", "file_list", {"path": "E:/a"})]),
        claude_text("我列出了資料夾，但還沒整理完，下一步是分類。"),
    ])
    env = loop.run_tool_loop(ClaudeAgentProvider("k", "m"), "整理資料夾",
                             conversation_id=_conv(), max_steps=1)
    assert env["friendly_message"] == "我列出了資料夾，但還沒整理完，下一步是分類。"
    assert len(server.bodies) == 2
    wrapup = server.bodies[1]
    check_claude(wrapup)
    assert wrapup.get("tool_choice") == {"type": "none"}


def test_partial_wrapup_declares_tools_but_forbids_calls(monkeypatch):
    server = _serve(monkeypatch, [claude_text("先給你目前查到的部分。")])
    p = ClaudeAgentProvider("k", "m")
    messages = p.build_initial_messages("s", "查行情")
    messages.append({"role": "assistant", "content": [
        {"type": "tool_use", "id": "t1", "name": "web_fetch", "input": {"url": "https://d.tw"}}]})
    messages.append({"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "{}", "is_error": False}]})
    text = loop._partial_wrapup(p, messages, [{"executed": True, "verified": True}],
                                None, None, None, schemas=_SCHEMAS)
    assert text == "先給你目前查到的部分。"
    check_claude(server.bodies[0])
    assert server.bodies[0]["tool_choice"] == {"type": "none"}


def test_the_cancel_event_does_not_outlive_its_request():
    class P(base.BaseAgentProvider):
        name = "fake"

        def generate(self, messages, tools, on_delta=None, on_activity=None):
            return base.ProviderResponse(text="ok", stop_reason="end_turn")

    p = P()
    loop._generate_with_heartbeat(p, [], [], loop.progress_bus.NULL_EMITTER)
    assert not p.request_cancelled()


# 16 ── an abandoned request sees its own cancellation ────────────────────────
def test_an_abandoned_call_sees_its_own_cancellation():
    seen = {}
    release = threading.Event()

    class P(base.BaseAgentProvider):
        name = "fake"
        calls = 0

        def generate(self, messages, tools, on_delta=None, on_activity=None):
            P.calls += 1
            if P.calls == 1:            # the slow one: stalls, then is abandoned
                release.wait(2)
                seen["first_cancelled"] = self.request_cancelled()
                return base.ProviderResponse(text="late")
            time.sleep(0.3)             # the next call is running meanwhile
            release.set()
            time.sleep(0.2)
            seen["second_cancelled"] = self.request_cancelled()
            return base.ProviderResponse(text="ok", stop_reason="end_turn")

    p = P()
    with pytest.raises(TimeoutError):
        loop._generate_with_heartbeat(p, [], [], loop.progress_bus.NULL_EMITTER, timeout_s=0.2)
    assert loop._generate_with_heartbeat(p, [], [], loop.progress_bus.NULL_EMITTER).text == "ok"
    assert seen == {"first_cancelled": True, "second_cancelled": False}


def test_an_abandoned_gemini_stream_does_not_overwrite_shared_state(monkeypatch):
    event = threading.Event()

    def lines():
        yield from _sse([{"candidates": [{"content": {"parts": [
            {"functionCall": {"name": "file_list", "args": {}}}]}}]}])
        event.set()                     # the turn gives up on this request here
        yield from _sse([{"candidates": [{"content": {"parts": []}, "finishReason": "STOP"}]}])

    _serve(monkeypatch, [lines])
    g = GeminiAgentProvider("k", "gemini-3.5-flash")
    g._call_names = {"call_0_web_fetch": "web_fetch"}
    base.bind_request(cancel_event=event)
    try:
        with pytest.raises(TimeoutError):
            g.generate(g.build_initial_messages("s", "hi"), [])
    finally:
        base.clear_request()
    assert g._call_names == {"call_0_web_fetch": "web_fetch"}


# 6 ── a confirmation resume keeps the system prompt and the real names ───────
@pytest.mark.parametrize("name", ["claude", "gemini"])
def test_resume_after_confirmation_keeps_system_prompt(monkeypatch, local, name):
    from app.agent import confirmation, safety

    make, tools, text, check = PROVIDERS[name]
    monkeypatch.setattr(safety, "evaluate", lambda *a, **k: {
        "allow": True, "requires_confirmation": True, "risk": "medium", "summary": "寫入檔案"})
    server = _serve(monkeypatch, [tools([("w1", "file_write", {"path": "D:/memo.txt"})]),
                                  text("寫好了。")])
    conv = _conv()
    env = loop.run_tool_loop(make(), "幫我寫 memo", conversation_id=conv)
    assert env["status"] == loop.progress.WAITING_CONFIRMATION
    first_system = (server.bodies[0].get("system") if name == "claude"
                    else server.bodies[0]["system_instruction"]["parts"][0]["text"])
    assert "小言" in first_system or "你的名字" in first_system

    pending = confirmation.by_conversation(conv)
    rebuilt = make()                                   # what router._rebuild_provider returns
    loop.resume_with_confirmation(pending, rebuilt, approved=True)
    resumed = server.bodies[1]
    check(resumed)
    if name == "claude":
        assert resumed["system"] == first_system
    else:
        assert resumed["system_instruction"]["parts"][0]["text"] == first_system
        response = [p for c in resumed["contents"] for p in c["parts"] if "functionResponse" in p]
        assert response[0]["functionResponse"]["name"] == "file_write"


# 7 ── a tool call cut off by the output limit never runs ─────────────────────
def test_truncated_claude_tool_call_is_not_run(monkeypatch, local):
    server = _serve(monkeypatch, [
        claude_tools([("t1", "file_write", {})], stop="max_tokens",
                     raw_json='{"path": "D:/report.txt", "content": "第一段'),
        claude_text("內容太長，我分段寫好了。"),
    ])
    loop.run_tool_loop(ClaudeAgentProvider("k", "m"), "寫一份長報告", conversation_id=_conv())
    assert local["ran"] == []
    for body in server.bodies:
        check_claude(body)


def test_truncated_openai_arguments_are_not_run_and_not_sent_back_invalid(monkeypatch, local):
    chunk = {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "o1", "function": {
        "name": "file_write", "arguments": '{"path": "D:/a.txt", "content": "半'}}]},
        "finish_reason": "length"}]}
    server = _serve(monkeypatch, [_sse([chunk]), openai_text("好，我縮短再寫。")])
    loop.run_tool_loop(OpenAIAgentProvider("k", "m"), "寫長文", conversation_id=_conv())
    assert local["ran"] == []
    for body in server.bodies:
        check_openai(body)


def test_a_call_cut_off_twice_is_reported_not_run(monkeypatch, local):
    cut = claude_tools([("t1", "file_write", {})], stop="max_tokens", raw_json='{"path": "D:/r')
    _serve(monkeypatch, [cut, cut])
    env = loop.run_tool_loop(ClaudeAgentProvider("k", "m"), "寫長文", conversation_id=_conv())
    assert local["ran"] == []
    assert env["status"] == loop.progress.PARTIAL and "沒有執行" in env["friendly_message"]


# 9 ── a Gemini rate limit is reported as one, inside the turn ───────────────
def _rate_limited(seconds):
    body = json.dumps({"error": {"code": 429, "message": f"Please retry in {seconds}s"}})

    class _R:
        status_code = 429

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return body.encode()

    return _R()


def test_gemini_does_not_sleep_past_what_the_turn_allows(monkeypatch):
    import urllib.error
    # The wait when no other free model is left to walk to.
    monkeypatch.setattr("app.agent.providers.gemini._next_free_model", lambda *a, **k: "")

    sent = {"n": 0}
    slept = []

    class _C:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, *a, **k):
            sent["n"] += 1
            return _rate_limited(30)

    monkeypatch.setattr("app.providers.http_client_factory.make_httpx_client", lambda **k: _C())
    monkeypatch.setattr(time, "sleep", lambda s: slept.append(s))
    g = GeminiAgentProvider("k", "gemini-3.5-flash")
    base.bind_request(timeout_s=10.0, deadline_at=time.monotonic() + 60)
    try:
        with pytest.raises(urllib.error.HTTPError) as err:
            g.generate(g.build_initial_messages("s", "hi"), [])
    finally:
        base.clear_request()
    assert err.value.code == 429 and sent["n"] == 1 and sum(slept) == 0


def test_gemini_rate_limit_wait_stops_when_the_turn_does(monkeypatch):
    # The wait when no other free model is left to walk to.
    monkeypatch.setattr("app.agent.providers.gemini._next_free_model", lambda *a, **k: "")
    sent = {"n": 0}
    event = threading.Event()

    class _C:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, *a, **k):
            sent["n"] += 1
            return _rate_limited(3)

    monkeypatch.setattr("app.providers.http_client_factory.make_httpx_client", lambda **k: _C())
    monkeypatch.setattr(time, "sleep", lambda s: event.set())   # the turn ends mid-wait
    g = GeminiAgentProvider("k", "gemini-3.5-flash")
    base.bind_request(cancel_event=event, timeout_s=30.0)
    try:
        with pytest.raises(TimeoutError):
            g.generate(g.build_initial_messages("s", "hi"), [])
    finally:
        base.clear_request()
    assert sent["n"] == 1                               # no request after the turn ended


# 10 ── an empty model turn is never echoed back ──────────────────────────────
@pytest.mark.parametrize("name", list(PROVIDERS))
def test_an_empty_model_turn_is_not_sent_back(monkeypatch, local, name):
    make, _tools, text, check = PROVIDERS[name]
    empty = claude_text("") if name == "claude" else text("")
    server = _serve(monkeypatch, [empty, text("查到了：今天晴。"), text("今天晴。"), text("晴。")])
    loop.run_tool_loop(make(), "今天天氣", conversation_id=_conv(),
                       task_profile={"freshness": {"tier": "A", "kind": "weather"}})
    assert len(server.bodies) >= 2
    for body in server.bodies:
        check(body)


# 14 ── a history window never opens on an assistant turn ─────────────────────
@pytest.mark.parametrize("name", list(PROVIDERS))
def test_history_never_starts_with_an_assistant_turn(name):
    provider = PROVIDERS[name][0]()
    history = [{"role": "assistant", "content": "上一輪的回答"},
               {"role": "user", "content": "那第二個呢"},
               {"role": "assistant", "content": "第二個是…"}]
    msgs = provider.build_initial_messages("s", "好", history)
    roles = [m["role"] for m in msgs if m["role"] != "system"]
    assert roles[0] == "user" and roles[-1] == "user"
    assert len(roles) == 3


# 15 ── parallel OpenAI calls without `index` stay separate ───────────────────
def test_openai_parallel_calls_without_index_are_not_merged(monkeypatch):
    chunks = [
        {"choices": [{"delta": {"tool_calls": [{"id": "x1", "function": {
            "name": "file_list", "arguments": '{"path":'}}]}}]},
        {"choices": [{"delta": {"tool_calls": [{"function": {"arguments": '"D:/a"}'}}]}}]},
        {"choices": [{"delta": {"tool_calls": [{"id": "x2", "function": {
            "name": "web_fetch", "arguments": '{"url": "https://e.tw"}'}}]}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    ]
    _serve(monkeypatch, [_sse(chunks)])
    p = OpenAIAgentProvider("k", "m")
    resp = p.generate(p.build_initial_messages("s", "hi"), [])
    assert [(c.id, c.name, c.arguments) for c in resp.tool_calls] == [
        ("x1", "file_list", {"path": "D:/a"}), ("x2", "web_fetch", {"url": "https://e.tw"})]
