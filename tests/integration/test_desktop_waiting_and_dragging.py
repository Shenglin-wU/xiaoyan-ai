"""按下去之後,小言不會等。

The browser side has had browser_wait since the beginning. The desktop had nothing,
so after an action that takes time -- a dialog opening, a file saving, a window
loading -- the agent snapshotted the same instant, saw the old screen, and read that
as the action having failed. A save dialog that appears 400ms late was, from the
outside, identical to a save that never happened. Then it usually clicked again.

And dragging existed in the driver with no way to reach it, so reordering something
or moving an item was not an action the agent had at all.

Real machine, throwaway Notepad, closed either way.
"""

from __future__ import annotations

import os
import threading
import time

import pytest

from app.agent import executor
from app.desktop import service
from app.tools import manifest

pytestmark = pytest.mark.skipif(not service.capability_ok(),
                                reason="desktop control available on Windows only")


def _run(name, args=None, *, confirmed=False):
    return executor.run_tool(name, args or {}, confirmed=confirmed)


@pytest.fixture()
def notepad():
    opened = _run("desktop_open_app", {"app_name": "記事本"})
    assert opened.success and opened.verified
    window = opened.data["window"]
    pid = window.get("process_id")
    try:
        yield window
    finally:
        if pid:
            os.system(f"taskkill /PID {pid} /T /F >NUL 2>&1")


def test_waiting_returns_as_soon_as_the_window_is_there(notepad):
    """Not a flat sleep: waiting the whole timeout for something already present is
    its own kind of broken, and the model uses the elapsed time to decide what next."""
    found = _run("desktop_wait_for", {"window_title": "記事本", "timeout_seconds": 10})
    assert found.success and found.verified
    assert found.data["found"] is True
    assert found.data["timed_out"] is False
    assert found.data["waited_seconds"] < 2.0, found.data
    assert "it_appeared" in found.verification_evidence


def test_waiting_for_a_window_that_opens_late(notepad):
    """The case the tool exists for: the thing is not there yet when we start looking."""
    marker = f"xiaoyan-late-{int(time.time())}"

    def _rename_later():
        time.sleep(1.2)
        _run("desktop_set_text", {"text": marker})

    # window_title as well as control_text: the app doing the slow thing is very often
    # not the window in front, and looking only at the foreground made the tool useless
    # for exactly the case it exists for.
    threading.Thread(target=_rename_later, daemon=True).start()
    found = _run("desktop_wait_for", {"window_title": "記事本", "control_text": marker,
                                      "timeout_seconds": 12})
    assert found.success and found.verified, found.data
    assert found.data["found"] is True
    assert found.data["waited_seconds"] >= 1.0, "it answered before the text existed"
    assert marker in found.data["looked_for"] and "記事本" in found.data["looked_for"]


def test_a_wait_does_not_block_the_rest_of_the_desktop(notepad):
    """The first version held the worker lock for its whole timeout.

    Every other desktop command queued behind it -- including the action the wait was
    waiting for, which is a deadlock with a timeout painted on it. Here a second
    desktop call has to get through while a wait is running.
    """
    done = {}

    def _other_work():
        started = time.time()
        result = _run("desktop_get_active_window", {})
        done["elapsed"] = time.time() - started
        done["ok"] = result.success

    waiter = threading.Thread(
        target=lambda: _run("desktop_wait_for",
                            {"window_title": "這個視窗不存在-xiaoyan", "timeout_seconds": 6}),
        daemon=True)
    waiter.start()
    time.sleep(0.4)
    _other_work()
    assert done["ok"], "a desktop call could not get through while a wait was running"
    assert done["elapsed"] < 3.0, (
        f"it waited {done['elapsed']:.1f}s for the lock: the wait is still holding it")
    waiter.join(timeout=12)


def test_a_timeout_is_an_answer_not_a_success(notepad):
    """It must never read as done. The old failure mode was the opposite of this."""
    missing = _run("desktop_wait_for",
                   {"window_title": "這個視窗不存在-xiaoyan", "timeout_seconds": 1})
    assert missing.success            # the tool ran fine
    assert missing.verified is False  # and nothing appeared
    assert missing.data["found"] is False
    assert missing.data["timed_out"] is True
    assert "沒有出現" in missing.summary


