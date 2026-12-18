from __future__ import annotations

import json

from scripts import production_acceptance as acceptance
from app.runtime.release_requirements import FIELD_REQUIREMENTS


def _fake_run(calls):
    def run(name, args, timeout=600):
        calls.append((name, args, timeout))
        return {"name": name, "ok": True, "returncode": 0}
    return run


def test_installed_package_does_not_require_unshipped_tests(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(acceptance, "ROOT", tmp_path)
    monkeypatch.setattr(acceptance, "_run", _fake_run(calls))

    report = acceptance.run(installed=True)

    assert "acceptance_unit_tests" not in [name for name, _args, _timeout in calls]
    assert "installed_runtime_smoke" in [name for name, _args, _timeout in calls]
    assert report["summary"]["not_applicable"] == 1
    assert report["not_applicable"][0]["reason"] == "not_applicable_in_clean_installed_package"
    assert report["report_path"].endswith("production-acceptance-installed.json")


def test_source_tree_keeps_acceptance_unit_tests(tmp_path, monkeypatch):
    calls = []
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    monkeypatch.setattr(acceptance, "ROOT", tmp_path)
    monkeypatch.setattr(acceptance, "_run", _fake_run(calls))

    report = acceptance.run(installed=False)

    assert "acceptance_unit_tests" in [name for name, _args, _timeout in calls]
    assert report["summary"]["not_applicable"] == 0
    assert report["automated_ok"] is True
    assert report["field_ready"] is False
    assert report["release_ready"] is False
    assert report["summary"]["field_ready"] is False
    assert report["report_path"].endswith("production-acceptance-source.json")
    assert [item["check_id"] for item in report["manual_required"]] == [
        check_id for check_id, _label in FIELD_REQUIREMENTS
    ]
    assert all(item["label_zh"] for item in report["manual_required"])


def test_manual_required_uses_current_missing_field_checks(tmp_path, monkeypatch):
    calls = []
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "field-acceptance-status.json").write_text(json.dumps({
        "all_passed": False,
        "missing_checks": [
            {
                "check_id": "windows_10_clean_install",
                "label": "Windows 10 clean machine install as a standard user",
                "label_zh": "Windows 10 乾淨電腦安裝，一般使用者權限",
                "validation": "record_missing",
                "record_command": "record win10",
            },
            {
                "check_id": "physical_microphone_stt_tts",
                "validation": "record_missing",
            },
        ],
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(acceptance, "ROOT", tmp_path)
    monkeypatch.setattr(acceptance, "_run", _fake_run(calls))

    report = acceptance.run(installed=False)

    assert report["summary"]["manual_required"] == 2
    assert [item["check_id"] for item in report["manual_required"]] == [
        "windows_10_clean_install",
        "physical_microphone_stt_tts",
    ]
    assert all(item["check_id"] != "skill_marketplace_cross_user"
               for item in report["manual_required"])
    assert report["manual_required"][0]["record_command"] == "record win10"
    assert report["manual_required"][1]["label_zh"] == "實體麥克風權限、校準、語音辨識與朗讀"


def test_release_ready_requires_no_manual_items(tmp_path, monkeypatch):
    calls = []
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "field-acceptance-status.json").write_text(json.dumps({
        "all_passed": True,
        "missing_checks": [],
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(acceptance, "ROOT", tmp_path)
    monkeypatch.setattr(acceptance, "_run", _fake_run(calls))

    report = acceptance.run(installed=False)

    assert report["ok"] is True
    assert report["automated_ok"] is True
    assert report["field_ready"] is True
    assert report["release_ready"] is True
    assert report["summary"]["manual_required"] == 0
