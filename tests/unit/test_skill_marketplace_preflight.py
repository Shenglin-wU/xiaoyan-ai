from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "scripts" / "skill_marketplace_preflight.py"
SPEC = importlib.util.spec_from_file_location("skill_marketplace_preflight", PATH)
preflight = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(preflight)


def test_skill_marketplace_preflight_passes_full_offline_contract():
    report = preflight.build_report()

    assert report["passed"] is True
    checks = report["checks"]
    assert checks["upload_ok"] is True
    assert checks["queue_records_failed_upload"] is True
    assert checks["queue_retry_uploads"] is True
    assert checks["market_list_redacted"] is True
    assert checks["market_zip_install_ok"] is True
    assert checks["market_zip_source_used"] is True
    assert report["evidence_kind"] == "offline_contract_preflight_not_live_website_evidence"


def test_skill_marketplace_preflight_report_is_redacted():
    report = preflight.build_report()
    encoded = json.dumps(report, ensure_ascii=False)

    assert "desktop-token" not in encoded
    assert "SECRET" not in encoded
    assert "user@example.com" not in encoded
    assert "C:\\Users" not in encoded
    assert "請整理重點" not in encoded
    assert "skill_json" not in encoded
    assert "skill_md" not in encoded


def test_main_writes_default_report_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(preflight, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["skill_marketplace_preflight.py"])

    assert preflight.main() == 0

    written = json.loads(
        (tmp_path / "reports" / "skill-marketplace-preflight.json").read_text(encoding="utf-8")
    )
    assert written["passed"] is True
    assert "skill_marketplace_preflight" not in capsys.readouterr().err
