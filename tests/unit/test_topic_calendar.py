"""Phase 3, M3-M4: scores with reasons, more kinds of candidates, and the rolling
seven-day calendar. Pure rules, no network, no AI."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from app.research.desk import calendar, ideas, occasions, scoring, topics

NOW = datetime(2026, 11, 16, 8, 0)
SLOTS = [NOW.replace(hour=9) + timedelta(days=d) for d in range(7)]
PROFILE = {"pillars": [{"name": "居家節能", "keywords": []}, {"name": "電費小知識", "keywords": []},
                       {"name": "天氣與生活", "keywords": []}], "audience": "一般家庭", "avoid": []}


def news(cid: str, title: str, pillar: str, *, fit: int = 6, strength: str = "強", age: int = 0) -> dict:
    return {"id": cid, "kind": "news", "title": title, "pillar": pillar, "category": f"{pillar}|時事",
            "status": topics.READY, "fit": fit, "newest": "2026-11-16", "last_day": "2026-11-30",
            "evidence": {"strength": strength, "newest_age_days": age},
            "explain": {"goal": "x", "audience": "資料裡沒有直接提到"}}


def ever() -> list[dict]:
    return ideas.evergreen(PROFILE, {"published": []}, date(2026, 11, 16))


AGREED = frozenset(f"{p['name']}|{k}" for p in PROFILE["pillars"] for k in ("時事", "節日"))


def plan(cands, previous=None, now=NOW, approved=AGREED, prepared=None):
    return calendar.plan(SLOTS, cands, previous or {}, now=now, recent_subjects=[],
                         approved_categories=set(approved), prepared=prepared or {})


# ── M3 ───────────────────────────────────────────────────────────────────────────
def test_every_point_has_a_reason_and_the_weights_make_100():
    assert sum(scoring.WEIGHTS.values()) == 100
    sc = scoring.score(news("a", "冷氣補助延長", "居家節能"), recent_subjects=[])
    assert len(sc["parts"]) == 7 and all(p["why"] for p in sc["parts"])
    assert sc["total"] == round(sum(p["points"] for p in sc["parts"]), 1) <= 100


def test_strong_fresh_news_beats_evergreen_and_weak_old_news_does_not():
    e = ever()[0]
    strong = scoring.score(news("a", "冷氣補助延長", "居家節能"), recent_subjects=[])["total"]
    weak = scoring.score(news("b", "冷氣補助延長", "居家節能", fit=1, strength="弱", age=12), recent_subjects=[])["total"]
    base = scoring.score(e, recent_subjects=[])["total"]
    assert strong > base > weak


def test_originality_drops_for_something_like_a_recent_post():
    c = news("a", "節能家電補助延長到年底", "居家節能")
    fresh = scoring.originality(c, [], [])["points"]
    again = scoring.originality(c, ["節能家電補助延長到年底（近期消息）"], [])["points"]
    assert again < fresh


def test_media_counts_only_when_a_matching_file_exists():
    c = news("a", "冷氣清洗", "居家節能")
    assert scoring.media(c, needs_media=True, media_names=[])["points"] == 0
    assert scoring.media(c, needs_media=True, media_names=["冷氣清洗_前後"])["points"] == 10


def test_evergreen_topics_come_from_the_pillars_and_say_how_long_a_pillar_waited():
    hist = {"published": [{"subject": "居家節能（實用小技巧）", "pillar": "居家節能", "slot": "2026-11-06T09:00"}]}
    out = ideas.evergreen(PROFILE, hist, date(2026, 11, 16))
    assert {c["pillar"] for c in out} == {"居家節能", "電費小知識", "天氣與生活"}
    used = next(c for c in out if c["title"] == "居家節能（實用小技巧）")
    assert used["status"] == topics.REJECTED and "發過" in used["rejected_reason"]
    assert "10 天沒寫" in next(c for c in out if c["pillar"] == "居家節能" and c["status"] == topics.READY)["explain"]["history"]


def test_occasions_come_from_local_tables():
    days = {o["name"]: o["date"] for o in occasions.on_year(2026)}
    assert days["國慶日"] == date(2026, 10, 10) and days["母親節"] == date(2026, 5, 10)
    assert days["中秋"] == date(2026, 9, 25)                 # the lunar table, no network
    soon = occasions.upcoming(date(2026, 12, 18), within_days=10)
    assert [o["name"] for o in soon][:1] == ["聖誕節"] and soon[0]["days"] == 7


def test_an_occasion_is_paired_with_the_pillar_waiting_longest():
    hist = {"published": [{"subject": "居家節能（a）", "pillar": "居家節能", "slot": "2026-12-17T09:00"},
                          {"subject": "電費小知識（a）", "pillar": "電費小知識", "slot": "2026-12-16T09:00"}]}
    c = ideas.occasion_topics(PROFILE, hist, date(2026, 12, 18))[0]
    assert c["kind"] == "occasion" and c["pillar"] == "天氣與生活" and c["category"] == "天氣與生活|節日"


# ── M4 ───────────────────────────────────────────────────────────────────────────
def test_seven_days_planned_with_the_mix_rules():
    cands = [news(f"n{i}", f"節能新聞第{i}則", "居家節能") for i in range(6)] + ever()
    entries, _ = plan(cands)
    mix = calendar.mix_summary(entries)
    assert mix["slots"] == 7 and mix["empty"] == 0 and mix["duplicate_topics"] == 0
    assert mix["news"] <= 3 and mix["evergreen"] >= 1 and mix["same_pillar_in_a_row"] == 0
    assert entries[0]["state"] == "locked" and entries[1]["state"] == "tentative"


def test_the_next_24_hours_are_not_changed():
    first, _ = plan(ever())
    previous = {e["slot"]: e for e in first}
    better = news("big", "重大節能政策公布", "居家節能")
    again, changes = plan(ever() + [better], previous, now=NOW + timedelta(hours=2))
    assert again[0]["topic_id"] == first[0]["topic_id"] and again[0]["state"] == "locked"
    assert any(e["topic_id"] == "big" for e in again[1:])          # it goes to a later slot
    assert changes


def test_a_tentative_slot_changes_only_for_a_clearly_better_topic():
    first, _ = plan(ever())
    previous = {e["slot"]: e for e in first}
    slightly = news("s", "小幅節能新聞", "電費小知識", fit=1, strength="弱", age=10)
    again, _ = plan(ever() + [slightly], previous)
    assert [e["topic_id"] for e in again] == [e["topic_id"] for e in first]
    big = news("big", "重大節能政策公布", "電費小知識")
    again, changes = plan(ever() + [big], previous)
    swapped = [e for e in again if e["topic_id"] == "big"]
    assert swapped and "高出" in swapped[0]["why"] and any("高出" in c for c in changes)


def test_a_locked_topic_that_became_unusable_is_replaced_and_said():
    cands = [news("n", "節能新聞", "居家節能")] + ever()
    first, _ = plan(cands)
    previous = {e["slot"]: e for e in first}
    gone = [{**cands[0], "status": topics.REJECTED, "rejected_reason": "碰到你說要避開的「補助」"}] + ever()
    again, changes = plan(gone, previous, now=NOW + timedelta(hours=1))
    assert again[0]["topic_id"] != "n" and "避開" in again[0]["why"] and "24 小時內" in again[0]["why"]


def test_the_owners_slot_is_never_touched():
    first, _ = plan(ever())
    previous = {e["slot"]: e for e in first}
    key = first[3]["slot"]
    previous[key] = {"slot": key, "state": "owner", "title": "週年慶活動", "kind": "owner", "topic_id": "owner:x"}
    again, _ = plan(ever() + [news("big", "重大節能政策公布", "居家節能")], previous)
    assert again[3]["title"] == "週年慶活動" and again[3]["state"] == "owner"


def test_a_prepared_slot_is_left_alone():
    first, _ = plan(ever())
    previous = {e["slot"]: e for e in first}
    again, _ = plan(ever(), previous, prepared={first[0]["slot"]: {"status": "needs_approval"}})
    assert again[0]["state"] == "prepared" and again[0]["title"] == first[0]["title"]


def test_nothing_usable_leaves_the_slot_empty_and_asks():
    entries, changes = plan([])
    assert all(e["state"] == "empty" for e in entries) and changes and "需要你給方向" in entries[0]["why"]


def test_a_kind_not_agreed_is_proposed_and_takes_no_posting_time():
    cands = [news("n", "節能新聞", "居家節能")] + ever()
    entries, _ = plan(cands, approved=frozenset())
    assert all(e["topic_id"] != "n" for e in entries) and all(e["state"] != "empty" for e in entries)
    offered = calendar.proposals(cands, set(), recent_subjects=[])
    assert [p["topic_id"] for p in offered] == ["n"] and offered[0]["category"] == "居家節能|時事"
    entries, _ = plan(cands, approved={"居家節能|時事"})
    assert any(e["topic_id"] == "n" and not e["proposal"] for e in entries)
    assert calendar.proposals(cands, {"居家節能|時事"}, recent_subjects=[]) == []


def test_withdrawing_an_agreement_takes_that_kind_off_even_within_24_hours():
    cands = [news("n", "節能新聞", "居家節能")] + ever()
    first, _ = plan(cands)
    assert first[0]["topic_id"] == "n"
    again, _ = plan(cands, {e["slot"]: e for e in first}, now=NOW + timedelta(hours=1), approved=frozenset())
    assert again[0]["topic_id"] != "n" and "沒有同意" in again[0]["why"]


def test_any_seven_days_in_a_row_keep_the_news_share_including_what_already_went_out():
    cands = [news(f"n{i}", f"節能新聞第{i}則", "居家節能") for i in range(6)] + ever()
    went_out = [{"slot": (NOW - timedelta(days=d)).replace(hour=9).isoformat(), "kind": "news", "pillar": "電費小知識"}
                for d in (1, 2, 3)]
    entries, _ = calendar.plan(SLOTS, cands, {}, now=NOW, recent_subjects=[], approved_categories=set(AGREED),
                               prepared={}, history=went_out)
    assert entries[0]["kind"] != "news" and entries[1]["kind"] != "news" and entries[2]["kind"] != "news"
