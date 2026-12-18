from __future__ import annotations

import json

from app.agent import progress
from scripts import live_task_acceptance as acceptance


def test_acceptance_report_is_redacted_and_tagged_non_field(monkeypatch, tmp_path):
    def fake_post(_url, payload, _timeout):
        case = next(case for case in acceptance.CASES
                    if case["message"] == payload["message"])
        assert payload["client_mode"] == "acceptance"
        return 200, {
            "ok": True,
            "status": progress.DONE,
            "meta": {"reason": case["reason"]},
            "metrics": {"total_elapsed_ms": 12.5},
            "steps": [],
        }

    monkeypatch.setattr(acceptance, "_post", fake_post)
    output = tmp_path / "report.json"

    report = acceptance.run(output=output)

    assert report["ok"] is True
    assert report["client_mode"] == "acceptance"
    dumped = output.read_text(encoding="utf-8")
    for case in acceptance.CASES:
        assert case["message"] not in dumped
    assert json.loads(dumped)["honesty"].startswith("automated_acceptance")


def test_acceptance_fails_when_endpoint_omits_elapsed_metric(monkeypatch, tmp_path):
    monkeypatch.setattr(acceptance, "_post", lambda *_args: (
        200, {"ok": True, "status": progress.DONE,
              "meta": {"reason": "direct_time"}}))

    report = acceptance.run(output=tmp_path / "report.json")

    assert report["ok"] is False
    assert all(row["ok"] is False for row in report["cases"])
