"""Another computer (2026-11-15, 0.1.100): after one restart, every new server was killed
at 52-58 s for 「connection refused」 while it was still starting (a start there took 44-60 s
under load), three times in a row. And a freeze left nothing in the log to say why."""
from __future__ import annotations

import logging
import threading
import time

from app.runtime import stall_dump
from app.runtime.supervisor import HealthWatchdog


def _refused(w: HealthWatchdog, start: float, until: float) -> None:
    t = start
    while t <= until:
        w.record(ok=False, now=t, started_at=0.0, detail="URLError")     # launched at 0
        t += 3.5


def test_a_server_still_starting_is_not_killed():
    w = HealthWatchdog(startup_allowance_s=180.0)
    _refused(w, 0.0, 120.0)                    # never ready yet, 2 minutes in
    assert not w.should_restart(120.0, started_at=0.0)
    _refused(w, 120.0, 190.0)                  # never came up at all
    assert w.should_restart(190.0, started_at=0.0)


def test_a_server_that_was_up_and_then_refuses_is_restarted_as_before():
    w = HealthWatchdog(startup_allowance_s=180.0)
    w.record(ok=True, now=50.0, started_at=0.0)
    _refused(w, 60.0, 95.0)
    assert w.should_restart(95.0, started_at=0.0)


def test_a_frozen_event_loop_writes_down_every_threads_stack(monkeypatch, caplog):
    monkeypatch.setattr(stall_dump, "STALL_S", 0.2)
    monkeypatch.setattr(stall_dump, "CHECK_EVERY_S", 0.05)
    stall_dump._LAST_TICK["at"] = time.monotonic() - 10
    caplog.set_level(logging.ERROR, logger="app.runtime.stall")
    threading.Thread(target=stall_dump._watch, daemon=True).start()
    time.sleep(0.4)
    joined = "\n".join(r.getMessage() for r in caplog.records)
    assert "event loop has not run" in joined and "Thread" in joined
    assert joined.count("event loop has not run") == 1          # once per stall


def test_the_load_reading_and_stepping_back():
    from app.runtime import machine_load

    s = machine_load.snapshot()
    assert s["cores"] >= 1 and s.get("ram_total_gb", 1) > 0
    assert "cores" in machine_load.describe() and "process_mb" in s
    kernel32, me = machine_load._this_process()
    with machine_load.stepped_back():
        with machine_load.stepped_back():                       # nested (two recognitions at once)
            assert kernel32.GetPriorityClass(me) == 0x4000
        assert kernel32.GetPriorityClass(me) == 0x4000          # the outer one still runs
    assert kernel32.GetPriorityClass(me) == 0x20                # back to normal