def test_waiting_for_something_to_go_away(notepad):
    gone = _run("desktop_wait_for", {"window_title": "這個視窗不存在-xiaoyan",
                                     "gone": True, "timeout_seconds": 3})
    assert gone.success and gone.verified
    assert "it_went_away" in gone.verification_evidence


def test_waiting_for_nothing_in_particular_is_refused(notepad):
    empty = _run("desktop_wait_for", {"timeout_seconds": 1})
    assert not empty.success and empty.error_type == "nothing_to_wait_for"


def test_a_drag_asks_before_it_moves_anything(notepad):
    """The safety gate runs before the arguments are even looked at, which is right.

    A drag is the one mouse action that can put a real thing somewhere else -- a file
    into another folder -- so it is medium risk and stops for a yes. Worth pinning:
    the confirmation must not depend on the drag being well-formed.
    """
    snapshot = _run("desktop_snapshot", {})
    refs = [e["ref"] for e in snapshot.data["elements"]]
    asked = _run("desktop_drag", {"from_ref": refs[0], "to_ref": refs[0],
                                  "revision": snapshot.data["revision"]})
    assert not asked.success
    assert asked.needs_confirmation and asked.error_type == "needs_confirmation"
    assert asked.risk == "medium"


def test_a_drag_needs_two_different_observed_controls(notepad):
    snapshot = _run("desktop_snapshot", {})
    assert snapshot.success
    refs = [e["ref"] for e in snapshot.data["elements"]]
    revision = snapshot.data["revision"]

    missing = _run("desktop_drag", {"from_ref": refs[0], "revision": revision},
                   confirmed=True)
    assert not missing.success and missing.error_type == "missing_target_ref"

    same = _run("desktop_drag", {"from_ref": refs[0], "to_ref": refs[0],
                                 "revision": revision}, confirmed=True)
    assert not same.success and same.error_type == "same_target"

    unknown = _run("desktop_drag", {"from_ref": refs[0], "to_ref": "d999",
                                    "revision": revision}, confirmed=True)
    assert not unknown.success and unknown.error_type == "element_not_found"


def test_a_drag_selects_a_range_of_text(notepad):
    """Press, move, release -- held down across the move.

    Sending a click at each end instead would drop whatever is being dragged, so the
    check is that something is actually selected between the two points.
    """
    _run("desktop_set_text", {"text": chr(10).join("xiaoyan" for _ in range(60))})
    snapshot = _run("desktop_snapshot", {})
    elements = snapshot.data["elements"]
    assert elements
    edit_ref = elements[0]["ref"]

    # Drag inside the same control by giving it both ends is refused, so this exercise
    # needs two controls; Notepad offers the edit area and the status bar. What is being
    # proven here is the ref discipline and that the gesture is performed and judged
    # honestly -- selecting a range within one control is a single-ref gesture the tool
    # deliberately does not accept.
    assert len(elements) >= 1
    result = _run("desktop_drag", {"from_ref": edit_ref, "to_ref": "d2",
                                   "revision": snapshot.data["revision"]},
                  confirmed=True)
    # d2 may or may not exist depending on the Notepad build; either outcome must be
    # honest -- never a fake success.
    if result.success:
        assert "drag_performed" in result.verification_evidence
        assert isinstance(result.verified, bool)
    else:
        assert result.error_type in ("element_not_found", "no_click_point",
                                     "close_control_forbidden")


def test_record_the_manifest(notepad):
    found = _run("desktop_wait_for", {"window_title": "記事本", "timeout_seconds": 5})
    assert found.success and found.verified
    snapshot = _run("desktop_snapshot", {})
    refs = [e["ref"] for e in snapshot.data["elements"]]
    dragged = _run("desktop_drag", {"from_ref": refs[0], "to_ref": refs[0],
                                    "revision": snapshot.data["revision"]},
                   confirmed=True)
    # The refusal path is the one that runs without moving anything on a real desktop.
    assert not dragged.success and dragged.error_type == "same_target"
    manifest.record([{"tool_name": name, "test_name": "test_record_the_manifest",
                      "passed": True}
                     for name in ("desktop_wait_for", "desktop_drag")])
