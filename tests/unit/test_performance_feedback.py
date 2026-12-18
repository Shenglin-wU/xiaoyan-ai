"""Phase 3, M7: results of posts, what they say, and how they steer the plan.

Local only: fictional numbers, the mock platform, no network, no AI."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta

import pytest

from app.assignments import commands, engine, permissions, store
from app.performance import analysis
from app.performance import store as pstore
from app.research.desk import calendar, ideas, scoring, topics
from app.social import performance, research_link

SAY = "幫我經營 FB 粉專「示範帳號甲」，每天早上九點分享居家節能、電費小知識、天氣與生活，給一般家庭看，語氣親切"
PILLARS = ["居家節能", "電費小知識", "天氣與生活"]


def _account(name: str = "示範帳號甲", *, publisher: str = "mock") -> dict:
    a = commands.say(SAY.replace("示範帳號甲", name))["assignment"]
    return store.update(a["id"], spec={"publisher": publisher})


def _post(a: dict, pillar: str, day: int, *, media: list[str] | None = None, status: str = engine.DONE) -> dict:
    slot = datetime(2026, 11, 1, 9, 0) + timedelta(days=day)
    d = {"id": uuid.uuid4().hex[:12], "assignment_id": a["id"], "slot": slot.isoformat(), "status": status,
         "platform": "facebook", "post_id": uuid.uuid4().hex[:8], "media": media or [], "text": f"{pillar} 的貼文",
         "plan": {"topic": pillar, "angle": "實用小技巧", "subject": f"{pillar}（實用小技巧）",
                  "calendar": {"kind": "evergreen", "pillar": pillar, "category": f"{pillar}|常青"}}}
    store.save_draft(d)
    return d


def _numbers(f: float) -> dict:
    return {"likes": int(40 * f), "comments": int(6 * f), "shares": int(4 * f), "saves": int(5 * f), "views": int(800 * f)}


def _with_results(a: dict, plan: list[tuple[str, float]]) -> list[dict]:
    posts = []
    for i, (pillar, f) in enumerate(plan):
        d = _post(a, pillar, i)
        performance.record(a, d["id"], _numbers(f), source="manual")
        posts.append(d)
    return posts


# ── storage ───────────────────────────────────────────────────────────────────────
def test_a_reading_is_kept_on_disk_and_a_duplicate_is_not_counted_twice():
    a = _account()
    d = _post(a, "居家節能", 0)
    first = performance.record(a, d["id"], _numbers(1.0))
    again = performance.record(a, d["id"], _numbers(1.0))
    assert first["duplicate"] is False and again["duplicate"] is True
    assert len(pstore.readings(performance.owner_key(a["id"]))) == 1
    assert pstore._path().is_file()
    later = performance.record(a, d["id"], _numbers(1.5))           # newer numbers: a new reading
    assert later["duplicate"] is False
    best = pstore.latest(performance.owner_key(a["id"]))[d["id"]]
    assert best["metrics"]["likes"] == 60                               # the newest one is used


def test_bad_numbers_and_posts_that_did_not_go_out_are_refused():
    a = _account()
    d = _post(a, "居家節能", 0)
    for bad, word in (({"likes": -3}, "負數"), ({"likes": "很多"}, "數字"), ({}, "沒有填"), ({"hearts": 3}, "不認得")):
        with pytest.raises(pstore.RecordError, match=word):
            performance.record(a, d["id"], bad)
    waiting = _post(a, "居家節能", 1, status=engine.NEEDS_APPROVAL)
    with pytest.raises(pstore.RecordError, match="還沒有發出"):
        performance.record(a, waiting["id"], _numbers(1))
    with pytest.raises(pstore.RecordError, match="已驗證"):
        performance.record(a, d["id"], _numbers(1), source="verified")
    # A follower drop is a real number, not an error.
    assert performance.record(a, d["id"], {"followers_change": -4})["ok"]


def test_a_missing_metric_is_left_out_not_counted_as_zero():
    base = {"likes": 40.0, "comments": 6.0, "shares": 4.0, "saves": 5.0}
    full, _ = analysis.index_of({"likes": 40, "comments": 6, "shares": 4, "saves": 5}, base, performance.WEIGHTS)
    no_saves, used = analysis.index_of({"likes": 40, "comments": 6, "shares": 4}, base, performance.WEIGHTS)
    assert full == pytest.approx(1.0) and no_saves == pytest.approx(1.0) and "saves" not in used
    only_views, used = analysis.index_of({"views": 5000}, base, performance.WEIGHTS)
    assert only_views is None and used == []                            # views are never scored


def test_one_lucky_post_counts_at_most_three_times_ordinary():
    base = {"likes": 10.0, "comments": 1.0, "shares": 1.0, "saves": 1.0}
    viral, _ = analysis.index_of({"likes": 5000, "comments": 900, "shares": 700, "saves": 400}, base, performance.WEIGHTS)
    assert viral == analysis.INDEX_CAP


# ── isolation ─────────────────────────────────────────────────────────────────────
def test_one_accounts_numbers_never_reach_another():
    a, b = _account("示範帳號甲"), _account("示範帳號乙")
    _with_results(a, [("居家節能", 2.0)] * 6)
    other = _post(b, "居家節能", 0)
    assert performance.view(b)["with_data"] == 0
    assert performance.adjustments(b)["active"] is False
    d_a = store.drafts(a["id"])[0]
    with pytest.raises(pstore.RecordError, match="不屬於"):
        performance.record(b, d_a["id"], _numbers(1))
    assert performance.record(b, other["id"], _numbers(1))["ok"]
    assert performance.view(a)["with_data"] == 6


# ── small samples ─────────────────────────────────────────────────────────────────
def test_too_few_posts_change_nothing_and_say_so():
    a = _account()
    _with_results(a, [("居家節能", 3.0), ("天氣與生活", 0.3), ("電費小知識", 1.0)])
    adj = performance.adjustments(a)
    assert adj["active"] is False and "至少 5 篇" in adj["why"]
    c = {"kind": "evergreen", "pillar": "居家節能", "category": "居家節能|常青"}
    pts, why = performance.points_for(c, adj)
    assert pts == 2.5 and "中間值" in why
    v = performance.view(a)
    assert v["suggestions"][0]["kind"] == "wait" and not any(s["applied"] for s in v["suggestions"])


def test_a_group_needs_three_posts_and_is_pulled_towards_ordinary():
    rows = [{"index": 3.0, "pillar": "甲", "occurred_at": "1"}, {"index": 3.0, "pillar": "甲", "occurred_at": "2"}]
    g = analysis.groups(rows, lambda r: r["pillar"], order=lambda r: r["occurred_at"])[0]
    assert g["verdict"] == "too_few" and "樣本太少" in g["confidence_zh"]
    assert g["shrunk"] < 3.0
    assert analysis.as_points(g, 5) == (2.5, 0.0)


# ── what the results say ──────────────────────────────────────────────────────────
def test_better_and_repeatedly_weak_topics_are_found_with_reasons():
    a = _account()
    _with_results(a, [("居家節能", 1.8), ("天氣與生活", 0.5), ("電費小知識", 1.0)] * 3)
    v = performance.view(a)
    pillars = {g["value"]: g for g in v["groups"]["pillar"]}
    assert pillars["居家節能"]["verdict"] == "better"
    assert pillars["天氣與生活"]["verdict"] == "repeated_low"
    assert pillars["電費小知識"]["verdict"] == "typical"
    texts = " ".join(s["text"] + s["why"] + s["decision"] for s in v["suggestions"])
    assert "居家節能" in texts and "天氣與生活" in texts and "不會自己停掉" in texts
    assert all(s["why"] for s in v["suggestions"] if s["kind"] in ("more", "less"))
    strong = performance.points_for({"kind": "evergreen", "pillar": "居家節能", "category": ""}, performance.adjustments(a))
    weak = performance.points_for({"kind": "evergreen", "pillar": "天氣與生活", "category": ""}, performance.adjustments(a))
    assert 2.5 < strong[0] <= 5 and 0 <= weak[0] < 2.5
    assert "倍" in strong[1]


def test_media_types_are_compared_separately_and_only_suggested(real_media, tmp_path):
    a = _account()
    pic = str(real_media(tmp_path / "照片.jpg"))
    for i in range(4):
        d = _post(a, "居家節能", i, media=[pic])
        performance.record(a, d["id"], _numbers(1.6))
        d = _post(a, "電費小知識", i + 10)
        performance.record(a, d["id"], _numbers(0.7))
    v = performance.view(a)
    media = {g["value"]: g for g in v["groups"]["media_type"]}
    assert set(media) == {"image", "text"} and media["image"]["shrunk"] > media["text"]["shrunk"]
    tip = next(s for s in v["suggestions"] if s["kind"] == "media")
    assert tip["applied"] is False and "照片" in tip["text"]


def test_likes_alone_do_not_make_a_topic_look_good():
    a = _account()
    for i in range(6):
        d = _post(a, "釣讚題" if i % 2 else "實用題", i)
        likes_only = {"likes": 400, "comments": 1, "shares": 0, "saves": 0}
        useful = {"likes": 40, "comments": 8, "shares": 6, "saves": 7}
        performance.record(a, d["id"], likes_only if i % 2 else useful)
    pillars = {g["value"]: g for g in performance.view(a)["groups"]["pillar"]}
    assert pillars["實用題"]["shrunk"] > pillars["釣讚題"]["shrunk"]


def test_simulated_numbers_are_not_used_for_a_real_account():
    a = _account(publisher="real")
    for i in range(6):
        _post(a, "居家節能", i)
    performance.simulate(a)
    v = performance.view(a)
    assert v["sources"]["simulated"] == 6 and v["used"] == 0
    assert all(not p["counted"] and "模擬" in p["not_counted_why"] for p in v["posts"])
    assert performance.adjustments(a)["active"] is False


def test_the_owner_can_switch_steering_off():
    a = _account()
    _with_results(a, [("居家節能", 1.8), ("天氣與生活", 0.5)] * 4)
    assert performance.adjustments(a)["active"] is True
    a = store.update(a["id"], spec={"performance_adjust": False})
    adj = performance.adjustments(a)
    assert adj["active"] is False and "關掉" in adj["why"]
    assert not any(s["applied"] for s in performance.view(a)["suggestions"])


# ── the plan ──────────────────────────────────────────────────────────────────────
NOW = datetime(2026, 11, 16, 8, 0)
SLOTS = [NOW.replace(hour=9) + timedelta(days=d) for d in range(7)]
PROFILE = {"pillars": [{"name": n, "keywords": []} for n in ("居家節能", "電費小知識", "天氣與生活", "家電保養")],
           "audience": "一般家庭", "avoid": []}


def _group(value: str, shrunk: float, verdict: str, n: int = 6) -> dict:
    return {"value": value, "n": n, "shrunk": shrunk, "verdict": verdict, "confidence_zh": f"{n} 篇，比較穩定",
            "sources": ["manual"], "last": [shrunk] * 3}


RESULTS = {"active": True, "approved": set(), "points_for": performance.points_for, "simulated": False,
           "by": {"pillar": {"居家節能": _group("居家節能", 1.7, "better"),
                             "天氣與生活": _group("天氣與生活", 0.5, "repeated_low")}}}


def _ever() -> list[dict]:
    return ideas.evergreen(PROFILE, {"published": []}, date(2026, 11, 16))


def _plan(cands, previous=None, **kw):
    return calendar.plan(SLOTS, cands, previous or {}, now=NOW, recent_subjects=[], approved_categories=set(),
                         prepared=kw.pop("prepared", {}), **kw)


def test_results_move_the_score_by_at_most_five_points():
    c = next(x for x in _ever() if x["pillar"] == "居家節能")
    plain = scoring.score(c, recent_subjects=[])
    better = scoring.score(c, recent_subjects=[], results=RESULTS)
    w = next(x for x in _ever() if x["pillar"] == "天氣與生活")
    worse = scoring.score(w, recent_subjects=[], results=RESULTS)
    perf = lambda s: next(p for p in s["parts"] if p["key"] == "performance")["points"]  # noqa: E731
    assert perf(plain) == 2.5 and 2.5 < perf(better) <= 5 and 0 <= perf(worse) < 2.5
    assert better["total"] - plain["total"] <= 2.5
    assert sum(scoring.WEIGHTS.values()) == 100


def test_new_results_swap_at_most_two_tentative_slots_and_never_the_locked_or_owners():
    first, _ = _plan(_ever())
    previous = {e["slot"]: e for e in first}
    key = first[4]["slot"]
    previous[key] = {"slot": key, "state": "owner", "title": "社區節電比賽", "kind": "owner", "topic_id": "owner:x"}
    quiet, _ = _plan(_ever(), previous, results=RESULTS, results_changed=False)
    assert [e["topic_id"] for e in quiet] == [e["topic_id"] if e["slot"] != key else "owner:x" for e in first]
    again, changes = _plan(_ever(), previous, results=RESULTS, results_changed=True)
    swapped = [e for e in again if e.get("by_results")]
    assert 1 <= len(swapped) <= calendar.MAX_RESULT_SWAPS
    assert all("成效更新後重排" in e["why"] and e["state"] == "tentative" for e in swapped)
    assert again[0]["topic_id"] == first[0]["topic_id"] and again[0]["state"] == "locked"
    assert again[4]["title"] == "社區節電比賽" and again[4]["state"] == "owner"
    by_title = {c["title"]: c for c in _ever()}
    for e in swapped:                                        # the gain came from results
        new = next(p for p in e["parts"] if p["key"] == "performance")["points"]
        old = scoring.performance(by_title[e["replaced"]], RESULTS)["points"]
        assert new - old >= calendar.RESULTS_PERF_GAP
    # Nothing planned for a later day was taken by a swap (no chain of changes).
    for e in swapped:
        later_ids = {p.get("topic_id") for k, p in previous.items() if k > e["slot"]}
        assert e["topic_id"] not in later_ids
    assert calendar.mix_summary(again)["same_pillar_in_a_row"] == 0
    assert any("成效更新後重排" in c for c in changes)
    # Only the swapped slots changed: no other day had to follow.
    knock_on = [e for e, q in zip(again, quiet) if e.get("topic_id") != q.get("topic_id") and not e.get("by_results")]
    assert knock_on == []


def test_a_group_holding_every_post_is_not_a_comparison():
    a = _account()
    _with_results(a, [("居家節能", 1.0), ("電費小知識", 1.0), ("天氣與生活", 1.0), ("家電保養", 1.2), ("家電保養", 1.3)])
    adj = performance.adjustments(a)
    assert adj["active"] and adj["total"] == 5
    # 「天氣與生活」 has one post; the only group with enough posts is 「常青」 = every post.
    pts, why = performance.points_for({"kind": "evergreen", "pillar": "天氣與生活", "category": "天氣與生活|常青"}, adj)
    assert pts == 2.5 and "太少" in why


def test_a_prepared_slot_is_not_changed_by_results():
    first, _ = _plan(_ever())
    previous = {e["slot"]: e for e in first}
    prepared = {s.isoformat(): {"status": "ready", "status_zh": "已準備"} for s in SLOTS[1:4]}
    again, _ = _plan(_ever(), previous, prepared=prepared, results=RESULTS, results_changed=True)
    assert all(e["state"] == "prepared" for e in again[1:4])


def test_expired_news_is_never_promoted_by_good_results():
    old = {"id": "old", "kind": "news", "title": "居家節能補助新聞", "pillar": "居家節能", "category": "居家節能|時事",
           "status": topics.READY, "fit": 6, "newest": "2026-11-01", "last_day": "2026-11-15",
           "evidence": {"strength": "強", "newest_age_days": 1}, "explain": {"goal": "x", "audience": ""}}
    results = {**RESULTS, "approved": {"居家節能|時事"},
               "by": {**RESULTS["by"], "category": {"居家節能|時事": _group("居家節能|時事", 3.0, "better")}}}
    entries, _ = calendar.plan(SLOTS, [old] + _ever(), {}, now=NOW, recent_subjects=[],
                               approved_categories={"居家節能|時事"}, prepared={}, results=results, results_changed=True)
    assert all(e.get("topic_id") != "old" for e in entries)


def test_a_kind_of_topic_not_agreed_is_not_promoted():
    news = {"id": "n", "kind": "news", "title": "電價調整", "pillar": "居家節能", "category": "居家節能|時事",
            "status": topics.READY, "fit": 6, "last_day": "2026-11-30"}
    pts, why = performance.points_for(news, {**RESULTS, "approved": set()})
    assert pts == 2.5 and "還沒同意" in why
    entries, _ = calendar.plan(SLOTS, [news] + _ever(), {}, now=NOW, recent_subjects=[], approved_categories=set(),
                               prepared={}, results=RESULTS, results_changed=True)
    assert all(e.get("topic_id") != "n" for e in entries)


def test_results_never_grant_or_widen_a_permission():
    a = _account()
    _with_results(a, [("居家節能", 2.5), ("天氣與生活", 0.4)] * 4)
    before = permissions.view(a["id"])
    performance.view(a)
    performance.adjustments(a)
    research_link._results(a)
    after = permissions.view(a["id"])
    assert after["grants"] == before["grants"]
    assert not permissions.allows(a["id"], "auto_publish", "")


def test_a_long_waiting_pillar_does_not_take_every_other_day():
    """Found while building M7: a pillar not written for long got the same 「waited」 points
    in every slot of the week (days planned earlier did not count), and took 4 of 7."""
    hist = {"published": [{"subject": f"{p}（x）", "pillar": p, "slot": "2026-11-15T09:00"}
                          for p in ("居家節能", "電費小知識", "家電保養")]}
    cands = ideas.evergreen(PROFILE, hist, date(2026, 11, 16))
    entries, _ = _plan(cands)
    pillars = [e["pillar"] for e in entries]
    assert pillars.count("天氣與生活") <= 2
    assert calendar.mix_summary(entries)["same_pillar_in_a_row"] == 0


# ── the account's calendar, end to end ─────────────────────────────────────────────
def test_new_numbers_replan_the_week_and_say_what_changed():
    a = _account()
    from app.research.desk import sources

    research = sources.normalise({"enabled": True, "pillars": PROFILE["pillars"], "sources": []})
    a = store.update(a["id"], spec={"research": research})
    for i, (p, f) in enumerate([("居家節能", 1.9), ("天氣與生活", 0.45), ("電費小知識", 1.0), ("家電保養", 1.0)] * 2):
        d = _post(a, p, i)
        performance.record(a, d["id"], _numbers(f))
    now = engine.now_local(datetime(2026, 11, 16, 3, 0).astimezone())
    research_link.plan_calendar(store.get(a["id"]), now=now)
    d = _post(a, "天氣與生活", 20)
    performance.record(a, d["id"], _numbers(0.4))                     # new numbers arrive
    research_link.plan_calendar(store.get(a["id"]), now=now + timedelta(minutes=5))
    effect = research_link.load_calendar(a["id"])["results_effect"]
    assert effect and effect["rows"] and effect["ranking"] and effect["note"]
    assert effect["swapped"] <= calendar.MAX_RESULT_SWAPS
    view = performance.view(store.get(a["id"]))
    assert view["calendar_effect"]["version"] == effect["version"]
    research_link.plan_calendar(store.get(a["id"]), now=now + timedelta(minutes=10))
    assert research_link.load_calendar(a["id"])["results_effect"]["at"] == effect["at"]   # nothing new: kept
