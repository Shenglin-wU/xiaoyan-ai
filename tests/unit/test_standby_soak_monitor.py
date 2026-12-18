import importlib.util
from pathlib import Path


_PATH = Path(__file__).resolve().parents[2] / "scripts" / "standby_soak_test.py"
_SPEC = importlib.util.spec_from_file_location("standby_soak_test", _PATH)
monitor = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(monitor)


def test_failure_reasons_detect_runtime_voice_keepalive_and_stale_subsystems():
    reasons = monitor._failure_reasons(
        health_ok=True,
        status_ok=True,
        voice_ok=True,
        status={
            "keepalive": {"running": False},
            "subsystems": {"api": {"state": "healthy"}, "voice": {"state": "stale"}},
        },
        voice={"keepalive": {"running": False}},
    )

    assert reasons == [
        "keepalive_not_running",
        "subsystem_voice_stale",
        "voice_keepalive_not_running",
    ]


def test_failure_reasons_accept_healthy_runtime_without_server_stt():
    reasons = monitor._failure_reasons(
        health_ok=True,
        status_ok=True,
        voice_ok=True,
        status={
            "keepalive": {"running": True},
            "subsystems": {"api": {"state": "healthy"}, "voice": {"state": "healthy"}},
        },
        voice={
            "keepalive": {"running": True},
            "checks": {"server_stt_enabled": False},
        },
    )

    assert reasons == []


def test_failure_reasons_accepts_runtime_subsystem_list_contract():
    reasons = monitor._failure_reasons(
        health_ok=True,
        status_ok=True,
        voice_ok=True,
        status={
            "keepalive": {"running": True},
            "subsystems": [
                {"name": "api", "state": "healthy"},
                {"name": "agent_loop", "state": "healthy"},
                {"name": "voice", "state": "healthy"},
            ],
        },
        voice={"keepalive": {"running": True}},
    )

    assert reasons == []


def test_failure_reasons_detects_measurement_endpoint_outages():
    reasons = monitor._failure_reasons(
        health_ok=True,
        status_ok=True,
        voice_ok=True,
        latency_ok=False,
        quality_ok=False,
        status={"keepalive": {"running": True}, "subsystems": []},
        voice={"keepalive": {"running": True}},
    )

    assert reasons == ["voice_latency_unreachable", "quality_scorecard_unreachable"]


def test_failure_reasons_detects_missing_tts_when_voice_reply_is_enabled():
    reasons = monitor._failure_reasons(
        health_ok=True,
        status_ok=True,
        voice_ok=True,
        status={"keepalive": {"running": True}, "subsystems": []},
        voice={
            "keepalive": {"running": True},
            "checks": {"voice_reply_enabled": True},
            "tts": {"available": False, "reason": "no_tts_provider"},
        },
    )

    assert reasons == ["tts_unavailable_while_voice_reply_enabled"]


def test_failure_reasons_detects_supervisor_error_and_restart_delta():
    reasons = monitor._failure_reasons(
        health_ok=True,
        status_ok=True,
        voice_ok=True,
        status={
            "supervised": True,
            "supervisor": {"state": "error", "restart_count": 3},
            "keepalive": {"running": True},
            "subsystems": [],
        },
        voice={"keepalive": {"running": True}},
        initial_restart_count=2,
    )

    assert reasons == ["supervisor_error", "supervisor_unexpected_restart"]


def test_resource_growth_requires_minimum_samples_and_both_thresholds():
    baseline = {"private_mb": 100.0, "handle_count": 100, "python_thread_count": 10}
    current = {"private_mb": 400.0, "handle_count": 1200, "python_thread_count": 120}

    assert monitor._resource_failure_reasons(
        baseline=baseline, current=current, sample_count=19) == []
    assert monitor._resource_failure_reasons(
        baseline=baseline, current=current, sample_count=20) == [
            "process_memory_growth",
            "process_handle_growth",
            "process_thread_growth",
        ]


def test_resource_growth_ignores_transient_busy_spike_when_recent_window_recovers():
    baseline = {"private_mb": 250.0, "working_set_mb": 120.0,
                "handle_count": 400, "python_thread_count": 7}
    recent = [
        {"process_private_mb": 300.0, "process_working_set_mb": 160.0,
         "process_handle_count": 410, "process_thread_count": 7},
        {"process_private_mb": 930.0, "process_working_set_mb": 790.0,
         "process_handle_count": 550, "process_thread_count": 8},
        {"process_private_mb": 455.0, "process_working_set_mb": 315.0,
         "process_handle_count": 545, "process_thread_count": 7},
    ]

    assert monitor._resource_failure_reasons(
        baseline=baseline,
        current={"private_mb": 455.0, "working_set_mb": 315.0,
                 "handle_count": 545, "python_thread_count": 7},
        recent_samples=recent,
        sample_count=30,
    ) == []


def test_resource_growth_detects_sustained_memory_growth_window():
    baseline = {"private_mb": 100.0, "handle_count": 100, "python_thread_count": 10}
    recent = [
        {"process_private_mb": 390.0, "process_handle_count": 100,
         "process_thread_count": 10},
        {"process_private_mb": 405.0, "process_handle_count": 100,
         "process_thread_count": 10},
        {"process_private_mb": 410.0, "process_handle_count": 100,
         "process_thread_count": 10},
    ]

    assert monitor._resource_failure_reasons(
        baseline=baseline,
        current={"private_mb": 410.0, "handle_count": 100, "python_thread_count": 10},
        recent_samples=recent,
        sample_count=30,
    ) == ["process_memory_growth"]


