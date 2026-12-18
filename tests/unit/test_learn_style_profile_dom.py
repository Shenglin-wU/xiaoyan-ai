"""S2-4 (offline): the DOM-read style tool's decision logic + fingerprint hardening.

`_assemble_from_read` is the pure verdict over a `read_profile_posts` worker result:
checkpoint → stop & learn nothing; <2 own-original → honest 'not enough' (never pad
with reshares / never fabricate); otherwise learn from ONLY the own-original texts.
Also pins that the bundled browser is launched with the automation-fingerprint flag.
All offline — no browser.
"""

from __future__ import annotations

from app.tools import style as style_tool


def _read(success=True, checkpoint=False, own=None, posts=None, **extra):
    own = own or []
    return {"success": success,
            "checkpoint": {"checkpoint": checkpoint, "reason": "x" if checkpoint else "clear"},
            "own_posts": [{"text": t, "authored_by_user": True, "truncated": False} for t in own],
            "posts": posts or [], "stopped_reason": extra.get("stopped_reason", "enough"),
            "scrolls": extra.get("scrolls", 0)}


# ── checkpoint → stop, learn nothing ─────────────────────────────────────────
def test_checkpoint_stops_and_learns_nothing():
    r = style_tool._assemble_from_read(_read(checkpoint=True, own=["a", "b", "c"]))
    assert not r.success
    assert r.error_type == "checkpoint_detected"


# ── fewer than 2 own-original posts → honest, never padded ────────────────────
def test_too_few_own_posts_is_honest():
    r = style_tool._assemble_from_read(_read(own=["只有這一篇"]))
    assert not r.success
    assert r.error_type == "not_enough_own_posts"


def test_zero_own_even_with_reshares_present_is_honest():
    # The view had reshares (others' content) but no own-original → must NOT learn them.
    reshares = [{"text": "別人的文章", "authored_by_user": False, "truncated": False}]
    r = style_tool._assemble_from_read(_read(own=[], posts=reshares))
    assert not r.success
    assert r.error_type == "not_enough_own_posts"


# ── enough own-original posts → learn from ONLY those ─────────────────────────
def test_enough_own_posts_learns_style():
    posts = ["今天去吃拉麵，超讚", "追完一部劇被結局震到", "工作心得分點記"]
    r = style_tool._assemble_from_read(_read(own=posts))
    assert r.success and r.verified
    assert r.data["read_post_count"] == 3
    assert r.data["source"] == "profile_dom"


def test_read_failure_is_honest():
    r = style_tool._assemble_from_read({"success": False, "error_type": "read_failed"})
    assert not r.success


# ── fingerprint hardening on the bundled browser (req #4) ─────────────────────
def test_bundled_launch_args_disable_automation_fingerprint():
    from app.browser import worker

    args = worker.bundled_launch_args(["--some-base"])
    assert "--disable-blink-features=AutomationControlled" in args
    assert "--some-base" in args  # base args preserved
