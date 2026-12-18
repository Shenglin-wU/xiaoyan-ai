import uuid

from app.agent import progress
from app.team import dispatcher, roles, service, tracking


def test_role_catalog_is_responsibility_only():
    catalog = roles.list_roles()

    assert len(catalog) >= 7
    assert {item["id"] for item in catalog} >= {
        "chief_of_staff",
        "research_analyst",
        "web_operator",
        "quality_reviewer",
    }
    assert all("provider" not in item and "runtime" not in item for item in catalog)


def test_dispatcher_assigns_specialists_without_authorizing_publish():
    plan = dispatcher.assign("查楊梅實價登錄，整理成 PDF 後幫我發到 Facebook")

    assert plan["primary_role"] == "content_editor"
    assert "research_analyst" in plan["supporting_roles"]
    assert "document_producer" in plan["supporting_roles"]
    assert "web_operator" in plan["supporting_roles"]
    assert "quality_reviewer" in plan["supporting_roles"]
    assert plan["requires_approval"] is True


def test_work_order_lifecycle_persists_assignment_and_result():
    started = service.start(
        "幫我查桃園房市新聞並整理成 PDF",
        "team-lifecycle",
        source="local",
    )

    assert started is not None
    assert started["status"] == "running"
    assert started["primary_role"]["id"] == "document_producer"

    finished = service.finish(started["id"], {
        "status": progress.DONE,
        "friendly_message": "已整理完成。",
        "meta": {"reason": "document_created"},
    })

    assert finished is not None
    assert finished["status"] == "completed"
    saved = service.get_work_order(started["id"])
    assert saved is not None
    assert [event["event_type"] for event in saved["events"]] == [
        "assigned", "started", "completed",
    ]


def test_greetings_do_not_create_work_order():
    assert service.start("早安", "team-greeting") is None


def test_tracking_wraps_result_without_becoming_an_execution_path():
    calls = []

    result = tracking.run(
        "幫我整理市場資料",
        "team-tracking",
        source="local",
        operation=lambda: calls.append("router") or {
            "status": progress.DONE,
            "friendly_message": "資料整理完成。",
        },
    )

    assert calls == ["router"]
    assert result["work_order"]["status"] == "completed"


def test_tracking_does_not_repeat_completed_request_after_memory_cache_loss():
    request_id = f"durable-{uuid.uuid4().hex}"
    conversation_id = f"team-durable-{uuid.uuid4().hex}"
    calls = []

    first = tracking.run(
        "打開 LINE",
        conversation_id,
        source="local",
        request_id=request_id,
        operation=lambda: calls.append("router") or {
            "status": progress.DONE,
            "friendly_message": "LINE 已開啟。",
        },
    )
    second = tracking.run(
        "打開 LINE",
        conversation_id,
        source="local",
        request_id=request_id,
        operation=lambda: calls.append("duplicate") or {
            "status": progress.DONE,
            "friendly_message": "不應執行",
        },
    )

    assert calls == ["router"]
    assert first["work_order"]["status"] == "completed"
    assert second["meta"]["reason"] == "durable_request_replay"
    assert second["friendly_message"] == "LINE 已開啟。"


def test_persistent_request_id_reuse_with_different_instruction_is_blocked():
    request_id = f"conflict-{uuid.uuid4().hex}"
    conversation_id = f"team-conflict-{uuid.uuid4().hex}"
    service.start(
        "打開 LINE",
        conversation_id,
        request_id=request_id,
    )
    reused = service.start(
        "刪除桌面檔案",
        conversation_id,
        request_id=request_id,
    )

    result = tracking.reused_result(reused)

    assert result is not None
    assert result["status"] == progress.FAILED
    assert result["meta"]["reason"] == "persistent_request_id_conflict"
