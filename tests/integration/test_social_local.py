"""Social tools that work on this computer only: booking a week of posts as routines and
listing / cancelling them, and the one-yes approval of a list of replies. Run through the
real executor and safety; no browser, nothing posted."""

from __future__ import annotations

from datetime import datetime, timedelta

from app.agent import executor, safety
from app.social import replies, schedule
from app.tools import manifest


def test_a_week_of_posts_is_booked_listed_and_cancelled():
    day = datetime.now(schedule._tz()) + timedelta(days=3)
    posts = [{"platform": "threads", "when": f"{day:%Y-%m-%d} 09:00", "text": "小言測試排程貼文一（會取消）"},
             {"platform": "facebook", "as": "person", "when": f"{day:%Y-%m-%d} 12:30",
              "text": "小言測試排程貼文二（會取消）"}]
    verdict = safety.evaluate("social_schedule_posts", {"action": "book", "posts": posts})
    assert verdict["requires_confirmation"] and "排好 2 篇貼文" in verdict["summary"]
    booked = executor.run_tool("social_schedule_posts", {"action": "book", "posts": posts}, confirmed=True)
    assert booked.success and booked.verified and len(booked.data["booked"]) == 2, booked.summary
    listed = executor.run_tool("social_schedule_posts", {"action": "list"})
    ids = [r["id"] for r in listed.data["posts"]]
    assert set(b["id"] for b in booked.data["booked"]) <= set(ids)
    from app.routines import store

    routine = store.get_routine(booked.data["booked"][0]["id"])
    assert "小言測試排程貼文一" in routine["instruction"] and "Threads" in routine["instruction"]
    gone = executor.run_tool("social_schedule_posts", {"action": "cancel", "all": True})
    assert gone.success and not executor.run_tool("social_schedule_posts", {"action": "list"}).data["posts"]
    manifest.record([{"tool_name": "social_schedule_posts",
                      "test_name": "test_a_week_of_posts_is_booked_listed_and_cancelled",
                      "passed": True}])


def test_one_yes_approves_exactly_the_listed_replies(monkeypatch):
    from app.agent import cancellation

    monkeypatch.setattr(cancellation, "active", lambda: "c_social_local")
    # Which window a list is tied to in the owner's own browser (P0d: no_bound_window until
    # the comments page was read) has its own tests; this one is the counting of ONE yes, so it
    # runs as in the isolated test browser, where that window rule does not apply.
    from app.browser import runtime_router

    monkeypatch.setattr(runtime_router, "works_in_the_owners_browser", lambda: False)
    # A list must name the account it goes out as (P0, 2026-11-30): a made-up one, confirmed
    # by the owner in this test's own data.
    from app.safety import action_authorization as aa

    aa.confirm("facebook", "測試帳號甲", source="owner")
    plan = [{"to": "王小明", "text": "還在喔，歡迎預約看屋", "where": "11/5 的貼文"}]
    verdict = safety.evaluate("social_reply_plan", {"platform": "facebook", "replies": plan})
    assert verdict["requires_confirmation"] and "王小明" in verdict["summary"]
    res = executor.run_tool("social_reply_plan", {"platform": "facebook", "replies": plan}, confirmed=True)
    assert res.success and res.verified and "還在喔，歡迎預約看屋" in res.summary
    assert replies.pending("c_social_local")["left"] == 1
    from app.browser import uia_commit

    monkeypatch.setitem(uia_commit._PAGE, "url", "https://www.facebook.com/permalink/1")
    assert not safety.evaluate("browser_commit_action", {"target_ref": "x"})["requires_confirmation"]
    replies.spend("c_social_local")                      # the one approved reply went out
    assert safety.evaluate("browser_commit_action", {"target_ref": "x"})["requires_confirmation"]
    manifest.record([{"tool_name": "social_reply_plan",
                      "test_name": "test_one_yes_approves_exactly_the_listed_replies",
                      "passed": True}])
