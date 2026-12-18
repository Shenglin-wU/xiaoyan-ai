"""Phase 1 (Slice 4A) tests: lifecycle, heartbeat, supervisor backoff, service
manager, tray actions — the 24/7 background runtime. Pure logic only (no real
server spawn / GUI)."""

import pytest

from app.runtime import (heartbeat, lifecycle, service_manager, tray)
from app.runtime.supervisor import BackoffPolicy, HealthWatchdog


@pytest.fixture(autouse=True)
def _leave_the_service_ready():
    # lifecycle is process-global. The tray STOP test leaves it STOPPING, and a
    # paused or stopping state leaks into every later test that starts a task.
    yield
    lifecycle.resume()
    lifecycle.set_state(lifecycle.READY)


# --- lifecycle: pause gates NEW tasks but never the interrupt channel ---
def test_pause_blocks_new_tasks_then_resume():
    lifecycle.set_state(lifecycle.READY)
    lifecycle.resume()
    assert lifecycle.accepts_new_task() is True
    lifecycle.pause()
    assert lifecycle.is_paused() is True
    assert lifecycle.accepts_new_task() is False
    assert lifecycle.get_state() == lifecycle.PAUSED
    lifecycle.resume()
    assert lifecycle.accepts_new_task() is True
    assert lifecycle.get_state() == lifecycle.READY


def test_current_task_sets_busy():
    lifecycle.set_state(lifecycle.READY)
    lifecycle.resume()
    lifecycle.set_current_task("t-1")
    assert lifecycle.get_state() == lifecycle.BUSY
    lifecycle.set_current_task(None)
    assert lifecycle.get_state() == lifecycle.READY


# --- heartbeat aggregation: stale subsystem is not "healthy" ---
def test_heartbeat_core_health_and_stale():
    heartbeat.init()
    heartbeat.beat("api", healthy=True)
    heartbeat.beat("agent_loop", healthy=True)
    agg = heartbeat.aggregate(ttl=60)
    assert agg["ok"] is True
    # a subsystem with no beat is unknown / not healthy
    sub = {s["name"]: s for s in agg["subsystems"]}
    assert sub["mobile_gateway"]["healthy"] is False
    # a beat older than the TTL is reported stale, not healthy
    agg2 = heartbeat.aggregate(ttl=-1)
    assert agg2["ok"] is False
    sub2 = {s["name"]: s for s in agg2["subsystems"]}
    assert sub2["api"]["state"] == "stale"


def test_health_probe_refreshes_agent_loop_when_ready():
    from app.main import _refresh_agent_loop_health_if_ready

    heartbeat.init()
    heartbeat.beat("api", healthy=True)
    lifecycle.set_state(lifecycle.READY)
    lifecycle.resume()
    assert heartbeat.aggregate(ttl=60)["ok"] is False
    _refresh_agent_loop_health_if_ready()
    assert heartbeat.aggregate(ttl=60)["ok"] is True


def test_health_probe_does_not_mark_agent_loop_ready_when_paused():
    from app.main import _refresh_agent_loop_health_if_ready

    heartbeat.init()
    heartbeat.beat("api", healthy=True)
    lifecycle.set_state(lifecycle.READY)
    lifecycle.resume()
    lifecycle.pause()
    _refresh_agent_loop_health_if_ready()
    assert heartbeat.aggregate(ttl=60)["ok"] is False
    lifecycle.resume()


# --- supervisor backoff: exponential, resets on stable run, caps crash loops ---
def test_backoff_grows_and_resets():
    p = BackoffPolicy(base_s=2, factor=2, max_s=60, stable_run_s=30)
    p.consecutive = 1
    assert p.delay() == 2
    p.consecutive = 3
    assert p.delay() == 8
    p.consecutive = 100
    assert p.delay() == 60                 # capped
    # a stable run resets the consecutive counter
    p.record_exit(ran_for_s=45, now=100.0)
    assert p.consecutive == 0


def test_backoff_detects_crash_loop():
    p = BackoffPolicy(max_restarts_in_window=3, window_s=120)
    for i in range(4):
        p.record_exit(ran_for_s=1, now=100.0 + i)   # all short-lived crashes
    assert p.crash_looping() is True


