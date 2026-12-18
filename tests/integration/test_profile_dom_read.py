"""S2-4 (real Chromium, local fixtures, NO network, NO Facebook): the read-only
profile-post DOM reader + checkpoint stop.

Drives the bundled worker's `read_profile_posts` action against local HTML so the
REAL extraction JS is exercised without ever touching Facebook:

  - fb_profile.html: 3 own-original posts (one truncated) + 1 reshare → the reader
    returns exactly the 3 own-original texts, the reshare (and the other author's
    nested content) are excluded, and the truncated post is flagged (never expanded).
  - fb_checkpoint.html: a security-check page → the reader STOPS before reading,
    reports checkpoint=True, verified=False, and surfaces no post content.

Read-only by contract: the action only evaluates text + JS-scrolls; it never clicks.
Skips if Chromium is missing.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.browser import service

pytestmark = pytest.mark.skipif(not service.installed(), reason="Playwright not installed")

_FIX = Path(__file__).resolve().parents[1] / "fixtures"
PROFILE = (_FIX / "fb_profile.html").as_uri()
CHECKPOINT = (_FIX / "fb_checkpoint.html").as_uri()
LAZY = (_FIX / "fb_profile_lazy.html").as_uri()
SEEMORE = (_FIX / "fb_profile_seemore.html").as_uri()

_OTHERS_CONTENT = "別人的原文"            # must never be read/learned
_RESHARE_MARK = "分享了一則貼文"


@pytest.fixture(scope="module", autouse=True)
def _browser():
    warm = service.execute("warm", timeout=30)
    if not warm.get("success"):
        pytest.skip(f"Chromium not available: {warm.get('error_type')}")
    yield
    service.shutdown()


def test_reads_only_own_original_posts_excludes_reshares():
    nav = service.execute("open_url", {"url": PROFILE}, timeout=30)
    assert nav.get("success"), nav

    # max_scrolls=0: the fixture fits one view; no scrolling/pacing needed for the test.
    r = service.execute("read_profile_posts", {"max_posts": 5, "max_scrolls": 0,
                                               "scroll_max_ms": 0}, timeout=30)
    assert r.get("success"), r
    assert r.get("checkpoint", {}).get("checkpoint") is False

    # Exactly the 3 own-original posts are learned-eligible; the reshare is excluded.
    assert r["own_post_count"] == 3, r["own_posts"]
    own_text = " ".join(p["text"] for p in r["own_posts"])
    assert "拉麵" in own_text and "結局" in own_text and "工作心得" in own_text
    # The other author's content never appears among own posts.
    assert _OTHERS_CONTENT not in own_text
    assert _RESHARE_MARK not in own_text

    # The truncated own post is flagged (and was NOT expanded — read-only).
    assert any(p["truncated"] for p in r["own_posts"])

    # The reshare IS present in the raw list but marked not-own (so it is filtered out).
    reshare = [p for p in r["posts"] if not p["authored_by_user"]]
    assert reshare, "the reshare should be detected and marked authored_by_user=False"


def test_lazy_loaded_inner_container_posts_are_read_via_container_scroll():
    """The realistic case: posts live in an INNER scroll container and load lazily as it
    scrolls (window never moves, body.scrollHeight constant) — the old window-scroll +
    body-height reader stopped at post 1. The container-aware scroll + stagnation stop +
    [dir=auto] extraction must read the lazy posts and skip the composer card."""
    nav = service.execute("open_url", {"url": LAZY}, timeout=30)
    assert nav.get("success"), nav

    r = service.execute("read_profile_posts", {"max_posts": 5, "max_scrolls": 6,
                                               "scroll_min_ms": 120, "scroll_max_ms": 300},
                        timeout=40)
    assert r.get("success"), r
    assert r.get("checkpoint", {}).get("checkpoint") is False

    own_text = "\n".join(p["text"] for p in r["own_posts"])
    # The composer card ("你在想什麼？") is NOT a post.
    assert "你在想什麼" not in own_text
    # Initial + lazily-appended posts are all read (old reader would have stopped at 1).
    assert r["own_post_count"] >= 3, r["own_posts"]
    assert "第一篇" in own_text and "第二篇" in own_text and "第三篇" in own_text
    # UI action labels are not captured as post body.
    assert "留言　分享" not in own_text


def test_see_more_expands_own_post_only_not_comments_or_nested():
    """The bounded text reveal: clicking the post's own 「查看更多」 un-truncates ITS text, but
    the exact-match + nested/comment exclusion must NOT click 「查看更多留言」 (comments) or a
    nested reshare's 'See more', and the URL must not change (non-mutating)."""
    nav = service.execute("open_url", {"url": SEEMORE}, timeout=30)
    assert nav.get("success"), nav
    url_before = service.execute("get_current_url", {}, timeout=10).get("current_url", "")

    r = service.execute("read_profile_posts", {"max_posts": 5, "max_scrolls": 0,
                                               "scroll_max_ms": 0}, timeout=30)
    assert r.get("success"), r
    blob = json.dumps(r, ensure_ascii=False)
    # the OWN post's 「查看更多」 was expanded → full text present
    assert "EXPANDED_OK" in blob, "own-post see-more should have been expanded"
    # the comment-expander (「查看更多留言」) and the nested reshare's 'See more' were NOT clicked
    assert "COMMENT_LEAK" not in blob, "comment 查看更多留言 must NOT be clicked"
    assert "NESTED_LEAK" not in blob, "nested article's See more must NOT be clicked"
    # the reveal did not navigate
    assert r.get("current_url") == url_before, "see-more must not navigate"


def test_checkpoint_page_stops_before_reading_anything():
    nav = service.execute("open_url", {"url": CHECKPOINT}, timeout=30)
    assert nav.get("success"), nav

    r = service.execute("read_profile_posts", {"max_posts": 5, "max_scrolls": 4,
                                               "scroll_max_ms": 0}, timeout=30)
    assert r.get("success"), r
    assert r["checkpoint"]["checkpoint"] is True
    assert r["stopped_reason"] == "checkpoint"
    assert r["verified"] is False
    assert r["own_post_count"] == 0
    # No post content leaked out despite an article being on the checkpoint page.
    import json
    assert "絕對不可以被讀到" not in json.dumps(r, ensure_ascii=False)
