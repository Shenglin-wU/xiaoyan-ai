from __future__ import annotations

import importlib.util
from pathlib import Path


PATH = Path(__file__).resolve().parents[2] / "scripts" / "performance_evidence_report.py"
SPEC = importlib.util.spec_from_file_location("performance_evidence_report", PATH)
reporter = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(reporter)


def test_report_excludes_rows_outside_active_session(monkeypatch):
    session = {"release_version": "0.1.14", "git_commit": "1cecc5f",
               "quality_session_id": "new"}
    current = {**session, "kind": "task_turn", "field_evidence": True,
               "intent": "weather", "route": "deterministic_tool",
               "provider": "none", "execution_kind": "deterministic",
               "success": True, "tools": ["weather"],
               "metrics": {"total_elapsed_ms": 300, "tool_latency_ms": 200}}
    legacy = {**current, "quality_session_id": "old",
              "metrics": {"total_elapsed_ms": 17891}}
    monkeypatch.setattr(reporter.quality_session, "current", lambda create=False: session)
    monkeypatch.setattr(reporter.quality_session, "matches",
                        lambda row, active=None: row.get("quality_session_id") == "new")
    monkeypatch.setattr(reporter.quality_metrics, "events", lambda limit=1000: [legacy, current])
    monkeypatch.setattr(reporter.quality_metrics, "scorecard", lambda: {"measured_score": None})

    report = reporter.build_report()

    assert report["current_session"]["p95_ms"] == 300.0
    assert report["legacy_diagnostic_baseline"]["p95_ms"] == 17891.0
    assert report["slowest_10"][0]["dominant_phase"] == "Tool execution"
