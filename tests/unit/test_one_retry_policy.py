"""One retry policy for every provider, and what a model shows about itself is kept.

Before 2026-11-10: Gemini's request loop had its own waits; Claude and OpenAI /
OpenRouter did not retry at all (one 429, one 「overloaded」 or one dropped connection
before a word had streamed failed the round); nobody read Retry-After; an error inside
a 200 stream was sorted by the words of its message; and which thinking setting a model
takes was decided by 「"flash" in its name」 and learned again by every process.
"""

from __future__ import annotations

import json
import time

import httpx
import pytest

from app.agent import model_facts, model_router
from app.agent.providers import base, gemini, retry
from app.agent.providers.claude import ClaudeAgentProvider
from app.agent.providers.openai_compat import OpenAIAgentProvider


# ── a scripted server ───────────────────────────────────────────────────────
class _Resp:
    def __init__(self, lines=(), status=200, headers=None, body=b""):
        self.lines, self.status_code, self.headers, self.body = list(lines), status, headers or {}, body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        if self.status_code != 200:
            request = httpx.Request("POST", "https://example.invalid")
            raise httpx.HTTPStatusError(
                "err", request=request,
                response=httpx.Response(self.status_code, request=request, headers=self.headers))

    def read(self):
        return self.body

    def iter_lines(self):
        yield from self.lines


class _Server:
    def __init__(self, items):
        self.items, self.bodies = list(items), []

    def client(self, **_kw):
        server = self

        class _Client:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def stream(self, method, url, json=None, headers=None, **_k):
                server.bodies.append(dict(json or {}))
                if not server.items:
                    raise AssertionError("an unexpected extra request was sent")
                item = server.items.pop(0)
                if isinstance(item, BaseException):
                    raise item
                return item

        return _Client()


def _serve(monkeypatch, items) -> _Server:
    server = _Server(items)
    monkeypatch.setattr("app.providers.http_client_factory.make_httpx_client", server.client)
    return server


def _sse(events):
    return ["data: " + json.dumps(e, ensure_ascii=False) for e in events]


def _claude_says(text):
    return _Resp(_sse([
        {"type": "message_start", "message": {"usage": {}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}}]))


def _openai_says(text):
    return _Resp(_sse([{"choices": [{"delta": {"content": text}, "finish_reason": "stop"}]}]))


@pytest.fixture
def slept(monkeypatch):
    """Waits are recorded, not waited; the jitter is taken out so they can be compared."""
    waits: list[float] = []
    monkeypatch.setattr(time, "sleep", lambda s: waits.append(s))
    monkeypatch.setattr(retry, "_jitter", lambda: 1.0)
    return waits


class _Status(Exception):
    def __init__(self, status, headers=None, retry_after_s=None):
        super().__init__(f"status {status}")
        self.status_code = status
        if headers is not None:
            self.headers = headers
        if retry_after_s is not None:
            self.retry_after_s = retry_after_s


# ── what a failure is, from its fields ──────────────────────────────────────
def test_a_failure_is_named_by_its_status_not_its_words():
    assert retry.classify(_Status(429)).kind == retry.RATE_LIMITED
    assert retry.classify(_Status(503)).kind == retry.OVERLOADED
    assert retry.classify(_Status(529)).kind == retry.OVERLOADED
    assert retry.classify(_Status(500)).kind == retry.SERVER
    for refused in (400, 401, 403, 404):
        failure = retry.classify(_Status(refused))
        assert failure.kind == retry.REFUSED and not failure.retryable
    assert retry.classify(TimeoutError("slow")).kind == retry.TIMEOUT


def test_a_connection_that_never_opened_is_a_network_failure_whatever_its_name():
    # httpx's ConnectError and ReadError carry no status and no 「connection」 in the name:
    # they were 「other」 and never retried.
    assert retry.classify(httpx.ConnectError("no route")).kind == retry.NETWORK
    assert retry.classify(httpx.ReadError("reset")).kind == retry.NETWORK
    assert retry.classify(ConnectionResetError("reset")).kind == retry.NETWORK
    # A timeout is still a timeout, though httpx files it under transport errors.
    assert retry.classify(httpx.ReadTimeout("slow")).kind == retry.TIMEOUT
    assert retry.classify(httpx.ConnectTimeout("slow")).kind == retry.TIMEOUT
    assert retry.classify(ValueError("a bug")).kind == retry.OTHER


