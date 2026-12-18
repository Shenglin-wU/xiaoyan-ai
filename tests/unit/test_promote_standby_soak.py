from __future__ import annotations

import importlib.util
import json
from pathlib import Path


_PATH = Path(__file__).resolve().parents[2] / "scripts" / "promote_standby_soak.py"
_SPEC = importlib.util.spec_from_file_location("promote_standby_soak", _PATH)
promoter = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(promoter)


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _complete_report() -> dict:
    samples = []
    for index in range(20):
        minute = index * 26
        hours = minute // 60
        minutes = minute % 60
        samples.append({
            "at": f"2026-07-16T{hours:02d}:{minutes:02d}:00",
            "service_state": "ready",
            "keepalive_running": True,
            "tts_available": True,
            "supervisor_restart_count": 0,
        })
    return {
        "ok": True,
        "running": False,
        "duration_s": 28801,
        "sample_count": 960,
        "failure_count": 0,
        "samples": samples,
        "failures": [],
        "resume_events": [],
        "resource_summary": {
            "sample_count": 20,
            "process_private_mb": {"first": 100.0, "last": 101.0, "growth": 1.0},
            "process_handle_count": {"first": 500, "last": 501, "growth": 1},
            "process_thread_count": {"first": 6, "last": 6, "growth": 0},
        },
    }


def test_promote_refuses_running_soak(tmp_path):
    source = tmp_path / "live.json"
    destination = tmp_path / "standby-soak-8h.json"
    report = _complete_report()
    report["running"] = True
    _write(source, report)

    result = promoter.promote(source=source, destination=destination)

    assert result["ok"] is False
    assert result["validation"] == "still_running"
    assert not destination.exists()


def test_promote_refuses_short_soak(tmp_path):
    source = tmp_path / "live.json"
    destination = tmp_path / "standby-soak-8h.json"
    report = _complete_report()
    report["duration_s"] = 28799
    _write(source, report)

    result = promoter.promote(source=source, destination=destination)

    assert result["ok"] is False
    assert result["validation"] == "duration_too_short"
    assert not destination.exists()


def test_promote_requires_last_healthy_sample(tmp_path):
    source = tmp_path / "live.json"
    destination = tmp_path / "standby-soak-8h.json"
    report = _complete_report()
    report["samples"][-1]["tts_available"] = False
    _write(source, report)

    result = promoter.promote(source=source, destination=destination)

    assert result["ok"] is False
    assert result["validation"] == "tts_unavailable"
    assert not destination.exists()


def test_promote_refuses_duration_without_sample_span(tmp_path):
    source = tmp_path / "live.json"
    destination = tmp_path / "standby-soak-8h.json"
    report = _complete_report()
    report["samples"] = report["samples"][:3]
    report["sample_count"] = 3
    _write(source, report)

    result = promoter.promote(source=source, destination=destination)

    assert result["ok"] is False
    assert result["validation"] == "sample_count_too_low"
    assert not destination.exists()


def test_promote_refuses_unrecovered_resume(tmp_path):
    source = tmp_path / "live.json"
    destination = tmp_path / "standby-soak-8h.json"
    report = _complete_report()
    report["resume_events"] = [{"detected_at": 1, "recovered": False}]
    _write(source, report)

    result = promoter.promote(source=source, destination=destination)

    assert result["ok"] is False
    assert result["validation"] == "resume_not_recovered"
    assert not destination.exists()


def test_promote_refuses_mismatched_failure_list(tmp_path):
    source = tmp_path / "live.json"
    destination = tmp_path / "standby-soak-8h.json"
    report = _complete_report()
    report["failure_count"] = 0
    report["failures"] = [{"reason": "runtime_unreachable"}]
    _write(source, report)

    result = promoter.promote(source=source, destination=destination)

    assert result["ok"] is False
    assert result["validation"] == "failures_present"
    assert not destination.exists()


def test_promote_requires_resource_summary(tmp_path):
    source = tmp_path / "live.json"
    destination = tmp_path / "standby-soak-8h.json"
    report = _complete_report()
    report.pop("resource_summary")
    _write(source, report)

    result = promoter.promote(source=source, destination=destination)

    assert result["ok"] is False
    assert result["validation"] == "resource_summary_missing"
    assert not destination.exists()


def test_promote_refuses_resource_growth_failures(tmp_path):
    source = tmp_path / "live.json"
    destination = tmp_path / "standby-soak-8h.json"
    report = _complete_report()
    report["failures"] = [{"reason": "process_memory_growth"}]
    report["failure_count"] = 1
    _write(source, report)

    result = promoter.promote(source=source, destination=destination)

    assert result["ok"] is False
    assert result["validation"] == "resource_failures_present"
    assert not destination.exists()


def test_promote_copies_completed_soak(tmp_path):
    source = tmp_path / "live.json"
    destination = tmp_path / "standby-soak-8h.json"
    _write(source, _complete_report())

    result = promoter.promote(source=source, destination=destination)

    assert result["ok"] is True
    assert result["validation"] == "verified"
    assert destination.exists()
    copied = json.loads(destination.read_text(encoding="utf-8"))
    assert copied["duration_s"] == 28801


def test_promote_allows_same_source_destination(tmp_path):
    source = tmp_path / "standby-soak-8h.json"
    _write(source, _complete_report())

    result = promoter.promote(source=source, destination=source)

    assert result["ok"] is True
    assert result["validation"] == "verified"
    assert result["same_path"] is True
    assert source.exists()
