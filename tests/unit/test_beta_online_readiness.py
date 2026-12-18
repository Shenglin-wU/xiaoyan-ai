from __future__ import annotations

import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "beta_online_readiness.py"
SPEC = importlib.util.spec_from_file_location("beta_online_readiness", SCRIPT)
beta = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(beta)


def _write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def _seed_beta_ready_tree(root: Path, *, notes: str = "小言 AI Windows 0.0.63 測試版更新。") -> None:
    sha = "a" * 64
    url = "https://example.com/XiaoyanAI-Setup.exe"
    _write_json(root / "dist" / "installer-report.json", {
        "version": "0.0.63",
        "sha256": sha,
        "signing": {"signed": False, "reason": "signtool_not_found"},
    })
    _write_json(root / "reports" / "public-release-packet.json", {
        "ok": True,
        "release": {
            "version": "0.0.63",
            "sha256": sha,
            "download_url": url,
            "asset_probe": {"ok": True},
        },
    })
    _write_json(root / "reports" / "official-site-readiness.json", {
        "required_ok": True,
        "site": "https://twfzai.com",
    })
    _write_json(root / "reports" / "formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 71.11,
        "missing_required_gates": ["live_task_and_voice_quality", "physical_field_matrix"],
        "required_gates": {
            "package_and_architecture": True,
            "official_site_update": True,
            "skill_marketplace_cross_user": True,
            "local_operation_field": True,
            "eight_hour_soak": True,
            "live_task_and_voice_quality": False,
            "physical_field_matrix": False,
        },
    })
    _write_json(root / "reports" / "release-dashboard.json", {
        "stage": "collect_live_quality_samples",
    })
    _write_json(root.parent / "xiaoyan-web" / "release_manifest.json", {
        "version": "0.0.63",
        "download_url": url,
        "sha256": sha,
        "notes": notes,
    })


def test_beta_ready_allows_limited_testing_without_production_claim(tmp_path):
    _seed_beta_ready_tree(tmp_path)

    report = beta.evaluate(tmp_path)

    assert report["beta_ready"] is True
    assert report["production_ready"] is False
    assert report["recommended_label"] == "Beta 測試版"
    assert report["not_production_reasons"] == [
        "live_task_and_voice_quality",
        "physical_field_matrix",
    ]
    assert report["beta_checks"]["beta_notes_do_not_claim_stable"] is True


def test_beta_readiness_rejects_stable_notes_when_formal_gate_is_missing(tmp_path):
    _seed_beta_ready_tree(tmp_path, notes="小言 AI Windows 0.0.63 穩定版更新。")

    report = beta.evaluate(tmp_path)

    assert report["beta_ready"] is False
    assert report["production_ready"] is False
    assert report["recommended_label"] == "暫不開放"
    assert report["beta_checks"]["beta_notes_do_not_claim_stable"] is False


def test_beta_readiness_requires_manifest_to_match_release(tmp_path):
    _seed_beta_ready_tree(tmp_path)
    manifest = tmp_path.parent / "xiaoyan-web" / "release_manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["sha256"] = "b" * 64
    manifest.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    report = beta.evaluate(tmp_path)

    assert report["beta_ready"] is False
    assert report["beta_checks"]["web_manifest_matches_release"] is False
    assert report["version_match"]["sha256_matches"] is False
