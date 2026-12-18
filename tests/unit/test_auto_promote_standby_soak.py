from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys


_PATH = Path(__file__).resolve().parents[2] / "scripts" / "auto_promote_standby_soak.py"
_SPEC = importlib.util.spec_from_file_location("auto_promote_standby_soak", _PATH)
auto_promoter = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(auto_promoter)


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _complete_report() -> dict:
    samples = []
    for index in range(20):
        minute = index * 26
        samples.append({
            "at": f"2026-07-16T{minute // 60:02d}:{minute % 60:02d}:00",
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


def _stale_failed_report() -> dict:
    report = _complete_report()
    report["ok"] = False
    report["running"] = False
    report["duration_s"] = 100
    report["sample_count"] = 1
    report["failure_count"] = 1
    report["failures"] = [{"reason": "runtime_unreachable"}]
    report["samples"] = [{
        "at": "2026-07-15T00:00:00",
        "service_state": "error",
        "keepalive_running": False,
        "tts_available": False,
        "supervisor_restart_count": 1,
    }]
    return report


def _running_newer_report() -> dict:
    report = _complete_report()
    report["running"] = True
    report["samples"][-1]["at"] = "2026-07-17T23:00:00"
    return report


def test_check_once_refuses_running_report(tmp_path):
    source = tmp_path / "live.json"
    destination = tmp_path / "standby-soak-8h.json"
    report = _complete_report()
    report["running"] = True
    _write(source, report)

    result = auto_promoter.check_once(
        source=source,
        destination=destination,
        refresh=False,
    )

    assert result["promotion"]["ok"] is False
    assert result["promotion"]["validation"] == "still_running"
    assert result["live_status"]["running"] is True
    assert result["live_status"]["target_duration_s"] == 8 * 3600
    assert not destination.exists()


def test_check_once_promotes_completed_report_without_refresh(tmp_path):
    source = tmp_path / "live.json"
    destination = tmp_path / "standby-soak-8h.json"
    _write(source, _complete_report())

    result = auto_promoter.check_once(
        source=source,
        destination=destination,
        refresh=False,
    )

    assert result["promotion"]["ok"] is True
    assert result["promotion"]["validation"] == "verified"
    assert result["refresh_ok"] is None
    assert destination.exists()


def test_refresh_commands_include_production_acceptance_before_dashboard():
    commands = auto_promoter.REFRESH_COMMANDS
    command_names = [" ".join(command) for command in commands]

    assert any("scripts/production_acceptance.py" in item for item in command_names)
    production_index = next(
        index for index, item in enumerate(command_names)
        if "scripts/production_acceptance.py" in item
    )
    dashboard_index = next(
        index for index, item in enumerate(command_names)
        if "scripts/release_dashboard.py" in item
    )
    assert production_index < dashboard_index
    assert "--zip" in commands[production_index]
    assert "reports/production-acceptance-package.json" in commands[production_index]


def test_check_once_uses_newer_destination_over_stale_default_source(tmp_path):
    source = tmp_path / "standby-soak-live-current.json"
    destination = tmp_path / "standby-soak-8h.json"
    _write(source, _stale_failed_report())
    _write(destination, _running_newer_report())

    result = auto_promoter.check_once(
        source=source,
        destination=destination,
        refresh=False,
    )

    assert result["effective_source"] == str(destination)
    assert result["source_selection"] == "latest_sample_at"
    assert result["live_status"]["running"] is True
    assert result["promotion"]["ok"] is False
    assert result["promotion"]["validation"] == "still_running"


def test_check_once_promotes_when_effective_source_is_destination(tmp_path):
    source = tmp_path / "standby-soak-live-current.json"
    destination = tmp_path / "standby-soak-8h.json"
    report = _complete_report()
    report["samples"][-1]["at"] = "2026-07-17T23:00:00"
    _write(source, _stale_failed_report())
    _write(destination, report)

    result = auto_promoter.check_once(
        source=source,
        destination=destination,
        refresh=False,
    )

    assert result["effective_source"] == str(destination)
    assert result["promotion"]["ok"] is True
    assert result["promotion"]["validation"] == "verified"
    assert result["promotion"]["same_path"] is True


def test_wait_and_promote_writes_timeout_status(tmp_path):
    source = tmp_path / "live.json"
    destination = tmp_path / "standby-soak-8h.json"
    status = tmp_path / "status.json"
    report = _complete_report()
    report["running"] = True
    _write(source, report)

    result = auto_promoter.wait_and_promote(
        source=source,
        destination=destination,
        status_path=status,
        poll_s=1,
        timeout_s=0,
        refresh=False,
    )

    assert result["promotion"]["ok"] is False
    assert result["timed_out"] is True
    assert status.exists()
    saved = json.loads(status.read_text(encoding="utf-8"))
    assert saved["timed_out"] is True


def test_instance_lock_allows_only_one_auto_promoter(tmp_path):
    lock = tmp_path / "auto-promote.lock"
    fd = auto_promoter._acquire_instance_lock(lock)
    assert isinstance(fd, int)
    try:
        assert auto_promoter._acquire_instance_lock(lock) is None
    finally:
        auto_promoter._release_instance_lock(lock, fd)

    fd2 = auto_promoter._acquire_instance_lock(lock)
    assert isinstance(fd2, int)
    auto_promoter._release_instance_lock(lock, fd2)


def test_main_reports_already_running_as_operator_ok(tmp_path, monkeypatch, capsys):
    lock = tmp_path / "auto-promote.lock"
    status = tmp_path / "status.json"
    _write(status, {
        "schema_version": 1,
        "checked_at": "2026-07-17T20:00:00",
        "waiting": True,
        "live_status": {"running": True, "sample_count": 42},
        "promotion": {"ok": False, "validation": "still_running"},
    })
    fd = auto_promoter._acquire_instance_lock(lock)
    assert isinstance(fd, int)
    monkeypatch.setattr(sys, "argv", [
        "auto_promote_standby_soak.py",
        "--once",
        "--lock",
        str(lock),
        "--status",
        str(status),
    ])
    try:
        assert auto_promoter.main() == 0
    finally:
        auto_promoter._release_instance_lock(lock, fd)

    saved = json.loads(status.read_text(encoding="utf-8"))
    assert saved["already_running"] is True
    assert saved["operator_status"] == "watcher_already_running"
    assert saved["waiting"] is True
    assert saved["live_status"]["sample_count"] == 42
    assert saved["promotion"]["validation"] == "still_running"
    assert "already_running" in capsys.readouterr().out
