import json

from app.agent import direct_local_tasks, router


def _final(frames):
    events = [json.loads(frame[6:].strip()) for frame in frames if frame.startswith("data: ")]
    return next(event["result"] for event in events if event.get("event") == "result")


def test_stream_clean_chinese_date_uses_direct_local_before_brain(monkeypatch):
    monkeypatch.setattr(
        router,
        "_apply_brain",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("brain must not run")),
    )

    result = _final(list(router.handle_chat_stream("今天是幾月幾號？", "stream-clean-date")))

    assert result["meta"]["reason"] == "direct_date"
    assert result["meta"]["tool_loop"] is False


def test_stream_clean_chinese_status_uses_direct_local_before_brain(monkeypatch):
    monkeypatch.setattr(direct_local_tasks, "_xiaoyan_status", lambda: {
        "status": "done",
        "friendly_message": "小言目前正常。",
        "steps": [],
        "confirmation": None,
        "context_update": {},
        "meta": {"reason": "direct_xiaoyan_status", "tool_loop": False},
    })
    monkeypatch.setattr(
        router,
        "_apply_brain",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("brain must not run")),
    )

    result = _final(list(router.handle_chat_stream("幫我檢查小言目前狀態", "stream-clean-status")))

    assert result["meta"]["reason"] == "direct_xiaoyan_status"
    assert result["meta"]["tool_loop"] is False

