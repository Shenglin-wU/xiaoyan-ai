from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
PATH = SCRIPTS / "local_operation_field_session.py"
SPEC = importlib.util.spec_from_file_location("local_operation_field_session", PATH)
runner = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(runner)


def _session(tmp_path: Path) -> Path:
    path = tmp_path / "field-quality-session.json"
    path.write_text(json.dumps({
        "next_task_prompts": [
            {"id": "task-31", "intent": "open_app", "route": "desktop", "prompt": "打開 LINE 軟體"},
            {"id": "task-32", "intent": "open_folder", "route": "desktop", "prompt": "打開下載資料夾"},
            {"id": "task-33", "intent": "open_folder_item", "route": "desktop", "prompt": "打開下載資料夾裡的測試報告"},
            {"id": "task-34", "intent": "line_read", "route": "desktop", "prompt": "幫我讀 LINE 訊息"},
            {"id": "task-35", "intent": "line_reply_draft", "route": "desktop", "prompt": "在目前 LINE 聊天室回覆：收到，我稍後處理"},
            {"id": "task-36", "intent": "line_reply_send", "route": "desktop", "prompt": "確定送出"},
            {"id": "task-37", "intent": "file_manager", "route": "desktop", "prompt": "打開檔案總管"},
            {"id": "task-38", "intent": "open_path", "route": "desktop", "prompt": "打開測試路徑"},
        ]
    }, ensure_ascii=False), encoding="utf-8")
    return path


def test_select_tasks_excludes_send_by_default(tmp_path):
    session = json.loads(_session(tmp_path).read_text(encoding="utf-8"))

    selected = runner.select_tasks(session)

    assert [item["id"] for item in selected] == [
        "task-31", "task-32", "task-33", "task-34", "task-35", "task-37", "task-38",
    ]
    assert all(item["risk"] == "safe_or_draft" for item in selected)


def test_select_tasks_can_include_send_when_requested(tmp_path):
    session = json.loads(_session(tmp_path).read_text(encoding="utf-8"))

    selected = runner.select_tasks(session, include_send=True)

    assert "task-36" in [item["id"] for item in selected]
    send = next(item for item in selected if item["id"] == "task-36")
    assert send["risk"] == "external_send"


def test_select_tasks_can_be_limited_to_explicit_safe_ids(tmp_path):
    session = json.loads(_session(tmp_path).read_text(encoding="utf-8"))

    selected = runner.select_tasks(
        session,
        include_send=True,
        task_ids=["task-31", "task-32", "task-36", "unknown"],
    )

    assert [item["id"] for item in selected] == ["task-31", "task-32", "task-36"]
    assert selected[-1]["risk"] == "external_send"


def test_select_tasks_uses_catalog_for_explicit_ids_when_session_has_no_prompts():
    selected = runner.select_tasks(
        {"next_task_prompts": []},
        task_ids=["task-34", "task-35"],
    )

    assert [item["id"] for item in selected] == ["task-34", "task-35"]
    assert [item["intent"] for item in selected] == ["line_read", "line_reply_draft"]
    assert all(item["risk"] == "safe_or_draft" for item in selected)


def test_dry_run_does_not_post_or_write_prompt_text(tmp_path):
    called = False

    def fake_post(endpoint, payload):  # noqa: ANN001
        nonlocal called
        called = True
        return {"ok": True, "status": "done"}

    output = tmp_path / "run.json"
    report = runner.run_session(
        session_path=_session(tmp_path),
        output=output,
        dry_run=True,
        operator_confirm=False,
        post_json=fake_post,
    )

    assert called is False
    assert report["mode"] == "dry_run"
    assert report["sent_count"] == 0
    written = output.read_text(encoding="utf-8")
    assert "打開 LINE 軟體" not in written
    assert "幫我讀 LINE 訊息" not in written
    assert "task_ids_intents_routes_statuses_timings_only" in written


def test_real_run_requires_operator_confirmation(tmp_path):
    with pytest.raises(PermissionError):
        runner.run_session(
            session_path=_session(tmp_path),
            output=tmp_path / "run.json",
            dry_run=False,
            operator_confirm=False,
        )


def test_line_send_requires_extra_explicit_ack(tmp_path):
    with pytest.raises(PermissionError):
        runner.run_session(
            session_path=_session(tmp_path),
            output=tmp_path / "run.json",
            dry_run=False,
            operator_confirm=True,
            include_send=True,
            understand_line_send=False,
        )


def test_line_visible_read_and_draft_require_extra_explicit_ack(tmp_path):
    with pytest.raises(PermissionError):
        runner.run_session(
            session_path=_session(tmp_path),
            output=tmp_path / "run.json",
            dry_run=False,
            operator_confirm=True,
            task_ids=["task-34"],
            understand_line_visible=False,
        )
    with pytest.raises(PermissionError):
        runner.run_session(
            session_path=_session(tmp_path),
            output=tmp_path / "run.json",
            dry_run=False,
            operator_confirm=True,
            task_ids=["task-35"],
            understand_line_visible=False,
        )


