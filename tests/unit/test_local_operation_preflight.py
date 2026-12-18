from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "scripts" / "local_operation_preflight.py"
SPEC = importlib.util.spec_from_file_location("local_operation_preflight", PATH)
preflight = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(preflight)


def test_local_operation_preflight_covers_folder_file_and_line_routes():
    report = preflight.build_report()

    assert report["passed"] is True
    assert report["case_count"] == 8
    assert report["coverage"] == {
        "open_folder": True,
        "open_file_manager": True,
        "open_path": True,
        "open_local_item": True,
        "open_line": True,
        "line_read": True,
        "line_reply_draft": True,
        "line_reply_send_confirmed": True,
    }
    assert report["evidence_kind"] == "contract_preflight_not_physical_field_evidence"
    assert "no_line_content" in report["privacy"]


def test_local_operation_preflight_drafts_line_without_pressing_enter():
    report = preflight.build_report()
    draft = next(row for row in report["cases"] if row["id"] == "draft_line_reply")

    assert draft["passed"] is True
    assert draft["reason"] == "direct_line_reply_drafted"
    assert draft["safety"] == "draft_only_no_send_until_confirmed"
    assert not any(call["tool"] == "desktop_press_key" for call in draft["tool_calls"])


def test_local_operation_preflight_redacts_paths_and_typed_text():
    report = preflight.build_report()
    encoded = json.dumps(report, ensure_ascii=False)

    assert "xiaoyan-local-preflight" not in encoded
    assert "指定檔案" not in encoded
    assert "收到，我稍後處理" not in encoded
    assert "<redacted>" in encoded


def test_main_writes_default_report_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(preflight, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["local_operation_preflight.py"])

    assert preflight.main() == 0

    written = json.loads(
        (tmp_path / "reports" / "local-operation-preflight.json").read_text(encoding="utf-8")
    )
    assert written["passed"] is True
    assert "local_operation_preflight" not in capsys.readouterr().err
