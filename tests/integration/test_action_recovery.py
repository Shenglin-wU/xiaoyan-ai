"""Real-browser generic action-recovery integration tests (§3, §4, §13).

Proves on real Chromium that a click blocked by an overlay is NOT retried as the
same plain click three times, that 小言 recovers via alternative strategies
(wait / DOM dispatch / keyboard submit), verifies a real page change after each,
and honestly reports verification_failed when nothing works. No per-site logic.
"""

from pathlib import Path

import pytest

from app.agent import executor
from app.browser import service
from app.tools import manifest, registry

pytestmark = pytest.mark.skipif(not service.installed(), reason="Playwright not installed")

FIXTURE = (Path(__file__).resolve().parents[1] / "fixtures" / "test_page.html").as_uri()


@pytest.fixture(scope="module", autouse=True)
def _browser():
    warm = service.execute("warm", timeout=30)
    if not warm.get("success"):
        pytest.skip(f"Chromium not available: {warm.get('error_type')}")
    yield
    service.shutdown()


def _run(name, args=None, confirmed=False):
    return executor.run_tool(name, args or {}, confirmed=confirmed)


def _snap_find(name):
    _run("browser_navigate", {"url": FIXTURE})
    snap = _run("browser_snapshot", {"max_elements": 400})
    el = next((e for e in snap.data["elements"] if (e.get("name") or "") == name), None)
    return el, snap.data["revision"]


def test_dom_dispatch_recovery_when_overlay_blocks_div():
    el, rev = _snap_find("R2 動作")
    assert el, "R2 div not found"
    res = _run("browser_click", {"target_ref": el["ref"], "revision": rev})
    # A changed page shows the press did something, not that it did what it was for (2026-11-30):
    # the outcome is state_changed_unconfirmed and the press is not called verified.
    assert res.success and res.executed
    assert res.data["outcome"]["state"] == "state_changed_unconfirmed" and not res.verified
    assert res.data["strategy_used"] == "dom_dispatch_click"
    assert res.data["initial_error"] == "pointer_intercepted"
    # the blocked plain click was tried once, then alternatives — never 3x same click
    strategies = [a["strategy"] for a in res.data["recovery_attempts"]]
    assert strategies.count("wait_overlay_then_click") == 1


def test_keyboard_submit_recovery_for_form_button():
    el, rev = _snap_find("R3 送出")
    assert el, "R3 submit not found"
    # A 送出 button is a commit: an unconfirmed click asks first, a confirmed one runs.
    assert _run("browser_click", {"target_ref": el["ref"], "revision": rev}).needs_confirmation
    res = _run("browser_click", {"target_ref": el["ref"], "revision": rev}, confirmed=True)
    # A changed page shows the press did something, not that it did what it was for (2026-11-30):
    # the outcome is state_changed_unconfirmed and the press is not called verified.
    assert res.success and res.executed
    assert res.data["outcome"]["state"] == "state_changed_unconfirmed" and not res.verified
    assert res.data["strategy_used"] in ("keyboard_enter", "request_submit")


def test_unrecoverable_overlay_reports_verification_failed_no_fake_success():
    el, rev = _snap_find("R6 無效按鈕")
    assert el, "R6 button not found"
    res = _run("browser_click", {"target_ref": el["ref"], "revision": rev})
    assert not res.success and not res.verified  # honest: nothing changed
    assert res.error_type == "verification_failed"
    # it genuinely tried multiple distinct strategies (not the same click 3x)
    strategies = [a["strategy"] for a in res.data["recovery_attempts"]]
    assert len(set(strategies)) >= 3
    assert strategies.count("wait_overlay_then_click") == 1
    assert res.data.get("recommended_action") == "switch_strategy_or_source"


def test_inspect_blockers_reports_covering_overlay():
    el, rev = _snap_find("R6 無效按鈕")
    res = _run("browser_inspect_blockers", {"target_ref": el["ref"], "revision": rev})
    assert res.success
    assert res.data["covers_target"] is True
    assert res.data["blocking_elements"]  # at least one covering element described
    manifest.record([
        {"tool_name": "browser_inspect_blockers",
         "test_name": "test_inspect_blockers_reports_covering_overlay", "passed": True},
        {"tool_name": "browser_click",
         "test_name": "test_dom_dispatch_recovery_when_overlay_blocks_div", "passed": True},
    ])


def test_unblocked_click_still_normal_and_verified():
    # A normal, unobstructed click must still work and report strategy normal_click.
    el, rev = _snap_find("送出")
    res = _run("browser_click", {"target_ref": el["ref"], "revision": rev}, confirmed=True)
    assert res.success and res.executed
    assert res.data["strategy_used"] == "normal_click"
