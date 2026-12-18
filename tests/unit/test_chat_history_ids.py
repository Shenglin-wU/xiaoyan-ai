from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from app.db import database
from app.db.models import Conversation, Message
from app.main import app


def _seed_history() -> None:
    database.init_db()
    with database.get_session() as s:
        if s.get(Conversation, "orb") is None:
            s.add(Conversation(id="orb", title=""))
        s.add(Message(conversation_id="orb", role="user", content="早安"))
        s.add(Message(conversation_id="orb", role="assistant", content="早安，有什麼要我做的？"))
        s.commit()


def test_chat_history_hides_internal_ids_by_default():
    _seed_history()
    d = TestClient(app).get("/api/chat/history?conversation_id=orb&limit=2").json()
    assert d["ok"] is True
    assert d["messages"]
    assert "id" not in d["messages"][0]
    # The time is not an internal id: the orb shows it beside each bubble.
    assert d["messages"][0]["created_at"].endswith("+00:00")


def test_chat_history_can_emit_ids_for_relay_deduplication():
    _seed_history()
    d = TestClient(app).get(
        "/api/chat/history?conversation_id=orb&limit=2&include_ids=true"
    ).json()
    assert d["ok"] is True
    assert d["messages"]
    assert isinstance(d["messages"][0]["id"], int)
    assert d["messages"][0]["created_at"]


def test_chat_history_hides_obsolete_transient_notices_by_default():
    database.init_db()
    conversation_id = f"orb-transient-{uuid.uuid4().hex}"
    with database.get_session() as s:
        s.add(Conversation(id=conversation_id, title=""))
        s.add(Message(conversation_id=conversation_id, role="assistant",
                      content="目前尚未登入，無法使用小言。請先登入會員帳號。"))
        s.add(Message(conversation_id=conversation_id, role="assistant",
                      content="例行任務時間到：提醒我看房市新聞，到了預定時間，要我現在執行嗎？"))
        s.add(Message(conversation_id=conversation_id, role="assistant",
                      content="好的，我會協助你整理資料。"))
        s.commit()

    d = TestClient(app).get(
        f"/api/chat/history?conversation_id={conversation_id}&limit=10"
    ).json()

    assert d["ok"] is True
    assert [m["content"] for m in d["messages"]] == ["好的，我會協助你整理資料。"]


def test_chat_history_can_include_transient_notices_for_debugging():
    database.init_db()
    with database.get_session() as s:
        if s.get(Conversation, "orb-transient-debug") is None:
            s.add(Conversation(id="orb-transient-debug", title=""))
        s.add(Message(conversation_id="orb-transient-debug", role="assistant",
                      content="目前尚未登入，無法使用小言。請先登入會員帳號。"))
        s.commit()

    d = TestClient(app).get(
        "/api/chat/history?conversation_id=orb-transient-debug&limit=10&include_transient=true"
    ).json()

    assert d["ok"] is True
    assert d["messages"][0]["content"].startswith("目前尚未登入")
