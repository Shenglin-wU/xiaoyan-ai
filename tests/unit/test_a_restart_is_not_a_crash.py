"""A stop the owner asked for (restart, update) is not reported as a crash."""
from __future__ import annotations

from app.runtime import control, problem_reporting, service_manager


def test_stopping_on_purpose_records_a_clean_exit(monkeypatch):
    problem_reporting.begin_run()                         # the orb is running
    monkeypatch.setattr(service_manager, "read_pid", lambda: None)
    monkeypatch.setattr(service_manager, "is_running", lambda: False)
    monkeypatch.setattr(service_manager, "release_lock", lambda: None)

    control.stop()                                        # then force-closed

    assert problem_reporting.begin_run() is False         # next start: no crash prompt


def test_a_real_crash_is_still_reported():
    problem_reporting.begin_run()                         # running, then killed unasked
    assert problem_reporting.begin_run() is True
