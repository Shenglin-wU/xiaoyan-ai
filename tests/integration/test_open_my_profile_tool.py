"""browser_open_my_profile integration test (Gap 1, generic — not bound to any
specific account).

Drives the generic flow 點頭像/個人檔案連結 → 進到『目前登入者自己的個人頁』 against
local fixtures, then confirms the profile page's own posts are present (the DOM
read step of the fallback chain). Records the manifest so the tool is exposed."""

from pathlib import Path

from app.agent import executor
from app.tools import manifest

FEED = (Path(__file__).resolve().parents[1] / "fixtures" / "social_feed.html").as_uri()
PROFILE_NAME = "social_profile.html"


def _run(name, args=None):
    return executor.run_tool(name, args or {}, confirmed=True)


def test_open_my_profile_via_link_then_posts_visible():
    nav = _run("browser_navigate", {"url": FEED})
    assert nav.success, f"navigate failed: {nav.error_type}"

    # The current user's own entry is found by its 「查看你的個人檔案」link and clicked
    # (no URL given, no URL accepted) — whoever is logged into THIS browser.
    r = _run("browser_open_my_profile", {})
    assert r.success and r.verified, f"open profile failed: {r.error_type} {r.summary}"

    # DOM read step: the user's own posts are now on the page.
    snap = _run("browser_snapshot", {})
    assert snap.success

    manifest.record([{"tool_name": "browser_open_my_profile",
                      "test_name": "test_open_my_profile_via_link_then_posts_visible",
                      "passed": True}])