def test_backoff_window_forgets_old_restarts():
    p = BackoffPolicy(max_restarts_in_window=3, window_s=10)
    p.record_exit(ran_for_s=1, now=0.0)
    p.record_exit(ran_for_s=1, now=100.0)           # far outside the window
    assert p.crash_looping() is False


def test_health_watchdog_ignores_failures_during_startup_grace():
    watchdog = HealthWatchdog(startup_grace_s=20, probe_interval_s=2, failure_threshold=3)
    for now in (1.0, 3.0, 19.0):
        watchdog.record(ok=False, now=now, started_at=0.0, detail="refused")
    assert watchdog.consecutive_failures == 0
    assert watchdog.should_restart() is False


def test_health_watchdog_restarts_after_bounded_consecutive_failures():
    watchdog = HealthWatchdog(
        startup_grace_s=5,
        probe_interval_s=2,
        failure_threshold=3,
        minimum_outage_s=4,
    )
    for now in (6.0, 8.0, 10.0):
        watchdog.record(ok=False, now=now, started_at=0.0, detail="timeout")
    assert watchdog.consecutive_failures == 3
    assert watchdog.should_restart(now=10.0) is True


def test_health_watchdog_does_not_restart_during_short_slow_laptop_stall():
    watchdog = HealthWatchdog(
        startup_grace_s=0,
        probe_interval_s=2,
        failure_threshold=3,
        minimum_outage_s=30,
    )
    for now in (1.0, 3.0, 5.0, 9.0):
        watchdog.record(ok=False, now=now, started_at=0.0, detail="timeout")

    assert watchdog.consecutive_failures == 4
    assert watchdog.should_restart(now=9.0) is False

    watchdog.record(ok=True, now=10.0, started_at=0.0, detail="ok")
    assert watchdog.unhealthy_since == 0.0
    assert watchdog.should_restart(now=40.0) is False


def test_health_watchdog_recovers_after_one_success():
    watchdog = HealthWatchdog(startup_grace_s=0, failure_threshold=3)
    watchdog.record(ok=False, now=1.0, started_at=0.0)
    watchdog.record(ok=False, now=2.0, started_at=0.0)
    watchdog.record(ok=True, now=3.0, started_at=0.0)
    assert watchdog.ready_observed is True
    assert watchdog.consecutive_failures == 0
    assert watchdog.should_restart() is False


# --- service manager: single-instance + state file + autostart command shape ---
def test_acquire_lock_single_instance(monkeypatch, tmp_path):
    monkeypatch.setattr(service_manager, "PID_FILE", tmp_path / "supervisor.pid")
    service_manager.release_lock()
    a = service_manager.acquire_lock(pid=999999990)   # a pid that isn't alive
    assert a["acquired"] is True
    service_manager.release_lock()


def test_acquire_lock_rejects_existing_live_holder(monkeypatch, tmp_path):
    monkeypatch.setattr(service_manager, "PID_FILE", tmp_path / "supervisor.pid")
    service_manager.release_lock()
    monkeypatch.setattr(service_manager, "_pid_alive", lambda pid: pid == 111)
    service_manager.PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    service_manager.PID_FILE.write_text("111", encoding="utf-8")

    r = service_manager.acquire_lock(pid=222)

    assert r == {"acquired": False, "holder_pid": 111}
    assert service_manager.PID_FILE.read_text(encoding="utf-8") == "111"
    service_manager.PID_FILE.unlink(missing_ok=True)


def test_state_file_roundtrip(monkeypatch, tmp_path):
    monkeypatch.setattr(service_manager, "STATE_FILE", tmp_path / "service_state.json")
    service_manager.write_state({"state": "ready", "restart_count": 2})
    st = service_manager.read_state()
    assert st["state"] == "ready" and st["restart_count"] == 2 and "updated_at" in st


def test_server_restart_request_roundtrip(monkeypatch, tmp_path):
    request_file = tmp_path / "restart_request.json"
    monkeypatch.setattr(service_manager, "RESTART_REQUEST_FILE", request_file)

    assert service_manager.request_server_restart("version_mismatch:0.0.68->0.0.85") is True
    request = service_manager.consume_server_restart_request()

    assert request["reason"] == "version_mismatch:0.0.68->0.0.85"
    assert "requested_at" in request
    assert not request_file.exists()
    assert service_manager.consume_server_restart_request() == {}


