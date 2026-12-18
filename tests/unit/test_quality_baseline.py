from __future__ import annotations

import json


def test_quality_baseline_writes_honest_report(monkeypatch, tmp_path):
    from scripts import quality_baseline as qb

    monkeypatch.setattr(qb.quality_metrics, "scorecard", lambda: {
        "target_score": 90, "measured_score": None, "evidence_ready": False,
        "release_gate_passed": False})
    monkeypatch.setattr(qb, "brain_baseline", lambda: {
        "case_count": 10, "correct": 10, "accuracy": 1.0,
        "latency": {"p50_ms": 1.0, "p95_ms": 2.0, "max_ms": 3.0},
        "misses": [], "target": {"accuracy": 0.95, "p95_ms": 20}})

    report = qb.run(tmp_path / "baseline.json")

    saved = json.loads((tmp_path / "baseline.json").read_text(encoding="utf-8"))
    assert report["offline_brain_gate_passed"] is True
    assert saved["scorecard"]["measured_score"] is None
    assert saved["honesty"] == "offline_accuracy_does_not_replace_real_machine_acceptance"