def test_the_providers_own_wait_is_read_from_the_header():
    assert retry.classify(_Status(429, headers={"retry-after": "7"})).retry_after_s == 7.0
    assert retry.classify(_Status(429, headers={"retry-after-ms": "1500"})).retry_after_s == 1.5
    request = httpx.Request("POST", "https://example.invalid")
    http = httpx.HTTPStatusError("err", request=request, response=httpx.Response(
        429, request=request, headers={"Retry-After": "12"}))
    assert retry.classify(http).retry_after_s == 12.0
    # A wait the caller already read from the error body wins over the header.
    assert retry.classify(_Status(429, headers={"retry-after": "7"}), retry_after_s=3).retry_after_s == 3
    assert retry.classify(_Status(429)).retry_after_s is None
    assert retry.classify(_Status(429, headers={"retry-after": "soon"})).retry_after_s is None


def test_an_http_date_in_retry_after_is_read_as_seconds_from_now():
    import email.utils

    when = email.utils.formatdate(time.time() + 20, usegmt=True)
    told = retry.classify(_Status(429, headers={"retry-after": when})).retry_after_s
    assert told is not None and 17 <= told <= 21


# ── the decision ────────────────────────────────────────────────────────────
def test_a_rate_limit_waits_as_long_as_it_was_told(slept):
    failure = retry.Failure(retry.RATE_LIMITED, 429, 3.0)
    assert retry.decide(failure, attempt=0, started=False, budget_s=30) == 3.5
    assert retry.decide(failure, attempt=1, started=False, budget_s=30) == 3.5
    assert retry.decide(failure, attempt=2, started=False, budget_s=30) is None       # twice at most
    assert retry.decide(failure, attempt=0, started=False, budget_s=2) is None        # the turn cannot afford it
    day = retry.Failure(retry.RATE_LIMITED, 429, 71_580.0)                            # 「retry in 19h53m」
    assert retry.decide(day, attempt=0, started=False, budget_s=100_000) is None


def test_a_busy_server_is_backed_off_three_times(slept):
    busy = retry.Failure(retry.OVERLOADED, 529)
    assert [retry.decide(busy, attempt=n, started=False, budget_s=30) for n in range(4)] == [0.4, 0.8, 1.6, None]
    # A server that names its own wait gets at least that.
    told = retry.Failure(retry.OVERLOADED, 503, 5.0)
    assert retry.decide(told, attempt=0, started=False, budget_s=30) == 5.5


def test_nothing_is_sent_again_once_something_streamed_or_when_asking_again_cannot_help(slept):
    assert retry.decide(retry.Failure(retry.OVERLOADED, 529), attempt=0, started=True, budget_s=30) is None
    assert retry.decide(retry.Failure(retry.REFUSED, 400), attempt=0, started=False, budget_s=30) is None
    assert retry.decide(retry.Failure(retry.TIMEOUT), attempt=0, started=False, budget_s=30) is None
    assert retry.decide(retry.Failure(retry.OTHER), attempt=0, started=False, budget_s=30) is None


def test_the_backoff_is_spread_a_little(monkeypatch):
    monkeypatch.setattr(retry.random, "uniform", lambda a, b: b)
    assert retry.decide(retry.Failure(retry.SERVER, 500), attempt=0, started=False, budget_s=30) == pytest.approx(0.46)


# ── Claude and OpenAI are retried before anything has streamed ──────────────
def test_claude_overloaded_before_a_word_is_asked_again(monkeypatch, slept):
    server = _serve(monkeypatch, [_Resp(status=529), _claude_says("好了")])
    p = ClaudeAgentProvider("k", "m")
    resp = p.generate(p.build_initial_messages("s", "hi"), [])
    assert resp.text == "好了" and len(server.bodies) == 2
    assert sum(slept) == pytest.approx(0.4)


