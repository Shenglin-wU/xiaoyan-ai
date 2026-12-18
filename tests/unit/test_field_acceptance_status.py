from __future__ import annotations

import datetime as dt
import hashlib
import importlib.util
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

_PATH = SCRIPTS / "field_acceptance_status.py"
_SPEC = importlib.util.spec_from_file_location("field_acceptance_status", _PATH)
status_mod = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(status_mod)


def _seed_installer(root: Path) -> str:
    installer = root / "dist" / "XiaoyanAI-Setup.exe"
    installer.parent.mkdir(parents=True, exist_ok=True)
    installer.write_bytes(b"installer")
    return hashlib.sha256(installer.read_bytes()).hexdigest()


def _seed_records(root: Path) -> None:
    installer_hash = _seed_installer(root)
    records = root / "reports" / "field-evidence-records"
    records.mkdir(parents=True, exist_ok=True)
    tested_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    for index, check_id in enumerate(status_mod.formal_release_gate.FIELD_CHECKS):
        artifact_name = f"{check_id}-{index}.txt"
        artifact = records / artifact_name
        artifact.write_text(f"redacted evidence for {check_id}", encoding="utf-8")
        build = 19045 if check_id == "windows_10_clean_install" else 22631
        record = {
            "schema_version": 2,
            "record_id": f"record-{index:02d}-abcdefgh",
            "check_id": check_id,
            "passed": True,
            "tested_at": tested_at,
            "release_version": status_mod.formal_release_gate.RELEASE_VERSION,
            "installer_sha256": installer_hash,
            "environment": {
                "os": "Windows",
                "windows_build": build,
                "architecture": "AMD64",
                "user_profile_has_non_ascii": True,
            },
            "evidence": {
                "artifact": artifact_name,
                "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
                "size_bytes": artifact.stat().st_size,
                "summary": "已完成去識別化實機驗收摘要",
            },
        }
        (records / f"{check_id}-{index}.json").write_text(
            json.dumps(record, ensure_ascii=False), encoding="utf-8")


def test_status_reports_missing_checks_without_records(tmp_path):
    _seed_installer(tmp_path)
    live = tmp_path / "reports" / "skill-marketplace-live-smoke.json"
    preflight = tmp_path / "reports" / "skill-marketplace-preflight.json"
    live.parent.mkdir(parents=True, exist_ok=True)
    live.write_text("{}", encoding="utf-8")
    preflight.write_text("{}", encoding="utf-8")

    report = status_mod.status(tmp_path)

    assert report["installer_present"] is True
    assert len(report["checks"]) == len(status_mod.formal_release_gate.FIELD_CHECKS)
    assert report["passed_count"] == 0
    assert report["all_passed"] is False
    assert report["missing_count"] == len(status_mod.formal_release_gate.FIELD_CHECKS)
    assert len(report["missing_checks"]) == len(status_mod.formal_release_gate.FIELD_CHECKS)
    assert "--check windows_10_clean_install" in report["missing_checks"][0]["record_command"]
    assert report["next_missing_check"]["check_id"] == "windows_10_clean_install"
    assert "--check windows_10_clean_install" in report["next_record_command"]
    assert report["missing_checks"][0]["label_zh"] == "Windows 10 乾淨電腦安裝，一般使用者權限"
    assert all(row["check_id"] != "skill_marketplace_cross_user" for row in report["checks"])
    assert report["privacy"] == "status_only_no_attachment_content_no_paths_no_identity"


def test_status_passes_when_all_formal_records_are_valid(tmp_path):
    _seed_records(tmp_path)

    report = status_mod.status(tmp_path)

    assert report["passed_count"] == report["total_count"]
    assert report["all_passed"] is True
    assert report["missing_count"] == 0
    assert report["missing_checks"] == []
    assert report["next_missing_check"] is None
    assert report["next_record_command"] is None
    assert all(row["validation"] == "verified" for row in report["checks"])
    assert all(row["label_zh"] for row in report["checks"])
    assert all(row["record_command"] is None for row in report["checks"])


def test_main_writes_default_status_report(tmp_path, monkeypatch, capsys):
    _seed_installer(tmp_path)
    monkeypatch.setattr(status_mod, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["field_acceptance_status.py"])

    assert status_mod.main() == 0

    output = tmp_path / "reports" / "field-acceptance-status.json"
    written = json.loads(output.read_text(encoding="utf-8"))
    assert written["all_passed"] is False
    assert written["missing_checks"][0]["validation"] == "record_missing"
    assert "field-acceptance-status" not in capsys.readouterr().err
