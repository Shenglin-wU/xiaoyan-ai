from __future__ import annotations

import asyncio
import json
import uuid

from app.api import chat as chat_api
from app.api import chat_idempotency
from app.agent import progress
from app.orb import app as orb_app


class _FakeStream:
    def __init__(self, events):
        self._events = events

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def __iter__(self):
        for event in self._events:
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n".encode("utf-8")
            yield b"\n"


def setup_function():
    chat_idempotency.reset_for_tests()


def _result(text: str) -> dict:
    return {
        "status": "done",
        "friendly_message": text,
        "meta": {},
    }


def test_started_stream_never_resubmits_same_message(monkeypatch):
    events = [
        {"event": "accepted", "message": "收到"},
        {"event": "executing", "message": "處理中"},
    ]
    plain_calls = []
    monkeypatch.setattr(
        orb_app.urllib.request,
        "urlopen",
        lambda req, timeout=180: _FakeStream(events),
    )
    monkeypatch.setattr(
        orb_app,
        "_post_chat",
        lambda *args, **kwargs: plain_calls.append((args, kwargs)) or {
            "display": "must not run",
        },
    )

    reply = orb_app._post_chat_stream("幫我查天氣", "orb")

    assert plain_calls == []
    assert reply["status"] == "failed"
    assert "不會重複執行" in reply["display"]


def test_plain_chat_replays_same_request_without_second_router_run(monkeypatch):
    request_id = f"same-request-{uuid.uuid4().hex}"
    calls = []
    monkeypatch.setattr(
        chat_api.agent_router,
        "handle_chat",
        lambda *args, **kwargs: calls.append((args, kwargs)) or _result("完成"),
    )
    req = chat_api.ChatRequest(
        message="幫我查天氣",
        conversation_id=f"orb-{uuid.uuid4().hex}",
        request_id=request_id,
    )

    first = chat_api.chat(req)
    second = chat_api.chat(req)

    assert len(calls) == 1
    assert first["reply_id"] == request_id
    assert second["reply_id"] == request_id
    assert first["friendly_message"] == "完成"
    assert second["friendly_message"] == "完成"


def test_stream_result_is_replayed_by_plain_retry(monkeypatch):
    request_id = f"stream-request-{uuid.uuid4().hex}"
    stream_calls = []
    plain_calls = []

    def fake_stream(*args, **kwargs):
        stream_calls.append((args, kwargs))
        yield 'data: {"event": "accepted", "message": "收到"}\n\n'
        yield "data: " + json.dumps({
            "event": "result",
            "result": _result("串流完成"),
        }, ensure_ascii=False) + "\n\n"

    monkeypatch.setattr(chat_api.agent_router, "handle_chat_stream", fake_stream)
    monkeypatch.setattr(
        chat_api.agent_router,
        "handle_chat",
        lambda *args, **kwargs: plain_calls.append((args, kwargs)) or _result("重複"),
    )
    req = chat_api.ChatRequest(
        message="幫我查天氣",
        conversation_id=f"orb-{uuid.uuid4().hex}",
        request_id=request_id,
    )
    response = chat_api.chat_stream(req)

    async def consume():
        async for _chunk in response.body_iterator:
            pass

    asyncio.run(consume())
    replay = chat_api.chat(req)

    assert len(stream_calls) == 1
    assert replay["reply_id"] == request_id
    assert plain_calls == []
    assert replay["friendly_message"] == "串流完成"


def test_request_id_cannot_be_reused_for_different_text(monkeypatch):
    conversation_id = f"orb-{uuid.uuid4().hex}"
    request_id = f"collision-{uuid.uuid4().hex}"
    monkeypatch.setattr(
        chat_api.agent_router,
        "handle_chat",
        lambda *args, **kwargs: _result("完成"),
    )
    chat_api.chat(chat_api.ChatRequest(
        message="第一句", conversation_id=conversation_id, request_id=request_id,
    ))

    conflict = chat_api.chat(chat_api.ChatRequest(
        message="第二句", conversation_id=conversation_id, request_id=request_id,
    ))

    assert conflict["meta"]["reason"] == "request_id_conflict"


def test_stream_retry_after_process_cache_reset_uses_durable_result(monkeypatch):
    conversation_id = f"durable-stream-{uuid.uuid4().hex}"
    request_id = f"durable-request-{uuid.uuid4().hex}"
    router_calls = []
    monkeypatch.setattr(
        chat_api.agent_router,
        "handle_chat",
        lambda *args, **kwargs: router_calls.append("plain") or {
            "status": progress.DONE,
            "friendly_message": "LINE 已開啟。",
            "meta": {},
        },
    )
    req = chat_api.ChatRequest(
        message="open LINE",
        conversation_id=conversation_id,
        request_id=request_id,
    )
    chat_api.chat(req)
    chat_idempotency.reset_for_tests()

    monkeypatch.setattr(
        chat_api.agent_router,
        "handle_chat_stream",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("durable replay must not run the router again")
        ),
    )
    response = chat_api.chat_stream(req)
    chunks = []

    async def consume():
        async for chunk in response.body_iterator:
            chunks.append(chunk.decode() if isinstance(chunk, bytes) else chunk)

    asyncio.run(consume())
    payload = "".join(chunks)

    assert router_calls == ["plain"]
    assert "durable_request_replay" in payload
    assert "LINE 已開啟" in payload