def test_autostart_command_is_user_level_no_admin():
    args = service_manager.build_schtasks_create_args("XiaoyanTest")
    assert args[0] == "schtasks" and "/create" in args
    assert "onlogon" in args                 # per-logon, not a privileged service
    assert "limited" in args                 # /rl limited == no admin
    assert "/delay" in args and "0000:10" in args
    # The task must survive a missing/unfinished first-run Python environment.
    tr = args[args.index("/tr") + 1]
    # The launcher, run by a windowless Python - never a script host or PowerShell.
    assert "pythonw.exe" in tr.lower() and "XiaoyanLauncher.pyw" in tr
    assert "wscript" not in tr.lower() and "powershell" not in tr.lower()
    assert tr.startswith('"')                # the program is quoted (Task XML splits it off)


def test_autostart_query_uses_no_window_on_windows(monkeypatch):
    calls = {}
    monkeypatch.setattr(service_manager.sys, "platform", "win32")
    monkeypatch.setattr(service_manager, "_NO_WINDOW", 0x08000000)
    monkeypatch.setattr(service_manager.subprocess, "run",
                        lambda args, **kwargs: calls.update(args=args, kwargs=kwargs)
                        or type("R", (), {"returncode": 0})())

    assert service_manager.is_autostart_enabled() is True
    assert calls["args"][:2] == ["schtasks", "/query"]
    assert calls["kwargs"]["creationflags"] == 0x08000000


def test_autostart_query_accepts_startup_shortcut_fallback(monkeypatch, tmp_path):
    shortcut = tmp_path / "Xiaoyan AI.lnk"
    shortcut.write_bytes(b"shortcut")
    monkeypatch.setattr(service_manager.sys, "platform", "win32")
    monkeypatch.setattr(service_manager, "windows_startup_shortcut_path", lambda: shortcut)
    monkeypatch.setattr(
        service_manager.subprocess,
        "run",
        lambda *args, **kwargs: type("R", (), {"returncode": 1})(),
    )
    assert service_manager.is_autostart_enabled() is True


def test_autostart_goes_through_the_launcher_module_not_powershell(monkeypatch):
    calls = []
    monkeypatch.setattr(service_manager.sys, "platform", "win32")
    monkeypatch.setattr(service_manager.autostart, "install", lambda root: calls.append(root) or "task_scheduler")
    monkeypatch.setattr(service_manager.autostart, "remove", lambda: calls.append("removed") or True)
    monkeypatch.setattr(service_manager.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("no process may be started for autostart")))
    assert service_manager.install_autostart() == {"ok": True, "method": "task_scheduler",
                                                   "detail": "task_scheduler"}
    assert service_manager.uninstall_autostart() == {"ok": True}
    assert calls == [service_manager.paths.PROJECT_ROOT, "removed"]


# --- tray actions: pure dispatch (no GUI needed) ---
def test_tray_pause_resume_status_actions(monkeypatch):
    # The tray runs in the supervisor process; pause/resume go to the server over
    # HTTP (see test_a_paused_scheduler_runs_nothing). Here the server is the
    # in-process lifecycle, reached through the tray's one HTTP helper.
    monkeypatch.setattr(tray, "_server_post", lambda path: (
        lifecycle.pause() if path.endswith("/pause") else lifecycle.resume()) | {"ok": True})
    lifecycle.set_state(lifecycle.READY)
    lifecycle.resume()
    assert tray.handle_action(tray.PAUSE)["state"] == lifecycle.PAUSED
    assert tray.handle_action(tray.RESUME)["state"] == lifecycle.READY
    s = tray.handle_action(tray.STATUS)
    assert "service_state" in s and "ok" in s


def test_tray_stop_calls_callback():
    called = {"v": False}
    r = tray.handle_action(tray.STOP, stop_cb=lambda: called.__setitem__("v", True))
    assert r["stopping"] is True and called["v"] is True


def test_supervisor_run_bounded_does_not_spawn(monkeypatch, tmp_path):
    # max_cycles=0 exercises lock + state without launching a real server.
    from app.runtime import supervisor

    monkeypatch.setattr(service_manager, "PID_FILE", tmp_path / "supervisor.pid")
    monkeypatch.setattr(service_manager, "STATE_FILE", tmp_path / "service_state.json")
    service_manager.release_lock()
    rc = supervisor.run(max_cycles=0)
    assert rc == 0
    assert service_manager.read_pid() is None  # lock released


