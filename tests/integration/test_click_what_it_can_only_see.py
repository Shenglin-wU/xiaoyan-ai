"""小言 clicks something it can only SEE, and the page confirms it was hit.

Web editors draw their controls on a canvas, where the accessibility tree has nothing
to offer. browser_click_visual_target is the path they depend on, and it stayed staged
because nothing had proven a successful click. The first proof showed the click DID
land -- the page said HIT -- while the tool reported no_effect: its verdict defaulted
to play_media and never compared the window title.

A local page draws one button on a <canvas>. Observation must come from vision. The
page retitles itself HIT-<tag> only when the drawn button is hit, MISS-<tag> anywhere
else.

Since P0f (2026-12-02) the page is served from 127.0.0.1 into a browser window of the test's
own (tests/integration/isolated_live_window: fresh profile, ownership proven by process,
brought forward through the browser route, closed only after its ownership is proven again).
It used to open in the owner's default browser through desktop_open_path, be found by its
title, be brought forward by desktop_bring_to_front, and at the end every tab of every Chrome
window whose name held the tag was closed - the owner's windows included.

Runs only with XIAOYAN_LIVE_WEB=1 AND XIAOYAN_LIVE_VISION=1: vision sends the screenshot to an
outside AI service.
"""

from __future__ import annotations

import os
import time
import uuid
from pathlib import Path

import pytest

from app.agent import executor
from app.desktop import service as desktop_service
from app.tools import manifest
from tests.integration import isolated_live_window as own

pytestmark = [pytest.mark.skipif(not desktop_service.capability_ok(), reason="needs the Windows desktop"),
              pytest.mark.skipif(not own.vision_allowed(),
                                 reason="a live run that sends a screenshot to an outside AI: set XIAOYAN_LIVE_WEB=1 "
                                        "and XIAOYAN_LIVE_VISION=1 after the owner agreed")]

ROOT = Path(__file__).resolve().parents[2]


def _run(name, args=None):
    return executor.run_tool(name, args or {}, confirmed=False)


def _title_of(handle: str) -> str:
    from app.desktop.drivers import windows_uia

    return str((windows_uia.window_info(int(handle)) or {}).get("title") or "")


@pytest.fixture()
def canvas_page():
    """The real browser runtime AND the real key store.

    conftest forces the file key store inside the temporary test folder, so a saved
    API key never leaks into unit tests -- which leaves vision with no key, and this
    test is about what vision can see. Both are put back afterwards.
    """
    from app.security import keystore

    previous = os.environ.get("XIAOYAN_BROWSER_RUNTIME")
    previous_fernet = os.environ.pop("XIAOYAN_FORCE_FERNET", None)
    keystore.reset_backend()
    os.environ["XIAOYAN_BROWSER_RUNTIME"] = "existing_uia"
    tag = uuid.uuid4().hex[:6]
    title = f"visual-click-{tag}"
    page = own.LocalPage(f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{title}</title>
<style>html,body{{margin:0;height:100%;background:#f4f1ea}}canvas{{display:block}}</style></head>
<body><canvas id="c"></canvas><script>
const c = document.getElementById("c"), g = c.getContext("2d");
c.width = innerWidth; c.height = innerHeight;
const b = {{x: c.width / 2 - 170, y: c.height / 2 - 60, w: 340, h: 120}};
g.fillStyle = "#1E6FE0"; g.fillRect(b.x, b.y, b.w, b.h);
g.fillStyle = "#fff"; g.font = "bold 44px sans-serif"; g.textAlign = "center";
g.fillText("開始轉換", c.width / 2, c.height / 2 + 16);
c.addEventListener("click", (e) => {{
  const hit = e.clientX >= b.x && e.clientX <= b.x + b.w && e.clientY >= b.y && e.clientY <= b.y + b.h;
  document.title = (hit ? "HIT-" : "MISS-") + "{tag}";
}});
</script></body></html>""").start()
    try:
        with own.isolated_window(page, name="canvas_click") as window:
            yield tag, title, window
    finally:
        page.stop()
        if previous is None:
            os.environ.pop("XIAOYAN_BROWSER_RUNTIME", None)
        else:
            os.environ["XIAOYAN_BROWSER_RUNTIME"] = previous
        if previous_fernet is not None:
            os.environ["XIAOYAN_FORCE_FERNET"] = previous_fernet
        keystore.reset_backend()


def test_a_button_drawn_on_a_canvas_is_found_by_sight_and_hit(canvas_page):
    from app.browser import runtime_router

    tag, title, window = canvas_page
    # The page is already in the test's own window; it comes forward through the browser route.
    front = own.bring_forward()
    if not front.get("success"):
        pytest.skip(f"the test's own window did not come to the front: {front.get('error_type')}")
    assert own.wait_for(lambda: title in _title_of(window.handle), 15), "the local page did not load"
    time.sleep(1.5)

    observed = runtime_router.execute(
        "observe_visual", {"goal": "找到畫面上寫著「開始轉換」的藍色按鈕"}, timeout=120)
    assert observed.get("source") == "vision", observed.get("source")
    target = next((t for t in observed.get("clickable_targets") or []
                   if "開始轉換" in str(t.get("label") or "")), None)
    assert target, observed.get("clickable_targets")

    clicked = _run("browser_click_visual_target",
                   {"target_id": target.get("id"), "revision": observed.get("revision"),
                    "goal": "按下開始轉換"})
    # The page's answer, read from the title of the test's own window (never looked for by title).
    assert own.wait_for(lambda: f"HIT-{tag}" in _title_of(window.handle), 6),         "the page did not register a hit on the drawn button"
    assert clicked.success and clicked.verified, (clicked.error_type, clicked.data)

    manifest.record([{"tool_name": "browser_click_visual_target",
                      "test_name": "test_a_button_drawn_on_a_canvas_is_found_by_sight_and_hit",
                      "passed": True}])
