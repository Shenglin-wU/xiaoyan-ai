from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

_PATH = SCRIPTS / "goal_acceptance_matrix.py"
_SPEC = importlib.util.spec_from_file_location("goal_acceptance_matrix", _PATH)
matrix_mod = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(matrix_mod)


MOJIBAKE_MARKERS = (
    "\ufffd",
    "\u5699",
    "\u64a0\ue434",
    "\u96a4\ued68",
    "\u8763\u7b84",
    "\u929d",
    "\u6470",
    "\u95ae",
    "\u9788",
    "\u877b",
    "?\uea67\ue49d",
)


def _write(root: Path, rel: str, value: dict) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def _contains_mojibake(text: str) -> bool:
    return any(marker in text for marker in MOJIBAKE_MARKERS)


def _formal_identity() -> dict:
    return {
        "release_version": "0.1.16",
        "git_commit": "a" * 40,
        "quality_session_id": "marketplace-test-session",
        "generated_at": "2026-08-12T00:00:00+00:00",
    }


def test_goal_matrix_source_is_readable():
    text = _PATH.read_text(encoding="utf-8")
    assert "跨用戶技能上傳、下載與學習" in text
    assert "長時間待機與故障恢復" in text
    assert "正式上線驗收" in text
    assert not _contains_mojibake(text)


def test_goal_matrix_distinguishes_contract_from_field_evidence(tmp_path):
    _write(tmp_path, "reports/local-operation-preflight.json", {
        "passed": True,
        "case_count": 8,
        "passed_count": 8,
    })
    _write(tmp_path, "reports/local-operation-field-readiness.json", {
        "passed": False,
        "blockers": [
            "required_local_task_not_passed:task-34",
            "required_local_task_not_passed:task-35",
        ],
        "next_actions": ["收集 LINE 實機樣本"],
    })
    _write(tmp_path, "reports/skill-marketplace-live-smoke.json", {
        "cross_user_verified": True,
    })
    _write(tmp_path, "reports/skill-marketplace-preflight.json", {
        "passed": True,
    })

    report = matrix_mod.build(tmp_path)

    by_key = {item["key"]: item for item in report["items"]}
    assert by_key["skill_marketplace"]["passed"] is False
    assert by_key["skill_marketplace"]["label"] == "跨用戶技能上傳、下載與學習"
    assert by_key["skill_marketplace"]["validation"] == "identity_missing"
    assert by_key["cross_app_operation"]["passed"] is False
    assert by_key["cross_app_operation"]["label"] == "跨軟體操作與 LINE 任務"
    assert by_key["cross_app_operation"]["validation"] == "contract_passed_field_missing"
    assert "required_local_task_not_passed:task-34" in by_key["cross_app_operation"]["blockers"]
    assert any("cross_app_operation:" in blocker for blocker in report["blockers"])
    assert report["all_passed"] is False
    assert not _contains_mojibake(json.dumps(report, ensure_ascii=False))


def test_goal_matrix_reports_running_soak_as_not_complete(tmp_path):
    _write(tmp_path, "reports/standby-soak-8h.json", {
        "running": True,
        "duration_s": 1800,
        "sample_count": 60,
        "failure_count": 0,
    })
    _write(tmp_path, "reports/standby-soak-auto-promote.json", {
        "waiting": True,
        "live_status": {"running": True},
    })

    report = matrix_mod.build(tmp_path)

    soak = {item["key"]: item for item in report["items"]}["long_standby_recovery"]
    assert soak["passed"] is False
    assert soak["label"] == "長時間待機與故障恢復"
    assert soak["validation"] == "soak_running"
    assert "eight_hour_soak_not_complete" in soak["blockers"]
    assert any("8 小時待機測試" in action for action in soak["next_actions"])


def test_goal_matrix_deduplicates_next_actions(tmp_path):
    duplicate = "用桌面對話球收集語音樣本"
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": False,
        "missing_samples": [],
    })
    _write(tmp_path, "reports/voice-evidence-preflight.json", {
        "passed": False,
        "blockers": ["physical_mic_recognition_samples_missing"],
        "next_actions": [duplicate, duplicate],
    })
    _write(tmp_path, "reports/stt-accuracy-baseline.json", {"ok": True})
    _write(tmp_path, "reports/release-dashboard.json", {
        "stage": "waiting_for_8h_soak",
        "next_actions": [duplicate],
    })

    report = matrix_mod.build(tmp_path)

    assert report["next_actions"].count(duplicate) == 1


def test_goal_matrix_writes_readable_markdown(tmp_path):
    report = matrix_mod.build(tmp_path)
    markdown = tmp_path / "reports" / "goal-acceptance-matrix.md"

    matrix_mod.write_markdown(report, markdown)

    text = markdown.read_text(encoding="utf-8")
    assert "# 小言 AI 90 分目標驗收矩陣" in text
    assert "正式上線驗收" in text
    assert "## 下一步" in text
    assert not _contains_mojibake(text)


def test_goal_matrix_uses_strongest_skill_marketplace_evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "app.runtime.quality_session.event_identity",
        lambda create=False: {key: value for key, value in _formal_identity().items() if key != "generated_at"},
    )
    _write(tmp_path, "reports/skill-marketplace-live-smoke.json", {
        "cross_user_verified": False,
        "publish_test_skill": {"skipped": True, "reason": "not_requested"},
    })
    _write(tmp_path, "reports/skill-marketplace-live-smoke-verified.json", {
        **_formal_identity(),
        "cross_user_verified": True,
        "marketplace_evidence": {
            "cross_user_learning_verified": True,
            "verified_public_skill_count": 1,
            "visible_public_skill_count": 1,
            "installable_public_skill_count": 1,
            "failed_public_skill_count": 0,
            "read_only_download_install_verified": True,
            "publish_test_skill_verified": True,
            "cleanup_verified": True,
        },
    })
    _write(tmp_path, "reports/skill-marketplace-preflight.json", {"passed": True})

    report = matrix_mod.build(tmp_path)

    by_key = {item["key"]: item for item in report["items"]}
    assert by_key["skill_marketplace"]["passed"] is True
    assert by_key["skill_marketplace"]["validation"] == "verified_live_cross_user"
    assert "reports/skill-marketplace-live-smoke-verified.json" in by_key["skill_marketplace"]["evidence"]
    assert "skill_marketplace:skill_marketplace_cross_user_not_verified" not in report["blockers"]
