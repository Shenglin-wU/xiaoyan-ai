"""Stopping a live run from its own console - at the computer or through Chrome Remote Desktop
(owner, 2026-12-07).

Chrome Remote Desktop's keys and mouse reach Windows as INJECTED input, which the owner-input
watch leaves out (小言's own input is injected too), so the console is how the owner stops a run
from afar:

* Ctrl+C / Ctrl+Break stop the run cooperatively; the answer window ends at once;
* closing the window (or logging off / shutting down) ends the process about 5 s later whatever
  it does: the handler stops the run and, right there, closes 小言's own work window and removes
  this run's test binding and secret;
* after the run, a console event is no longer the run's.

Windows' console is not touched: the handler's own function is called; the Facebook pages,
Windows and the model are stood in (the fill-only test's stand-ins). Made-up names only.
"""

from __future__ import annotations

import sys
import threading
import time

import pytest

from app.safety import action_authorization as aa
from tests.unit.test_page_creation_fill_only import _run, _secret_files_exist, harness, restored  # noqa: F401


@pytest.fixture(autouse=True)
def _no_real_console_handler(monkeypatch, harness):
    """The handler is registered with Windows only by a real run in a real console."""
    monkeypatch.setitem(harness._CONSOLE, "callback", object())
    yield
    harness._CONSOLE["target"] = None
    harness.ANSWER_STOP.clear()


def _target(harness):
    seen = {"stop": [], "emergency": []}
    harness.install_console_stop(lambda why: seen["stop"].append(why),
                                 lambda why: seen["emergency"].append(why))
    return seen


def test_ctrl_c_stops_the_run_and_leaves_the_clean_up_to_its_normal_end(harness):
    seen = _target(harness)
    assert harness.console_event(0) is True
    assert seen == {"stop": ["console:ctrl_c"], "emergency": []} and harness.ANSWER_STOP.is_set()


@pytest.mark.parametrize("event, why", [(2, "console_closed"), (5, "logoff"), (6, "shutdown")])
def test_closing_the_window_cleans_up_before_the_process_is_ended(harness, event, why):
    seen = _target(harness)
    assert harness.console_event(event) is True
    assert seen == {"stop": ["console:" + why], "emergency": [why]}


def test_a_slow_clean_up_never_holds_the_handler_past_the_grace(harness, monkeypatch):
    monkeypatch.setattr(harness, "CONSOLE_GRACE_S", 0.2)
    harness.install_console_stop(lambda why: None, lambda why: time.sleep(2))
    t0 = time.monotonic()
    harness.console_event(2)
    assert time.monotonic() - t0 < 1.0


def test_outside_a_run_a_console_event_is_not_the_runs(harness):
    harness._CONSOLE["target"] = None
    assert harness.console_event(0) is False and harness.console_event(2) is False
    assert harness.console_event(99) is False


class _SlowConsole:
    def isatty(self):
        return True

    def readline(self):
        time.sleep(30)
        return "YES\n"


def test_the_answer_window_ends_at_once_on_a_stop(harness, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", _SlowConsole())
    threading.Timer(0.3, harness.ANSWER_STOP.set).start()
    t0 = time.monotonic()
    assert harness.ask_in_console("q", 60) == (None, "stopped")
    assert time.monotonic() - t0 < 2.0


def test_closing_the_window_while_the_owner_is_asked_binds_nothing_and_cleans_up(harness, monkeypatch, tmp_path):
    code, rec, approval, desk, asked, state = _run(harness, monkeypatch, tmp_path, answers=(),
                                                   during_answer=lambda: harness.console_event(2))
    assert len(asked) == 1
    assert rec["console_stop"]["why"] == "console_closed"
    assert rec["stopped"] == "console:console_closed" or any(
        e.get("why") == "console:console_closed" for e in rec.get("events", []))
    assert rec["cleanup"]["cleaned"] is True and aa.confirmed("facebook") == [] and not _secret_files_exist()
    assert rec["verdict"]["passed"] is False and approval["state"] == "used"
    assert harness._CONSOLE["target"] is None                     # the run is over: no longer its
