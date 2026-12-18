"""The page readers on the owner's REAL signed-in Facebook / Threads / Instagram.

Read only: nothing is typed, nothing is pressed. Runs only with XIAOYAN_LIVE_SOCIAL=1,
when the owner has handed the computer over (owner, 2026-11-05: 「等我說可以再用」).
Each reader opens one page in the owner's Chrome; the tabs it opened are closed after.
"""

from __future__ import annotations

import os

import pytest

from app.agent import executor
from app.tools import manifest

pytestmark = pytest.mark.skipif(os.environ.get("XIAOYAN_LIVE_SOCIAL") != "1",
                                reason="reads the owner's real social accounts; run with XIAOYAN_LIVE_SOCIAL=1")


@pytest.fixture(autouse=True, scope="module")
def _own_chrome_window():
    """A Chrome window of the test's own (the owner's profile, signed in); only its tabs
    are closed afterwards - the owner's windows are never touched."""
    from tests.integration import own_chrome

    old = os.environ.get("XIAOYAN_BROWSER_RUNTIME")
    os.environ["XIAOYAN_BROWSER_RUNTIME"] = "existing_uia"     # the owner's Chrome, not a test browser
    try:
        with own_chrome.own_window() as window:
            yield window
    finally:
        if old is None:
            os.environ.pop("XIAOYAN_BROWSER_RUNTIME", None)
        else:
            os.environ["XIAOYAN_BROWSER_RUNTIME"] = old


def _record(tool: str, test: str) -> None:
    manifest.record([{"tool_name": tool, "test_name": test, "passed": True}])


def test_the_owners_facebook_pages_are_listed():
    res = executor.run_tool("social_accounts", {"platform": "facebook"})
    assert res.success and res.verified, res.error_message or res.summary
    print("pages:", res.data["pages"])
    _record("social_accounts", "test_the_owners_facebook_pages_are_listed")


@pytest.mark.parametrize("platform", ["facebook", "threads", "instagram"])
def test_the_owners_notifications_are_read(platform):
    res = executor.run_tool("social_inbox", {"platform": platform})
    assert res.success and res.verified, res.error_message or res.summary
    print(platform, "comments:", len(res.data.get("comments") or []))
    if platform == "facebook":
        _record("social_inbox", "test_the_owners_notifications_are_read")


def test_the_owners_own_posts_are_counted():
    res = executor.run_tool("social_insights", {"platform": "facebook"})
    assert res.success and res.verified, res.error_message or res.summary
    assert res.data["lines_with_counts"] >= 1, "no post counts were read from the profile"
    print(res.summary)
    _record("social_insights", "test_the_owners_own_posts_are_counted")


@pytest.mark.parametrize("platform", ["threads", "instagram"])
def test_the_owners_own_profile_is_found_and_counted(platform):
    res = executor.run_tool("social_insights", {"platform": platform})
    assert res.success and res.verified, res.error_message or res.summary
    print(platform, res.summary)
