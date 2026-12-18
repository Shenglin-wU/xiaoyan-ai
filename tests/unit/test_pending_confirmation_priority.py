from __future__ import annotations

import json

from app.agent import confirmation, router


def _pending() -> confirmation.Pending:
    return confirmation.Pending(
        token_hash="pending-token",
        conversation_id="priority-test",
        provider_name="gemini",
        model="test-model",
        messages=[],
        pending_calls=[],
        summary="發布文章",
        risk="high",
    )


def _result() -> dict:
    return {
        "status": "等待確認",
        "friendly_message": "請先確認或取消。",
        "steps": [],
        "confirmation": {"pending": True},
        "context_update": {},
        "meta": {"reason": "pending_confirmation_test"},
    }


def _sse_payload(frame: str) -> dict:
    return json.loads(frame.split("data:", 1)[1].strip())


def test_explicit_confirmation_precedes_skill_and_window_mode(monkeypatch):
    pending = _pending()
    monkeypatch.setattr(router.confirmation, "by_conversation", lambda _cid: pending)
    monkeypatch.setattr(
        router,
        "_handle_pending_confirmation",
        lambda message, conversation_id, source, item: _result(),
    )
    monkeypatch.setattr(
        router, "_dispatch_skill",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("skill routing must not run before pending confirmation")
        ),
    )
    monkeypatch.setattr(
        router, "_resolve_window_mode_command",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("window mode must not run before pending confirmation")
        ),
    )

    result = router.handle_chat("確認", "priority-test")

    assert result["meta"]["reason"] == "pending_confirmation_test"


def test_substantive_new_task_cancels_pending_confirmation(monkeypatch):
    pending = _pending()
    cancelled = []
    monkeypatch.setattr(router.confirmation, "by_conversation", lambda _cid: pending)
    monkeypatch.setattr(router.confirmation, "cancel", lambda token: cancelled.append(token))
    monkeypatch.setattr(router.database, "get_task_state", lambda _cid: {})
    monkeypatch.setattr(router.database, "save_task_state", lambda *_args: None)
    monkeypatch.setattr(
        router, "_handle_pending_confirmation",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("replacement task must not remain behind old confirmation")
        ),
    )
    monkeypatch.setattr(router, "_dispatch_skill", lambda *_args, **_kwargs: {
        "status": "已完成", "friendly_message": "已開始新任務", "meta": {"reason": "new"}
    })
    monkeypatch.setattr(router.weather_direct, "maybe_handle", lambda *_args, **_kwargs: {
        "status": "已完成", "friendly_message": "桃園天氣", "steps": [],
        "confirmation": None, "context_update": {},
        "meta": {"reason": "weather_direct", "tool_loop": False},
    })

    result = router.handle_chat("幫我查桃園天氣", "priority-test")

    assert cancelled == ["pending-token"]
    assert result["meta"]["reason"] == "weather_direct"
    assert result["meta"]["tool_loop"] is False


def test_stream_pending_confirmation_uses_same_handler_before_skill(monkeypatch):
    pending = _pending()
    calls = []
    monkeypatch.setattr(router.confirmation, "by_conversation", lambda _cid: pending)

    def handle(message, conversation_id, source, item):
        calls.append((message, conversation_id, source, item))
        return _result()

    monkeypatch.setattr(router, "_handle_pending_confirmation", handle)
    monkeypatch.setattr(
        router, "_dispatch_skill",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("skill routing must not run before pending confirmation")
        ),
    )

    frames = list(router.handle_chat_stream("確認", "priority-test"))
    payloads = [_sse_payload(frame) for frame in frames]

    assert payloads[0]["event"] == "accepted"
    assert payloads[-1]["event"] == "result"
    assert payloads[-1]["result"]["meta"]["reason"] == "pending_confirmation_test"
    assert calls == [("確認", "priority-test", "local", pending)]
