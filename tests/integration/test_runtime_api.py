"""Phase 1 runtime API via the real ASGI app (TestClient): healthz + service
status + pause/resume. Pause gates NEW tasks but must never disable the interrupt
channel (regression-checked alongside)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app import RELEASE_VERSION, __version__
from app.main import create_app
from app.runtime import lifecycle

client = TestClient(create_app())


def test_healthz_reports_service_ok():
    r = client.get("/healthz").json()
    assert r["ok"] is True and "service_ok" in r
    assert r["version"] == __version__
    assert r["release_version"] == RELEASE_VERSION


def test_runtime_status_shape_and_honest_session():
    s = client.get("/api/runtime/status").json()
    assert s["ok"] is True
    assert s["version"] == __version__
    assert s["release_version"] == RELEASE_VERSION
    assert "service_state" in s and "subsystems" in s and "session" in s
    assert "keepalive" in s
    assert s["process_resources"]["available"] is True
    assert s["process_resources"]["pid"] > 0
    assert s["process_resources"]["python_thread_count"] > 0
    assert "supervisor" in s and isinstance(s["supervisor"], dict)
    assert {"running", "last_tick_age_s", "last_success_age_s", "last_error", "tick_count"} <= set(s["keepalive"])
    # desktop_available must equal the honest session probe (no pretending)
    assert s["desktop_available"] == s["session"]["interactive"]


def test_pause_resume_gates_new_tasks_only():
    lifecycle.set_state(lifecycle.READY)  # clean baseline (global singleton)
    lifecycle.resume()
    p = client.post("/api/runtime/pause").json()
    assert p["accepting_new_tasks"] is False
    assert lifecycle.accepts_new_task() is False
    r = client.post("/api/runtime/resume").json()
    assert r["accepting_new_tasks"] is True
    assert lifecycle.accepts_new_task() is True


def test_interrupt_channel_still_works_while_paused():
    # Regression: pausing the service must NOT block stopping a running task (§三).
    from app.agent import cancellation, interrupt_controller

    lifecycle.pause()
    try:
        cid = "paused-interrupt-1"
        cancellation.start(cid)
        r = interrupt_controller.handle(cid, "停")
        assert r["handled"] and cancellation.is_cancelled(cid) is True
    finally:
        lifecycle.resume()