def test_supervisor_popen_no_window_on_windows(monkeypatch):
    from app.runtime import supervisor

    monkeypatch.setattr(supervisor.sys, "platform", "win32")
    monkeypatch.setattr(supervisor, "_NO_WINDOW", 0x08000000)
    assert supervisor._popen_no_window_kwargs()["creationflags"] == 0x08000000


def test_supervisor_uses_console_python_for_uvicorn_when_started_with_pythonw(monkeypatch):
    from app.runtime import supervisor

    monkeypatch.setattr(supervisor.sys, "platform", "win32")
    monkeypatch.setattr(supervisor.sys, "executable", r"C:\env\Scripts\pythonw.exe")
    monkeypatch.setattr(supervisor.os.path, "isfile", lambda path: path.endswith("python.exe"))

    assert supervisor._server_cmd()[0] == r"C:\env\Scripts\python.exe"


def test_supervisor_preserves_crash_loop_error_state(monkeypatch):
    from app.runtime import supervisor

    states = []

    class _DeadProcess:
        returncode = 1

        def poll(self):
            return 1

    monkeypatch.setattr(supervisor.service_manager, "acquire_lock",
                        lambda: {"acquired": True, "holder_pid": None})
    monkeypatch.setattr(supervisor.service_manager, "release_lock", lambda: None)
    monkeypatch.setattr(supervisor, "_write_state",
                        lambda state, policy, last_error="": states.append((state, last_error)))
    monkeypatch.setattr(supervisor.subprocess, "Popen", lambda *args, **kwargs: _DeadProcess())
    monkeypatch.setattr(supervisor.time, "sleep", lambda _seconds: None)

    assert supervisor.run(max_cycles=10) == 4
    assert states[-1] == ("error", "crash_loop")


def test_control_taskkill_no_window(monkeypatch):
    from app.runtime import control

    calls = {}
    class _FakePidFile:
        def unlink(self, **kwargs):
            calls["unlink"] = kwargs

    monkeypatch.setattr(control.sys, "platform", "win32")
    monkeypatch.setattr(control.service_manager, "read_pid", lambda: 1234)
    monkeypatch.setattr(control.service_manager, "is_running", lambda: True)
    monkeypatch.setattr(control.service_manager, "PID_FILE", _FakePidFile())
    monkeypatch.setattr(control.subprocess, "run",
                        lambda args, **kwargs: calls.update(args=args, kwargs=kwargs))

    assert control.stop() == 0
    assert calls["args"][:2] == ["taskkill", "/PID"]
    assert calls["kwargs"]["creationflags"] == 0x08000000
    assert calls["kwargs"]["encoding"] == "mbcs"
    assert calls["kwargs"]["errors"] == "replace"


def test_a_slow_api_is_given_longer_than_a_dead_one():
    """Another computer (2026-11-03): local Whisper starved the API just past 30 s three
    times in an hour; each probe CONNECTED and timed out, and each time the API was
    killed. A slow reply waits slow_outage_s; a refused connection still restarts soon."""
    slow = HealthWatchdog(startup_grace_s=0, probe_interval_s=2, failure_threshold=3,
                          minimum_outage_s=30, slow_outage_s=120)
    for now in range(1, 62, 2):
        slow.record(ok=False, now=float(now), started_at=0.0, detail="TimeoutError")
    assert slow.should_restart(now=61.0) is False
    for now in range(63, 124, 2):
        slow.record(ok=False, now=float(now), started_at=0.0, detail="TimeoutError")
    assert slow.should_restart(now=123.0) is True

    dead = HealthWatchdog(startup_grace_s=0, probe_interval_s=2, failure_threshold=3,
                          minimum_outage_s=30, slow_outage_s=120)
    for now in range(1, 34, 2):
        dead.record(ok=False, now=float(now), started_at=0.0,
                    detail="TimeoutError" if now < 10 else "URLError")
    assert dead.should_restart(now=33.0) is True


def test_whisper_leaves_a_core_for_the_rest_of_the_computer():
    from app.orb.voice_native import whisper_threads

    assert [whisper_threads(n) for n in (1, 2, 4, 8, 16)] == [1, 1, 3, 4, 4]