def test_claude_waits_what_retry_after_says(monkeypatch, slept):
    server = _serve(monkeypatch, [_Resp(status=429, headers={"retry-after": "2"}), _claude_says("好了")])
    p = ClaudeAgentProvider("k", "m")
    assert p.generate(p.build_initial_messages("s", "hi"), []).text == "好了"
    assert len(server.bodies) == 2 and sum(slept) == pytest.approx(2.5)


def test_claude_is_told_to_wait_longer_than_the_turn_has(monkeypatch, slept):
    server = _serve(monkeypatch, [_Resp(status=429, headers={"retry-after": "40"})])
    p = ClaudeAgentProvider("k", "m")
    base.bind_request(timeout_s=10.0, deadline_at=time.monotonic() + 60)
    try:
        with pytest.raises(httpx.HTTPStatusError):
            p.generate(p.build_initial_messages("s", "hi"), [])
    finally:
        base.clear_request()
    assert len(server.bodies) == 1 and sum(slept) == 0      # raised as the rate limit it is


def test_claude_refusal_is_not_asked_again(monkeypatch, slept):
    server = _serve(monkeypatch, [_Resp(status=400)])
    p = ClaudeAgentProvider("k", "m")
    with pytest.raises(httpx.HTTPStatusError):
        p.generate(p.build_initial_messages("s", "hi"), [])
    assert len(server.bodies) == 1 and slept == []


def test_claude_overloaded_event_in_the_stream_before_any_text_is_asked_again(monkeypatch, slept):
    busy = _Resp(_sse([{"type": "message_start", "message": {"usage": {}}},
                       {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}]))
    server = _serve(monkeypatch, [busy, _claude_says("好了")])
    p = ClaudeAgentProvider("k", "m")
    assert p.generate(p.build_initial_messages("s", "hi"), []).text == "好了"
    assert len(server.bodies) == 2


def test_claude_error_after_text_is_never_sent_again(monkeypatch, slept):
    half = _Resp(_sse([
        {"type": "message_start", "message": {"usage": {}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "答案是"}},
        {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}]))
    server = _serve(monkeypatch, [half, _claude_says("不該送出")])
    p = ClaudeAgentProvider("k", "m")
    with pytest.raises(base.ProviderStreamError):
        p.generate(p.build_initial_messages("s", "hi"), [])
    assert len(server.bodies) == 1


def test_openai_dropped_connection_and_busy_server_are_asked_again(monkeypatch, slept):
    server = _serve(monkeypatch, [httpx.ConnectError("reset"), _Resp(status=503), _openai_says("好了")])
    p = OpenAIAgentProvider("k", "m")
    assert p.generate(p.build_initial_messages("s", "hi"), []).text == "好了"
    assert len(server.bodies) == 3 and sum(slept) == pytest.approx(0.4 + 0.8)


def test_openai_account_without_credit_is_said_once_not_asked_three_times(monkeypatch, slept):
    # A 429 by status, but its own code says no wait will bring it back.
    broke = json.dumps({"error": {"message": "You exceeded your current quota", "type": "insufficient_quota",
                                  "code": "insufficient_quota"}}).encode()
    server = _serve(monkeypatch, [_Resp(status=429, body=broke)])
    p = OpenAIAgentProvider("k", "m")
    with pytest.raises(httpx.HTTPStatusError):
        p.generate(p.build_initial_messages("s", "hi"), [])
    assert len(server.bodies) == 1 and slept == []
    # A plain rate limit (no such code) is asked again.
    server = _serve(monkeypatch, [_Resp(status=429, body=b'{"error": {"code": "rate_limit_exceeded"}}'),
                                  _openai_says("好了")])
    assert p.generate(p.build_initial_messages("s", "hi"), []).text == "好了" and len(server.bodies) == 2


def test_a_read_timeout_is_not_waited_for_twice(monkeypatch, slept):
    server = _serve(monkeypatch, [httpx.ReadTimeout("slow")])
    p = OpenAIAgentProvider("k", "m")
    with pytest.raises(httpx.ReadTimeout):
        p.generate(p.build_initial_messages("s", "hi"), [])
    assert len(server.bodies) == 1