def test_operator_confirm_posts_safe_payload_and_redacts_output(tmp_path):
    payloads = []

    def fake_post(endpoint, payload):  # noqa: ANN001
        payloads.append((endpoint, payload))
        return {
            "ok": True,
            "status": "done",
            "steps": [{"tool": "desktop_open_app", "success": True, "verified": True}],
            "meta": {"reason": "direct_open_app", "tool_loop": False, "route_latency_ms": 42},
            "friendly_message": "已打開 LINE 軟體",
        }

    output = tmp_path / "run.json"
    report = runner.run_session(
        session_path=_session(tmp_path),
        output=output,
        dry_run=False,
        operator_confirm=True,
        max_tasks=1,
        post_json=fake_post,
    )

    assert len(payloads) == 1
    assert payloads[0][1]["client_mode"] == "fast"
    assert payloads[0][1]["source"] == "local"
    assert report["sent_count"] == 1
    assert report["results"][0]["tool_loop"] is False
    assert report["results"][0]["route_latency_ms"] == 42
    written = output.read_text(encoding="utf-8")
    assert "打開 LINE 軟體" not in written
    assert "已打開 LINE 軟體" not in written

def test_operator_confirm_only_posts_requested_task_ids(tmp_path):
    payloads = []

    def fake_post(endpoint, payload):  # noqa: ANN001
        payloads.append(payload)
        return {"ok": True, "status": "done", "steps": []}

    report = runner.run_session(
        session_path=_session(tmp_path),
        output=tmp_path / "run.json",
        dry_run=False,
        operator_confirm=True,
        task_ids=["task-32", "task-33"],
        post_json=fake_post,
    )

    assert report["requested_task_ids"] == ["task-32", "task-33"]
    assert [row["id"] for row in report["results"]] == ["task-32", "task-33"]
    assert len(payloads) == 2


def test_operator_confirm_merges_existing_partial_runs_by_task_id(tmp_path):
    output = tmp_path / "run.json"
    output.write_text(json.dumps({
        "results": [
            {"id": "task-31", "sent": True, "ok": True, "status": "done", "verified_steps": 1}
        ],
    }), encoding="utf-8")

    def fake_post(endpoint, payload):  # noqa: ANN001
        return {"ok": True, "status": "done", "steps": []}

    report = runner.run_session(
        session_path=_session(tmp_path),
        output=output,
        dry_run=False,
        operator_confirm=True,
        task_ids=["task-32"],
        post_json=fake_post,
    )

    assert [row["id"] for row in report["results"]] == ["task-31", "task-32"]
    assert report["sent_count"] == 2


def test_operator_confirm_creates_safe_download_fixture_for_open_file_task(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(runner.Path, "home", lambda: home)

    session = {"next_task_prompts": [
        {"id": "task-33", "intent": "open_folder_item", "route": "desktop",
         "prompt": "打開下載資料夾裡的測試報告"},
    ]}
    session_path = tmp_path / "session.json"
    session_path.write_text(json.dumps(session, ensure_ascii=False), encoding="utf-8")

    def fake_post(endpoint, payload):  # noqa: ANN001
        return {
            "ok": True,
            "status": "done",
            "steps": [{"tool": "desktop_open_path", "success": True, "verified": True}],
            "meta": {"reason": "direct_open_named_local_item", "tool_loop": False},
        }

    report = runner.run_session(
        session_path=session_path,
        output=tmp_path / "out.json",
        dry_run=False,
        operator_confirm=True,
        task_ids=["task-33"],
        post_json=fake_post,
    )

    fixture = home / "Downloads" / "小言測試報告.txt"
    assert fixture.exists()
    assert report["local_fixtures"] == [{
        "task_id": "task-33",
        "name": "小言測試報告.txt",
        "created_or_exists": True,
    }]
    assert str(home) not in json.dumps(report, ensure_ascii=False)


def test_operator_confirm_creates_safe_path_fixture_for_explicit_path_task(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(runner.Path, "home", lambda: home)
    payloads = []

    def fake_post(endpoint, payload):  # noqa: ANN001
        payloads.append(payload)
        return {
            "ok": True,
            "status": "done",
            "steps": [{"tool": "desktop_open_path", "success": True, "verified": True}],
            "meta": {"reason": "direct_open_path", "tool_loop": False},
        }

    report = runner.run_session(
        session_path=_session(tmp_path),
        output=tmp_path / "out.json",
        dry_run=False,
        operator_confirm=True,
        task_ids=["task-38"],
        post_json=fake_post,
    )

    fixture = home / "Downloads" / "小言測試資料夾"
    assert fixture.exists()
    assert payloads[0]["message"] == f"打開路徑 {fixture}"
    assert report["local_fixtures"] == [{
        "task_id": "task-38",
        "name": "小言測試資料夾",
        "created_or_exists": True,
    }]
    assert str(home) not in json.dumps(report, ensure_ascii=False)


def test_line_visible_ack_allows_read_sampling_without_prompt_leak(tmp_path):
    payloads = []

    def fake_post(endpoint, payload):  # noqa: ANN001
        payloads.append(payload)
        return {
            "ok": True,
            "status": "done",
            "steps": [{"tool": "desktop_snapshot", "success": True, "verified": True}],
            "meta": {"reason": "direct_line_read", "tool_loop": False},
            "friendly_message": "目前只能讀取 LINE 視窗上看得到的內容。",
        }

    output = tmp_path / "run.json"
    report = runner.run_session(
        session_path=_session(tmp_path),
        output=output,
        dry_run=False,
        operator_confirm=True,
        task_ids=["task-34"],
        understand_line_visible=True,
        post_json=fake_post,
    )

    assert len(payloads) == 1
    assert report["results"][0]["id"] == "task-34"
    assert report["results"][0]["reason"] == "direct_line_read"
    written = output.read_text(encoding="utf-8")
    assert "幫我讀 LINE 訊息" not in written
    assert "目前只能讀取 LINE" not in written
