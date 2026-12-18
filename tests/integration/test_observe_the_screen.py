"""browser_observe_visual worked and the model was never allowed to use it.

It is 小言's 「look at what is on screen」 -- the thing that lets it operate a normal
browser with no debugging port, which is the whole normal-browser story. It passed
every contract field except evidence: nothing had ever run it, so the manifest was
empty for it and the exposure gate kept it hidden. Same for browser_click_visual_target.

It used to run against whatever browser window the owner had in front, brought forward
with desktop_bring_to_front. Since P0f (2026-12-02) the desktop tools never bring a browser
forward, and the owner's windows are never a test's: the page is now a local page in a
browser window of the test's own (tests/integration/isolated_live_window - a fresh profile,
ownership proven by process, brought forward through the browser route, closed only after
its ownership is proven again). Read-only: it takes a screenshot and reads the
accessibility tree. Nothing is clicked here.

Runs only with XIAOYAN_LIVE_WEB=1. Looking with a vision model sends the screenshot to an
outside AI service: that needs XIAOYAN_LIVE_VISION=1 as well, and the real key store is used
only then.
"""

from __future__ import annotations

import time

import pytest

from app.agent import executor
from app.browser import runtime_router
from app.desktop import service as desktop_service
from app.tools import manifest
from tests.integration import isolated_live_window as own

pytestmark = [pytest.mark.skipif(not desktop_service.capability_ok(), reason="needs the Windows desktop"),
              pytest.mark.skipif(not own.live_allowed(),
                                 reason="a live run on the desktop: set XIAOYAN_LIVE_WEB=1 after the owner agreed")]

PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>observe-test</title></head>
<body style="font:18px sans-serif;margin:40px">
<h1>觀察測試頁</h1><p>這是本機測試頁，沒有任何帳號。</p>
<a href="#one">第一個連結</a> <a href="#two">第二個連結</a>
<p><button type="button">一個按鈕</button> <button type="button">另一個按鈕</button></p>
</body></html>"""


def _run(name, args=None):
    return executor.run_tool(name, args or {}, confirmed=False)


@pytest.fixture(scope="module", autouse=True)
def _the_real_browser_runtime():
    """Drive the normal-browser path, which is the only one this tool lives on.

    tests/conftest pins XIAOYAN_BROWSER_RUNTIME=isolated so the suite never touches
    the user's browser. That is right for every other test and wrong for this one:
    the bundled worker has no observe_visual at all, so the whole file was checking
    that an unrelated backend does not implement it.
    """
    import os

    from app.security import keystore

    previous = os.environ.get("XIAOYAN_BROWSER_RUNTIME")
    os.environ["XIAOYAN_BROWSER_RUNTIME"] = "existing_uia"
    # The real key store only when looking with a vision model was agreed to: the test
    # folder's key store has no key, so without it the page is read by accessibility only.
    previous_fernet = os.environ.pop("XIAOYAN_FORCE_FERNET", None) if own.vision_allowed() else None
    keystore.reset_backend()
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("XIAOYAN_BROWSER_RUNTIME", None)
        else:
            os.environ["XIAOYAN_BROWSER_RUNTIME"] = previous
        if previous_fernet is not None:
            os.environ["XIAOYAN_FORCE_FERNET"] = previous_fernet
        keystore.reset_backend()


@pytest.fixture(scope="module")
def a_browser_in_front():
    """A local page in a browser window of the test's own, brought forward through the
    browser route. Never the owner's window, never a desktop tool."""
    page = own.LocalPage(PAGE).start()
    try:
        with own.isolated_window(page, name="observe") as window:
            front = own.bring_forward()
            if not front.get("success"):
                pytest.skip(f"the test's own window did not come to the front: {front.get('error_type')}")
            time.sleep(1.0)
            yield {"window_handle": window.handle}
    finally:
        page.stop()


def test_it_reads_the_page_that_is_actually_on_screen(a_browser_in_front):
    """A real observation, not an empty one reported as success.

    The distinction matters here more than anywhere: an empty result that says
    success is indistinguishable from a page with nothing on it, and it is what
    would send the agent off to do something else instead of looking again.
    """
    result = runtime_router.execute(
        "observe_visual", {"goal": "找出頁面上可以點的連結或按鈕"}, timeout=90)
    assert result.get("success"), result.get("error_message")

    source = result.get("source")
    assert source in ("uia", "vision", "extension"), source

    if source == "vision":
        targets = result.get("clickable_targets") or []
        assert targets, "vision returned no targets at all"
        assert any(str(t.get("label") or "").strip() for t in targets)
    else:
        groups = result.get("groups") or {}
        found = sum(len(v) for v in groups.values() if isinstance(v, list))
        assert found > 0, f"nothing observed on a real page: {result}"
        assert int(result.get("relevant_elements_count") or 0) > 0


def test_the_observation_carries_a_revision_so_a_stale_click_is_caught(a_browser_in_front):
    """Every observation is numbered.

    A target picked out of an old screen is the classic way an agent clicks the
    wrong thing after the page has moved on, so acting on a stale revision has to
    be refusable rather than merely unlikely.
    """
    first = runtime_router.execute("observe_visual", {"goal": "任何可以點的東西"}, timeout=90)
    assert first.get("success")
    revision = int(first.get("revision") or 0)
    assert revision > 0

    second = runtime_router.execute("observe_visual", {"goal": "任何可以點的東西"}, timeout=90)
    assert int(second.get("revision") or 0) >= revision


def test_clicking_a_target_that_was_never_observed_is_refused(a_browser_in_front):
    """The refusal path of the click tool, which is safe to exercise for real."""
    runtime_router.execute("observe_visual", {"goal": "任何可以點的東西"}, timeout=90)
    result = runtime_router.execute(
        "click_visual_target", {"target_id": "no-such-target-xiaoyan"}, timeout=30)
    assert not result.get("success")
    assert result.get("error_type"), result


def test_clicking_against_a_stale_revision_is_refused(a_browser_in_front):
    observed = runtime_router.execute("observe_visual", {"goal": "任何可以點的東西"},
                                      timeout=90)
    stale = int(observed.get("revision") or 1) - 1
    targets = observed.get("clickable_targets") or []
    target_id = (targets[0].get("id") if targets else "t1")
    result = runtime_router.execute(
        "click_visual_target", {"target_id": target_id, "revision": stale}, timeout=30)
    assert not result.get("success")


def test_record_the_manifest(a_browser_in_front):
    observed = _run("browser_observe_visual", {"goal": "找出可以點的東西"})
    assert observed.success, observed.error_message
    refused = runtime_router.execute(
        "click_visual_target", {"target_id": "no-such-target-xiaoyan"}, timeout=30)
    assert not refused.get("success"), "clicking an unobserved target must be refused"

    # Only observe is recorded. What was proven for the click tool is that it refuses
    # a target nobody observed -- which is worth having, and is not evidence that a
    # click works. Recording it would make the exposure gate say 「proven」 about a
    # success path nothing has run.
    manifest.record([{"tool_name": "browser_observe_visual",
                      "test_name": "test_record_the_manifest", "passed": True}])
