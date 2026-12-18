from __future__ import annotations

import json
import urllib.error


def _isolate(monkeypatch, tmp_path):
    from app.runtime import problem_reporting as reports

    monkeypatch.setattr(reports, "REPORT_DIR", tmp_path)
    monkeypatch.setattr(reports, "QUEUE_DIR", tmp_path / "pending")
    monkeypatch.setattr(reports, "INSTALLATION_ID_FILE", tmp_path / "installation_id")
    monkeypatch.setattr(reports, "RUN_STATE_FILE", tmp_path / "run_state.json")
    monkeypatch.setattr(reports, "LAST_CRASH_FILE", tmp_path / "last_crash.json")
    return reports


def test_sanitize_removes_identity_content_secrets_queries_and_paths(monkeypatch, tmp_path):
    reports = _isolate(monkeypatch, tmp_path)
    raw = {
        "email": "person@example.com",
        "token": "secret-token",
        "conversation": ["private words"],
        "safe": {
            "error": "failed C:\\Users\\測試\\secret\\document.docx at "
                     "https://example.com/path?token=abc&name=person@example.com",
        },
    }
    safe = reports.sanitize(raw)
    dumped = json.dumps(safe, ensure_ascii=False)
    assert "person@example.com" not in dumped
    assert "secret-token" not in dumped
    assert "private words" not in dumped
    assert "測試" not in dumped
    assert "?token=" not in dumped
    assert "https://example.com/path" in dumped


def test_installation_id_is_random_persistent_and_not_hardware_derived(monkeypatch, tmp_path):
    reports = _isolate(monkeypatch, tmp_path)
    first = reports.anonymous_installation_id()
    second = reports.anonymous_installation_id()
    assert first == second
    assert first.startswith("xy-") and len(first) == 35


def test_offline_queue_always_requires_fresh_confirmation(monkeypatch, tmp_path):
    reports = _isolate(monkeypatch, tmp_path)
    report_id = "rpt-" + "a" * 32
    path = reports.queue_report({"report_id": report_id, "consent": {"explicit": True}})
    queued = json.loads(path.read_text(encoding="utf-8"))
    assert queued["queue"]["needs_reconfirmation"] is True
    assert queued["consent"]["explicit"] is False
    assert reports.pending_reports()[0]["report_id"] == report_id


def test_preview_is_exact_upload_body_and_omits_queue_metadata(monkeypatch, tmp_path):
    reports = _isolate(monkeypatch, tmp_path)
    report = {
        "schema_version": 1,
        "report_id": "rpt-" + "b" * 32,
        "installation_id": "xy-" + "c" * 32,
        "description": "failed person@example.com C:\\Users\\private\\a.txt",
        "queue": {"reason": "offline"},
        "_queue_path": "C:\\private\\queue.json",
    }
    payload = reports.transmission_payload(report)
    preview = reports.preview_text(report)
    exact_json = preview.split("以下是即將送出的已清理資料：\n", 1)[1]
    assert json.loads(exact_json) == payload
    assert payload["consent"]["explicit"] is True
    assert "queue" not in payload and "_queue_path" not in payload
    assert "person@example.com" not in preview and "C:\\Users" not in preview
    assert "不會傳送：對話內容" in preview


def test_delete_queue_cannot_unlink_an_arbitrary_path(monkeypatch, tmp_path):
    reports = _isolate(monkeypatch, tmp_path)
    victim = tmp_path / "keep.txt"
    victim.write_text("keep", encoding="utf-8")
    reports.delete_queued({"report_id": "invalid", "_queue_path": str(victim)})
    assert victim.exists()


def test_crash_marker_only_flags_unclean_previous_run(monkeypatch, tmp_path):
    reports = _isolate(monkeypatch, tmp_path)
    assert reports.begin_run() is False
    assert reports.begin_run() is True
    reports.mark_clean_shutdown()
    assert reports.begin_run() is False


def test_crash_summary_keeps_only_sanitized_type_and_message(monkeypatch, tmp_path):
    reports = _isolate(monkeypatch, tmp_path)
    reports.begin_run()
    reports.record_crash(RuntimeError(
        "failed C:\\Users\\測試\\private.txt person@example.com"
    ))
    assert reports.begin_run() is True
    summary = reports.last_crash_summary()
    dumped = json.dumps(summary, ensure_ascii=False)
    assert summary["error_type"] == "RuntimeError"
    assert "測試" not in dumped
    assert "person@example.com" not in dumped


def test_upload_failure_is_retryable_without_putting_token_in_payload(monkeypatch, tmp_path):
    reports = _isolate(monkeypatch, tmp_path)
    captured = {}

    def fail(req, timeout=0):
        captured["body"] = req.data
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(reports.urllib.request, "urlopen", fail)
    result = reports.upload_report({"report_id": "rpt-abc", "token": "must-not-leak"},
                                   token="header-token")
    assert result["ok"] is False and result["retryable"] is True
    assert b"must-not-leak" not in captured["body"]
    assert b"header-token" not in captured["body"]