def test_a_stopped_turn_ends_the_wait(monkeypatch):
    import threading

    event = threading.Event()
    monkeypatch.setattr(time, "sleep", lambda s: event.set())        # the turn ends mid-wait
    server = _serve(monkeypatch, [_Resp(status=429, headers={"retry-after": "3"}), _claude_says("不該送出")])
    p = ClaudeAgentProvider("k", "m")
    base.bind_request(cancel_event=event, timeout_s=30.0)
    try:
        with pytest.raises(TimeoutError):
            p.generate(p.build_initial_messages("s", "hi"), [])
    finally:
        base.clear_request()
    assert len(server.bodies) == 1


# ── an error inside a 200 stream is read by the name the provider gives it ──
def test_a_stream_error_is_sorted_by_its_named_type():
    wrapped = {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}
    assert base.stream_error("claude", wrapped).kind == "overloaded"
    assert base.stream_error("claude", {"type": "rate_limit_error", "message": "slow down"}).kind == "rate_limited"
    busy = base.stream_error("gemini", {"code": 503, "status": "UNAVAILABLE", "message": "high demand"})
    assert busy.kind == "overloaded" and busy.status_code == 503
    assert base.stream_error("openai", {"code": "rate_limit_exceeded", "message": "x"}).status_code == 429


def test_a_named_refusal_is_not_called_busy_because_of_a_word_in_its_message():
    # 「unavailable」 / 「capacity」 / 「quota」 in the message of a request the provider REFUSED.
    err = base.stream_error("claude", {"type": "invalid_request_error",
                                       "message": "tool unavailable: over capacity of the quota"})
    assert err.kind == "provider_error" and err.status_code == 400
    assert retry.classify(err).kind == retry.REFUSED
    gone = base.stream_error("gemini", {"code": 404, "status": "NOT_FOUND", "message": "model unavailable"})
    assert retry.classify(gone).kind == retry.REFUSED


# ── what a model showed about itself is kept ────────────────────────────────
def test_a_learned_fact_outlives_the_process_that_learned_it():
    assert model_facts.known("gemini", "m-lite", model_facts.NO_THINKING_BUDGET) is None
    model_facts.learn("gemini", "m-lite", model_facts.NO_THINKING_BUDGET)
    model_facts._CACHE.update(data={}, at=0.0)             # another process: nothing in memory
    assert model_facts.known("gemini", "m-lite", model_facts.NO_THINKING_BUDGET) is True
    assert model_facts.known("gemini", "another", model_facts.NO_THINKING_BUDGET) is None
    assert model_facts.known("openai", "m-lite", model_facts.NO_THINKING_BUDGET) is None
    model_facts.forget("gemini", "m-lite", model_facts.NO_THINKING_BUDGET)
    model_facts._CACHE.update(data={}, at=0.0)
    assert model_facts.known("gemini", "m-lite", model_facts.NO_THINKING_BUDGET) is None


def test_a_fact_is_asked_again_after_a_month(monkeypatch):
    model_facts.learn("gemini", "m-lite", model_facts.NO_THINKING_BUDGET)
    real = time.time
    monkeypatch.setattr(model_facts.time, "time", lambda: real() + model_facts.KEEP_SECONDS + 60)
    assert model_facts.known("gemini", "m-lite", model_facts.NO_THINKING_BUDGET) is None


def test_the_learned_models_read_like_a_set():
    learned = model_facts.Learned("gemini", model_facts.NO_THINKING_BUDGET)
    assert "m-lite" not in learned
    learned.add("m-lite")
    assert "m-lite" in learned and "m" not in learned and None not in learned
    learned.discard("m-lite")
    assert "m-lite" not in learned