def test_resource_summary_reports_first_last_peak_and_growth():
    summary = monitor._resource_summary([
        {"process_private_mb": 100.0, "process_handle_count": 50},
        {"process_private_mb": 140.0, "process_handle_count": 45},
        {"process_private_mb": 120.0, "process_handle_count": 60},
    ], {"private_mb": 100.0, "handle_count": 50})

    assert summary["process_private_mb"] == {
        "first": 100.0, "last": 120.0, "peak": 140.0, "growth": 20.0,
    }
    assert summary["process_handle_count"] == {
        "first": 50.0, "last": 60.0, "peak": 60.0, "growth": 10.0,
    }


def test_live_report_payload_has_top_level_progress_counters(monkeypatch):
    monkeypatch.setattr(monitor.os, "getpid", lambda: 1234)
    monkeypatch.setattr(monitor.time, "time", lambda: 100.0)
    samples = [{"at": "2026-07-17T19:53:00", "service_state": "ready"}]
    failures = []
    resume_events = []

    payload = monitor._live_report_payload(
        started_wall=70.0,
        target_duration_s=28800.0,
        samples=samples,
        failures=failures,
        resume_events=resume_events,
        resource_baseline={},
    )

    assert payload["running"] is True
    assert payload["monitor_pid"] == 1234
    assert payload["target_duration_s"] == 28800.0
    assert payload["duration_s"] == 30.0
    assert payload["sample_count"] == 1
    assert payload["failure_count"] == 0
    assert payload["resume_event_count"] == 0
    assert payload["last_sample_at"] == "2026-07-17T19:53:00"


def test_write_soak_report_retries_transient_replace_failure(tmp_path, monkeypatch):
    output = tmp_path / "soak.json"
    original_replace = Path.replace
    calls = {"count": 0}

    def flaky_replace(self, target):
        calls["count"] += 1
        if calls["count"] == 1:
            raise OSError(22, "Invalid argument")
        return original_replace(self, target)

    monkeypatch.setattr(Path, "replace", flaky_replace)
    monkeypatch.setattr(monitor.time, "sleep", lambda seconds: None)

    monitor._write_soak_report(output, {"ok": True, "sample_count": 1})

    assert calls["count"] == 2
    assert monitor.json.loads(output.read_text(encoding="utf-8"))["ok"] is True


def test_instance_lock_allows_only_one_monitor(tmp_path):
    lock = tmp_path / "standby.lock"
    fd = monitor._acquire_instance_lock(lock)
    assert isinstance(fd, int)
    try:
        assert monitor._acquire_instance_lock(lock) is None
    finally:
        monitor._release_instance_lock(lock, fd)

    fd2 = monitor._acquire_instance_lock(lock)
    assert isinstance(fd2, int)
    monitor._release_instance_lock(lock, fd2)


def test_run_finalizes_report_as_not_running(tmp_path, monkeypatch):
    monotonic_values = iter([0.0, 0.1, 1.2])
    monkeypatch.setattr(monitor.time, "monotonic", lambda: next(monotonic_values))

    def fake_get(path, timeout=4.0):
        if path == "/healthz":
            return True, {"ok": True}, 1.0
        if path == "/api/runtime/status":
            return True, {
                "service_state": "ready",
                "keepalive": {"running": True},
                "subsystems": {"api": {"state": "healthy"}, "voice": {"state": "healthy"}},
                "process_resources": {"available": False},
            }, 1.0
        if path == "/api/voice/diagnostics":
            return True, {"keepalive": {"running": True}}, 1.0
        if path == "/api/runtime/voice-latency":
            return True, {"voice_latency": {}}, 1.0
        if path == "/api/runtime/quality-scorecard":
            return True, {"quality_scorecard": {}}, 1.0
        raise AssertionError(path)

    monkeypatch.setattr(monitor, "_get", fake_get)

    output = tmp_path / "soak.json"
    report = monitor.run(duration_s=1.0, interval_s=30.0, output=output)
    saved = monitor.json.loads(output.read_text(encoding="utf-8"))

    assert report["running"] is False
    assert report["interrupted"] is False
    assert report["sample_count"] == 1
    assert saved["running"] is False
    assert saved["monitor_pid"] == monitor.os.getpid()
    assert saved["target_duration_s"] == 1.0


def test_run_finalizes_report_after_monitor_exception(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor.time, "monotonic", lambda: 0.0)

    def broken_get(path, timeout=4.0):
        raise RuntimeError("boom")

    monkeypatch.setattr(monitor, "_get", broken_get)

    output = tmp_path / "soak.json"
    report = monitor.run(duration_s=1.0, interval_s=30.0, output=output)
    saved = monitor.json.loads(output.read_text(encoding="utf-8"))

    assert report["ok"] is False
    assert report["running"] is False
    assert report["interrupted"] is True
    assert report["failures"][0]["reason"] == "monitor_exception"
    assert saved["running"] is False
    assert saved["interrupt_reason"].startswith("RuntimeError")
