from datetime import datetime, timezone
import uuid

import pytest
from sqlmodel import select

from app.agent import routine_intent, router
from app.db import database
from app.routines import store


def test_daily_routine_lifecycle_defaults_to_auto_run():
    r = store.create_daily(title="早安提醒", instruction="每天早上跟我說早安", time_local="08:30")
    assert r["enabled"] is True
    assert r["time_local"] == "08:30"
    assert r["requires_confirmation"] is False
    assert r["auto_run_allowed"] is True
    assert r["next_run_at"]

    due = store.due_routines(now=datetime(2099, 1, 1, tzinfo=timezone.utc))
    assert any(x["id"] == r["id"] for x in due)

    done = store.mark_completed(r["id"], completed_at=datetime(2099, 1, 1, tzinfo=timezone.utc))
    assert done["last_run_at"]
    assert done["next_run_at"] > done["last_run_at"]

    off = store.disable(r["id"])
    assert off["enabled"] is False


def test_create_daily_deduplicates_same_instruction_time_timezone():
    token = uuid.uuid4().hex
    instruction = f"每天9點提醒我看房市新聞 {token}"
    r1 = store.create_daily(title=f"房市新聞 {token}", instruction=instruction, time_local="09:00")
    r2 = store.create_daily(title=f"房市新聞 {token}", instruction=instruction, time_local="09:00")
    assert r2["id"] == r1["id"]
    assert r2["already_exists"] is True

    store.disable(r1["id"])


def test_create_daily_deduplicates_the_same_instruction_not_the_same_title():
    """A duplicate is the same instruction in the same slot. Matching on the title
    silently dropped a different instruction the owner happened to title alike."""
    token = uuid.uuid4().hex
    title = f"晨報測試 {token}"
    r1 = store.create_daily(title=title, instruction=f"每天9點提醒我看新聞 {token}", time_local="09:00")
    r2 = store.create_daily(title=title, instruction=f"每天9點提醒我看其他新聞 {token}", time_local="09:00")
    assert r2["id"] != r1["id"]
    assert r2["already_exists"] is False
    r3 = store.create_daily(title="別的標題", instruction=f"每天9點提醒我看新聞 {token}",
                            time_local="09:00")
    assert r3["id"] == r1["id"] and r3["already_exists"] is True

    store.disable(r1["id"])
    store.disable(r2["id"])


def test_create_daily_rejects_pasted_article_like_instruction():
    pasted = "\n".join(f"這是第 {i} 段很長的文章內容，不應該被當成例行任務。" for i in range(20))
    with pytest.raises(ValueError):
        store.create_daily(title="文章", instruction=pasted, time_local="09:00")


def test_create_daily_rejects_garbled_instruction():
    with pytest.raises(ValueError):
        store.create_daily(title="亂碼", instruction="??9??????", time_local="09:00")


def test_create_routine_api_rejects_pasted_article_like_instruction():
    from app.main import create_app
    from fastapi.testclient import TestClient

    c = TestClient(create_app())
    pasted = "\n".join(f"這是第 {i} 段很長的文章內容，不應該被當成例行任務。" for i in range(20))
    res = c.post("/api/routines", json={"title": "文章", "instruction": pasted})
    assert res.status_code == 400
    assert "not a routine command" in res.json()["detail"]


def test_routine_intent_create_list_and_disable():
    c = routine_intent.classify("每天早上8點提醒我看 AI 新聞")
    assert c["kind"] == "create_daily"
    assert c["time_local"] == "08:00"
    assert "AI 新聞" in c["instruction"]
    assert c["requires_confirmation"] is False
    assert c["auto_run_allowed"] is True

    listed = routine_intent.classify("我有哪些例行任務")
    assert listed["kind"] == "list"

    d = routine_intent.classify("取消 AI 新聞例行任務")
    assert d["kind"] == "disable"
    assert "AI 新聞" in d["query"]


def test_router_creates_routine_from_chat_without_second_confirmation():
    conv = f"routine-chat-create-{uuid.uuid4().hex}"
    res = router.handle_chat(f"每天晚上9點提醒我看房市新聞 {conv}", conv)
    assert res["meta"]["reason"] == "routine_created"
    routine = res["meta"]["routine"]
    assert routine["requires_confirmation"] is False
    assert routine["auto_run_allowed"] is True
    assert "不會再二次確認" in res["friendly_message"]


def test_router_disables_matching_routine_from_chat():
    token = uuid.uuid4().hex
    store.create_daily(title=f"看房市新聞 {token}", instruction=f"每天看房市新聞 {token}", time_local="21:00")
    res = router.handle_chat(f"取消 看房市新聞 {token} 例行任務", f"routine-chat-disable-{token}")
    assert res["meta"]["reason"] == "routine_disabled"
    assert res["meta"]["count"] >= 1


def test_clear_all_removes_routines_only():
    token = uuid.uuid4().hex
    store.create_daily(title=f"清空測試 {token}", instruction=f"每天提醒我清空測試 {token}", time_local="09:00")

    res = store.clear_all()

    assert res["count"] >= 1
    assert all(token not in r["title"] for r in store.list_routines(include_disabled=True))


def test_clear_all_removes_stale_routine_notifications_and_confirmation_history():
    from app.db.models import Conversation, Message, Notification

    token = uuid.uuid4().hex
    routine = store.create_daily(
        title=f"清空提醒 {token}",
        instruction=f"每天提醒我清空提醒 {token}",
        time_local="09:00",
    )
    database.init_db()
    with database.get_session() as s:
        if s.get(Conversation, "routine-clear-history") is None:
            s.add(Conversation(id="routine-clear-history", title=""))
        s.add(Notification(kind="routine_done", title="舊例行通知",
                           routine_id=routine["id"]))
        s.add(Notification(kind="info", title="保留一般通知"))
        s.add(Message(conversation_id="routine-clear-history", role="assistant",
                      content="例行任務時間到：提醒我看房市新聞，到了預定時間，要我現在執行嗎？"))
        s.add(Message(conversation_id="routine-clear-history", role="assistant",
                      content="這是一則正常回覆"))
        s.commit()

    res = store.clear_all()

    assert res["count"] >= 1
    assert res["routine_notifications_cleared"] >= 1
    assert res["transient_messages_deleted"] >= 1
    with database.get_session() as s:
        notes = s.exec(select(Notification)).all()
        messages = s.exec(select(Message)).all()
    assert all(n.kind != "routine_done" for n in notes)
    assert any(n.title == "保留一般通知" for n in notes)
    assert all("例行任務時間到" not in (m.content or "") for m in messages)
    assert any(m.content == "這是一則正常回覆" for m in messages)


def test_clear_routines_api():
    from app.main import create_app
    from fastapi.testclient import TestClient

    c = TestClient(create_app())
    token = uuid.uuid4().hex
    create = c.post("/api/routines", json={
        "title": f"API 清空測試 {token}",
        "instruction": f"每天提醒我 API 清空測試 {token}",
    })
    assert create.status_code == 200
    assert create.json()["routine"]["auto_run_allowed"] is True

    deleted = c.delete("/api/routines").json()

    assert deleted["ok"] is True
    assert deleted["count"] >= 1
    assert c.get("/api/routines").json()["routines"] == []


def test_no_second_loop_state_created_for_routine():
    conv = f"routine-no-task-state-{uuid.uuid4().hex}"
    router.handle_chat("每天早上9點提醒我看天氣", conv)
    assert database.get_task_state(conv) == {}