# ── how a model is asked to think ───────────────────────────────────────────
def test_the_thinking_setting_is_model_routers_choice():
    flash = model_router.select_model("gemini", model_router.FAST)
    assert model_router.thinking_mode("gemini", flash) == model_router.THINK_OFF
    assert gemini.thinking_config(flash) == {"thinkingBudget": 0}
    for model in model_router.free_tier_chain("gemini"):
        expected = (model_router.THINK_MINIMAL if model_router.brain_only(model) else model_router.THINK_OFF)
        assert model_router.thinking_mode("gemini", model) == expected, model
    gemma = next(m for m in model_router.free_tier_chain("gemini") if model_router.brain_only(m))
    assert gemini.thinking_config(gemma) == {"thinkingLevel": "minimal"}
    assert model_router.thinking_mode("gemini", "gemini-9-pro") == model_router.THINK_BOUNDED
    assert gemini.thinking_config("gemini-9-pro", deep_budget=512) == {"thinkingBudget": 512}


def test_a_model_that_refused_its_budget_is_asked_without_one_by_everyone():
    light = model_router.light_model("gemini") or model_router.select_model("gemini", model_router.FAST)
    assert gemini.thinking_config(light) == {"thinkingBudget": 0}
    gemini._NO_THINKING_BUDGET.add(light)
    assert gemini.thinking_config(light) is None                       # helpers
    cfg = gemini.GeminiAgentProvider("k", light)._generation_config(with_thinking=True)
    assert "thinkingConfig" not in cfg                                 # the brain


def test_the_word_breaker_asks_its_model_the_way_the_provider_does(monkeypatch):
    from app.media import zh_words

    sent: list[dict] = []
    monkeypatch.setattr("app.security.keystore.get_api_key", lambda p: "k")

    def once(model, body, key, timeout=30):
        sent.append({"model": model, **json.loads(body.decode("utf-8"))})
        return {"candidates": [{"content": {"parts": [{"text": "今天 天氣 很好"}]}}]}

    monkeypatch.setattr(gemini, "generate_once", once)
    assert zh_words._ask_light("斷詞") == "今天 天氣 很好"
    assert sent[0]["generationConfig"]["thinkingConfig"] == gemini.thinking_config(sent[0]["model"])
    gemini._NO_THINKING_BUDGET.add(sent[0]["model"])
    zh_words._ask_light("斷詞")
    assert "thinkingConfig" not in sent[1]["generationConfig"]


# ── OpenAI: tools that need reasoning off are learned once, not every round ──
def _tool():
    return [{"name": "calculate", "description": "sum", "parameters": {"type": "object", "properties": {}}}]


def test_openai_reasoning_refusal_is_paid_once_per_model(monkeypatch, slept):
    refusal = json.dumps({"error": {"message": "Function tools with reasoning_effort are not supported",
                                    "type": "invalid_request_error", "param": "reasoning_effort"}}).encode()
    server = _serve(monkeypatch, [_Resp(status=400, body=refusal), _openai_says("好"), _openai_says("第二輪")])
    p = OpenAIAgentProvider("k", "gpt-test")
    messages = p.build_initial_messages("s", "hi")
    assert p.generate(messages, _tool()).text == "好"
    assert "reasoning_effort" not in server.bodies[0] and server.bodies[1]["reasoning_effort"] == "none"
    # The next round - and a provider built anew, as every turn builds one - sends it at once.
    again = OpenAIAgentProvider("k", "gpt-test")
    assert again.generate(messages, _tool()).text == "第二輪"
    assert len(server.bodies) == 3 and server.bodies[2]["reasoning_effort"] == "none"
    # Another model has shown nothing of the kind; a round without tools needs none.
    assert not model_facts.known("openai", "gpt-other", model_facts.TOOLS_NEED_REASONING_OFF)


def test_a_400_about_something_else_is_not_taken_for_the_reasoning_refusal(monkeypatch, slept):
    other = json.dumps({"error": {"message": "reasoning_effort is fine; your messages are too long",
                                  "type": "invalid_request_error", "param": "messages"}}).encode()
    server = _serve(monkeypatch, [_Resp(status=400, body=other)])
    p = OpenAIAgentProvider("k", "gpt-test")
    with pytest.raises(httpx.HTTPStatusError):
        p.generate(p.build_initial_messages("s", "hi"), _tool())
    assert len(server.bodies) == 1
    assert not model_facts.known("openai", "gpt-test", model_facts.TOOLS_NEED_REASONING_OFF)
