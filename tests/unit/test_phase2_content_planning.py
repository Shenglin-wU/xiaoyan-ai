"""Phase 2 (owner, 2026-11-16): autonomous content planning and AI writing - with the AI
budget controller in front of every real request, simulated AI by default, and every
model stand-in local. No network request is made by these tests.

Covered: the budget (zero by default, unknown price, daily / monthly limits, missing usage,
a changed model), the real-AI path with a stand-in (cost recorded, pinned model, failure
held never replaced), planning (no repeats, rejected and avoided subjects, running out),
editorial memory per account (edits teach, rejections stick, accounts never mixed),
writing checks (bot-like openings, bait, made-up sources, named unverified statements,
sensitive subjects, near-duplicates), platform shapes (video platforms, length), media
choice, rewrite on request, and simulated approvals never counted as the owner's.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from app.agent.providers.base import ProviderResponse
from app.assignments import commands, engine, store
from app.runtime import ai_budget
from app.social import ai_writer, content_check, editorial_memory, mock_platform, planner, platforms

SAY = "幫我經營 FB 粉專「好宅日常」，每天早上九點發一篇看屋小技巧、社區生活，給想買房的小家庭看，語氣親切，不要提政治"
MODEL = "gemini-3.8-flash"


def _day(hour=8, minute=0, days=0):
    base = engine.now_local().replace(hour=hour, minute=minute, second=0, microsecond=0)
    return base + timedelta(days=days)


def _create(text=SAY, **spec):
    out = commands.say(text)
    assert out["ok"], out
    a = out["assignment"]
    store.update(a["id"], created_at=_day(0).timestamp() - 3600, resumed_at=_day(0).timestamp() - 3600)
    if spec:
        store.update(a["id"], spec=spec)
    return store.get(a["id"])


def _draft(a, hour=9, days=0):
    return store.draft_for(a["id"], _day(hour, days=days).isoformat())


def _prepare(a, days=0, hour=9):
    engine.tick(_day(hour - 1, 10, days))
    return _draft(a, hour, days)


class StandIn:
    """A model stand-in: answers in the JSON the writer asks for, reports usage."""

    MAX_OUTPUT_TOKENS = 1000
    calls = 0

    def __init__(self, provider, model, *, text="今天聊聊怎麼安排看屋的順序。\n先列出想看的重點，再出門。",
                 usage=None, fail=False, switch_to=""):
        self.provider, self.model = provider, model
        self.text, self.usage, self.fail, self.switch_to = text, usage, fail, switch_to

    def build_initial_messages(self, system, user, history=None):
        self.user = user
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def generate(self, messages, tools, on_delta=None, on_activity=None):
        StandIn.calls += 1
        if self.fail:
            raise ConnectionError("down")
        if self.switch_to:
            self.model = self.switch_to
        import json

        answer = json.dumps({"title": "", "text": self.text, "claims": [], "sources_used": []}, ensure_ascii=False)
        usage = {"input_tokens": 2500, "output_tokens": 400} if self.usage is None else self.usage
        return ProviderResponse(text=answer, usage=usage)


def _real_ai(monkeypatch, *, daily=1.0, monthly=5.0, **stand_in):
    StandIn.calls = 0
    made: list[StandIn] = []

    def factory(provider, model):
        made.append(StandIn(provider, model, **stand_in))
        return made[-1]

    monkeypatch.setattr(ai_writer, "PROVIDER_FACTORY", factory)
    ai_budget.update(provider="gemini", model=MODEL, daily_usd=daily, monthly_usd=monthly)
    ai_budget.update(real_ai_enabled=True)
    return made


# ── the budget controller ─────────────────────────────────────────────────────────
def test_real_ai_is_off_and_zero_by_default():
    s = ai_budget.settings()
    assert s["real_ai_enabled"] is False and s["daily_usd"] == 0 and s["monthly_usd"] == 0
    verdict = ai_budget.check(MODEL, 1000, 1000)
    assert not verdict["ok"] and verdict["reason"] == "real_ai_disabled"


def test_real_ai_cannot_be_switched_on_without_limits_or_a_known_price():
    ai_budget.update(provider="gemini", model=MODEL, real_ai_enabled=True)
    assert ai_budget.settings()["real_ai_enabled"] is False            # limits are 0
    ai_budget.update(provider="gemini", model="some-model-nobody-priced", daily_usd=1, monthly_usd=1,
                     real_ai_enabled=True)
    assert ai_budget.settings()["real_ai_enabled"] is False            # price unknown
    assert ai_budget.check("some-model-nobody-priced", 10, 10)["reason"] == "real_ai_disabled"


def test_an_unknown_price_blocks_the_request():
    ai_budget.update(provider="gemini", model=MODEL, daily_usd=1, monthly_usd=1, real_ai_enabled=True)
    assert ai_budget.check("some-model-nobody-priced", 10, 10)["reason"] == "cost_unknown"


def test_changing_the_model_switches_real_ai_off():
    ai_budget.update(provider="gemini", model=MODEL, daily_usd=1, monthly_usd=1, real_ai_enabled=True)
    assert ai_budget.settings()["real_ai_enabled"]
    ai_budget.update(model="gemini-3.1-pro-preview")
    assert ai_budget.settings()["real_ai_enabled"] is False


def test_daily_and_monthly_limits_block_by_the_worst_case():
    ai_budget.update(provider="gemini", model=MODEL, daily_usd=0.01, monthly_usd=0.02, real_ai_enabled=True)
    assert ai_budget.check(MODEL, 2000, 1000)["ok"]                    # 0.0015 + 0.00375
    ai_budget.record(provider="gemini", model=MODEL, usage={"input_tokens": 4000, "output_tokens": 1500},
                     purpose="test")                                    # 0.003 + 0.005625
    v = ai_budget.check(MODEL, 2000, 1000)
    assert not v["ok"] and v["reason"] == "daily_exhausted" and "US$" in v["message"]
    ai_budget.update(daily_usd=1.0)
    ai_budget.record(provider="gemini", model=MODEL, usage={"input_tokens": 4000, "output_tokens": 1500}, purpose="t")
    assert ai_budget.check(MODEL, 2000, 1000)["reason"] == "monthly_exhausted"


def test_simulated_requests_never_count_as_spending():
    ai_budget.record(provider="simulated", model="simulated-ai", usage={"input_tokens": 9_000_000, "output_tokens": 9_000_000},
                     purpose="t", simulated=True)
    assert ai_budget.spent() == {"today": 0.0, "month": 0.0}
    assert ai_budget.summary()["simulated"]["requests"] == 1


def test_a_request_without_reported_usage_stops_further_requests():
    ai_budget.update(provider="gemini", model=MODEL, daily_usd=1, monthly_usd=1, real_ai_enabled=True)
    entry = ai_budget.record(provider="gemini", model=MODEL, usage={}, purpose="t", est_input_tokens=1000,
                             est_output_tokens=500)
    assert entry["estimated"] and entry["usd"] > 0
    assert ai_budget.check(MODEL, 10, 10)["reason"] == "usage_unverified"
    ai_budget.update(usage_checked=True)
    assert ai_budget.check(MODEL, 10, 10)["ok"]


# ── the real AI path, with a stand-in ─────────────────────────────────────────────
def test_real_ai_off_holds_the_draft_and_makes_no_request(monkeypatch):
    calls = []
    monkeypatch.setattr(ai_writer, "PROVIDER_FACTORY", lambda p, m: calls.append(1))
    ai_budget.update(provider="gemini", model=MODEL)
    a = _create(writer="ai")
    d = _prepare(a)
    assert d["status"] == engine.HELD and "還沒有開啟" in d["hold_reason"] and not d.get("text")
    assert calls == [] and mock_platform.feed() == []


def test_real_ai_path_records_its_cost_and_uses_the_pinned_model(monkeypatch):
    made = _real_ai(monkeypatch)
    a = _create(writer="ai")
    d = _prepare(a)
    assert d["status"] == engine.NEEDS_APPROVAL and d["writer"] == "ai" and made[0].model == MODEL
    assert d["ai"]["usd"] == pytest.approx(2500 * 0.75e-6 + 400 * 3.75e-6)
    assert "真的 AI（gemini／gemini-3.8-flash）" == d["writer_label"]
    assert ai_budget.spent()["today"] == pytest.approx(d["ai"]["usd"])
    # The request carried the account, the plan and the platform's shape.
    user = made[0].user
    assert "好宅日常" in user and "今天的主題" in user and "Facebook" in user and "政治" in user


def test_a_model_that_changed_underneath_is_not_used(monkeypatch):
    _real_ai(monkeypatch, switch_to="gemini-3.1-pro-preview")
    d = _prepare(_create(writer="ai"))
    assert d["status"] == engine.HELD and "別的模型" in d["hold_reason"] and not d.get("text")


def test_a_provider_without_an_output_cap_is_refused(monkeypatch):
    class Uncapped(StandIn):
        MAX_OUTPUT_TOKENS = None

    StandIn.calls = 0
    monkeypatch.setattr(ai_writer, "PROVIDER_FACTORY", lambda p, m: Uncapped(p, m))
    ai_budget.update(provider="gemini", model=MODEL, daily_usd=1, monthly_usd=1, real_ai_enabled=True)
    d = _prepare(_create(writer="ai"))
    assert d["status"] == engine.HELD and "上限" in d["hold_reason"] and StandIn.calls == 0


def test_an_ai_failure_holds_the_draft_and_nothing_takes_its_place(monkeypatch):
    _real_ai(monkeypatch, fail=True)
    a = _create(writer="ai")
    store.update(a["id"], approval={"auto_publish": True})
    d = _prepare(a)
    assert d["status"] == engine.HELD and "沒有回應" in d["hold_reason"] and "不會用別的方式頂替" in d["hold_reason"]
    assert not d.get("text") and d["writer_attempted"] == "ai"
    engine.tick(_day(9, 1))
    assert mock_platform.feed() == []
    # A failed request's cost is not known: further real requests wait for the owner.
    assert ai_budget.settings()["usage_unverified"]


def test_budget_exhaustion_holds_with_the_numbers(monkeypatch):
    _real_ai(monkeypatch, daily=0.006, monthly=1.0)
    a = _create(writer="ai")
    now = [_day(8, 10).timestamp()]
    monkeypatch.setattr(ai_budget, "CLOCK", lambda: now[0])     # the budget's 「today」 follows the test
    assert _prepare(a)["status"] == engine.NEEDS_APPROVAL
    now[0] = _day(8, 10, 1).timestamp()
    d2 = _prepare(a, days=1)
    assert d2["status"] == engine.NEEDS_APPROVAL       # a new day
    # A second draft the same day (a rewrite) no longer fits.
    redo = engine.redo_draft(d2["id"], "換個寫法")
    assert redo["status"] == engine.HELD and "今天的 AI 預算不夠" in redo["hold_reason"]


def test_the_simulated_ai_is_the_default_and_labelled():
    a = _create()
    d = _prepare(a)
    assert a["spec"]["writer"] == "simulated_ai" and d["writer"] == "simulated_ai"
    assert "模擬 AI" in d["writer_label"] and "沒有呼叫真的 AI" in d["writer_label"]
    assert d["ai"]["simulated"] and d["ai"]["usd"] == 0 and ai_budget.spent()["today"] == 0
    assert ai_budget.summary()["simulated"]["requests"] == 1


def test_template_text_is_never_labelled_as_ai():
    a = _create(writer="template")
    d = _prepare(a)
    assert d["writer"] == "simulated" and d["writer_label"] == "範本撰寫（沒有用 AI）" and not d.get("ai")


# ── planning ──────────────────────────────────────────────────────────────────────
def test_the_plan_names_its_subject_and_reasons():
    d = _prepare(_create())
    plan = d["plan"]
    assert plan["topic"] in ("看屋小技巧", "社區生活") and plan["angle"] in planner.ANGLES
    assert any("最近還沒寫過" in r for r in plan["reasons"]) and any("Facebook" in r for r in plan["reasons"])


def test_seven_days_never_repeat_a_subject():
    a = _create()
    engine.approve_auto_publish(a["id"], True, simulated=True)
    for day in range(7):
        engine.tick(_day(8, 10, day))
        engine.tick(_day(9, 1, day))
    drafts = store.drafts(a["id"])
    published = [d for d in drafts if d["status"] == engine.DONE]
    # M8-F (owner, 2026-11-16): a post that states facts waits for the owner's own approval -
    # a simulated auto-publish approval never sends it. Every day still gets its own subject.
    waiting = [d for d in drafts if d["status"] in (engine.NEEDS_APPROVAL, engine.EXPIRED) and d.get("has_facts")]
    assert all(not d.get("has_facts") for d in published)
    days = published + waiting
    subjects = [d["plan"]["subject"] for d in days]
    assert len(days) == 7 and len(set(subjects)) == 7
    topics = [d["plan"]["topic"] for d in sorted(days, key=lambda d: d["slot"])]
    assert all(t1 != t2 for t1, t2 in zip(topics, topics[1:]))     # the topics take turns
    texts = [d["text"] for d in published]
    assert not any(planner.similarity(x, y) >= planner.SIMILAR for i, x in enumerate(texts) for y in texts[:i])


def test_unapproved_drafts_do_not_make_every_day_the_same(tmp_path, real_media):
    """Nobody approves for a week: each day's draft expires - and the next day is still a
    different subject and a different photo (found in the preview, 2026-11-16)."""
    for i, name in enumerate(("街景.jpg", "看屋小技巧_玄關.jpg", "社區生活_公園.jpg")):
        real_media(tmp_path / name, color=(60 + i * 60, 120, 90))
    a = _create(media_folders=[str(tmp_path)])
    for day in range(5):
        _prepare(a, days=day)
        engine.tick(_day(12, 0, day))                       # three hours late: expired, not sent
    drafts = sorted(store.drafts(a["id"]), key=lambda d: d["slot"])
    assert [d["status"] for d in drafts] == [engine.EXPIRED] * 5 and mock_platform.feed() == []
    subjects = [d["plan"]["subject"] for d in drafts]
    assert len(set(subjects)) == 5
    media = [d["media"][0] for d in drafts]
    assert all(m1 != m2 for m1, m2 in zip(media, media[1:]))
    assert any(x["why"] == "最近準備過但沒有發出" for x in drafts[-1]["plan"]["excluded"]) or len(set(subjects)) == 5


def test_a_rejected_subject_is_not_planned_again_and_never_published(monkeypatch):
    monkeypatch.setattr(planner, "ANGLES", ("實用小技巧",))
    a = _create()
    d = _prepare(a)
    engine.reject_draft(d["id"], "太像廣告")
    assert store.get_draft(d["id"])["status"] == engine.REJECTED
    mem = editorial_memory.load(a["id"])
    assert mem["rejected"][0]["reason"] == "太像廣告" and mem["rejected"][0]["topic"] == "看屋小技巧"
    d2 = _prepare(a, days=1)
    assert d2["plan"]["subject"] != d["plan"]["subject"]
    assert {"subject": d["plan"]["subject"], "why": "你退回過"} in d2["plan"]["excluded"]
    engine.tick(_day(9, 1))
    assert mock_platform.feed() == []


def test_an_avoided_topic_is_left_out_with_the_reason():
    a = _create()
    editorial_memory.add_avoid(a["id"], "社區")
    d = _prepare(a)
    assert d["plan"]["topic"] == "看屋小技巧"
    assert {"subject": "社區生活", "why": "你說要避開「社區」"} in d["plan"]["excluded"]


def test_running_out_of_subjects_holds_and_asks_for_new_topics(monkeypatch):
    monkeypatch.setattr(planner, "ANGLES", ("實用小技巧",))
    a = _create(topics=["看屋小技巧"])
    engine.approve_auto_publish(a["id"], True, simulated=True)
    _prepare(a)
    engine.tick(_day(9, 1))
    d = _prepare(a, days=1)
    assert d["status"] == engine.HELD and "新主題" in d["hold_reason"] and not d.get("text")


def test_a_draft_too_close_to_a_rejected_one_is_held():
    a = _create()
    d = _prepare(a)
    engine.reject_draft(d["id"])
    assert "退回的那篇太像" in planner.too_close(a["id"], d["text"], slot=_day(9, days=1).isoformat())


# ── editorial memory ──────────────────────────────────────────────────────────────
def test_an_edit_teaches_the_next_draft():
    a = _create()
    d = _prepare(a)
    assert "🙂" in d["text"] and "#" in d["text"]
    plain = "\n".join(ln.replace(" 🙂", "") for ln in d["text"].splitlines() if not ln.startswith("#"))
    engine.approve_draft(d["id"], plain)
    mem = editorial_memory.load(a["id"])
    assert "不要用表情符號" in mem["styles"] and "不要加 hashtag" in mem["styles"]
    assert any(h["kind"] == "learned" for h in store.history(a["id"]))
    d2 = _prepare(a, days=1)
    assert "🙂" not in d2["text"] and "#" not in d2["text"]


def test_each_account_keeps_its_own_memory():
    a = _create()
    b = _create("幫我經營 IG「生活小事」，每天早上九點分享社區生活、在地小吃，語氣溫暖", media_folders=[])
    editorial_memory.add_feedback(a["id"], "少用驚嘆號")
    editorial_memory.add_avoid(b["id"], "小吃")
    assert editorial_memory.load(a["id"])["feedback"][0]["text"] == "少用驚嘆號"
    assert editorial_memory.load(b["id"])["feedback"] == [] and editorial_memory.load(a["id"])["avoid"] == []
    engine.approve_auto_publish(a["id"], True, simulated=True)
    _prepare(a)
    engine.tick(_day(9, 1))
    assert len(editorial_memory.load(a["id"])["published"]) == 1 and editorial_memory.load(b["id"])["published"] == []


def test_feedback_reaches_the_writers_request(monkeypatch):
    made = _real_ai(monkeypatch)
    a = _create(writer="ai")
    editorial_memory.add_feedback(a["id"], "多講社區生活的小故事")
    _prepare(a)
    assert "多講社區生活的小故事" in made[0].user


# ── checks on the writing ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("test, expect", [
    ("ai_generic", "制式的 AI 開場"),
    ("ai_invented_source", "不存在的來源"),
    ("unverified", "12.7%"),
])
def test_bad_writing_is_held_and_named(test, expect):
    a = _create(test_next=test)
    store.update(a["id"], approval={"auto_publish": True})
    d = _prepare(a)
    assert d["status"] == engine.HELD and expect in d["hold_reason"]
    engine.tick(_day(9, 1))
    assert mock_platform.feed() == []


def test_unverified_statements_are_named_one_by_one():
    checked = content_check.check("屋齡 12 年。採光很好。這區的公設比是 30%。", [])
    assert checked["unverified"] == ["屋齡 12 年。", "這區的公設比是 30%。"]


def test_property_and_legal_words_are_claims_but_the_owners_topic_is_not():
    assert content_check.claims("這間在明星學區。")
    assert content_check.claims("依法要繳契稅。")
    assert not content_check.claims("今天聊聊「學區房」。", owners_words=["學區房"])


def test_sensitive_subjects_need_review():
    assert content_check.sensitive("這次選舉大家怎麼看") == ["選舉"]
    assert content_check.sensitive("週末去公園走走") == []


def test_bait_and_bot_openings_are_style_problems_not_facts():
    text = "在這個快節奏的時代，你是否曾經想過買房？\n覺得有用就留言+1，按讚分享！"
    problems = content_check.style_problems(text)
    assert any("制式" in p for p in problems) and any("誘餌" in p for p in problems)
    assert content_check.check(text, [])["unverified"] == []


def test_a_sourced_fact_passes_and_the_source_is_cited(tmp_path):
    (tmp_path / "公告.txt").write_text("社區公園整修完成後，週末早上八點有小農市集。", encoding="utf-8")
    a = _create(source_folder=str(tmp_path), topics=["社區生活"])
    d = _prepare(a)
    assert d["status"] == engine.NEEDS_APPROVAL, d.get("hold_reason")
    assert d["sources"][0]["title"] == "公告.txt" and "小農市集" in d["text"]
    # Material that is not about the day's topic is not quoted.
    b = _create("幫我經營脆「好宅日常」，每天早上九點發看屋小技巧", source_folder=str(tmp_path))
    d2 = _prepare(b)
    assert d2["sources"] == [] and "小農市集" not in d2["text"]


# ── platforms and media ───────────────────────────────────────────────────────────
def test_every_platform_profile_is_marked_unverified():
    assert all(platforms.profile(p)["verified"] is False for p in platforms.PROFILES)
    assert "還沒有在真實平台上驗證" in platforms.UNVERIFIED_NOTE


def test_a_video_platform_without_video_is_held(tmp_path, real_media):
    real_media(tmp_path / "a.jpg")
    a = _create("幫我經營 YouTube「看屋日記」，每天早上九點發看屋小技巧", media_folders=[str(tmp_path)])
    assert a["spec"]["platform"] == "youtube" and a["spec"]["media_kind"] == "video"
    d = _prepare(a)
    assert d["status"] == engine.HELD and "缺素材" in d["hold_reason"] and d["media"] == []


def test_a_video_platform_with_a_video_gets_a_title(tmp_path, real_media):
    real_media(tmp_path / "看屋小技巧_客廳.mp4", size=(360, 640), seconds=2)          # upright, as the platform asks
    a = _create("幫我經營抖音「看屋日記」，每天早上九點發看屋小技巧", media_folders=[str(tmp_path)])
    d = _prepare(a)
    assert a["spec"]["platform"] == "tiktok" and d["media"] and d["status"] == engine.NEEDS_APPROVAL, d.get("hold_reason")


def test_threads_length_limit_holds_a_long_post(monkeypatch):
    _real_ai(monkeypatch, text="看屋的時候要慢慢看。" * 80)
    d = _prepare(_create("幫我經營脆「好宅日常」，每天早上九點發看屋小技巧", writer="ai"))
    assert d["status"] == engine.HELD and "最多約 500 字" in d["hold_reason"]


def test_media_matches_the_subject_and_rotates(tmp_path, real_media):
    for i, name in enumerate(("街景.jpg", "看屋小技巧_玄關.jpg", "社區生活_公園.jpg", "看屋小技巧_廚房.jpg")):
        real_media(tmp_path / name, color=(40 + i * 50, 100, 150))
    a = _create(media_folders=[str(tmp_path)])
    engine.approve_auto_publish(a["id"], True, simulated=True)
    used = []
    for day in range(4):
        d = _prepare(a, days=day)
        used.append(Path(d["media"][0]).name)
        assert d["plan"]["topic"][:2] in used[-1] and "相關" in d["media_reason"]   # chosen by its name
        engine.tick(_day(9, 1, day))
    assert "街景.jpg" not in used                                    # unrelated to every topic: never chosen
    assert all(u1 != u2 for u1, u2 in zip(used, used[1:]))           # nothing twice in a row


def test_only_approved_media_can_be_shown(tmp_path):
    (tmp_path / "a.jpg").write_bytes(b"x")
    a = _create(media_folders=[str(tmp_path)])
    assert planner.may_show(a, str(tmp_path / "a.jpg"))
    assert planner.may_show(a, str(Path(__file__))) is None
    assert planner.may_show(a, str(tmp_path / ".." / "a.jpg")) is None


# ── the owner's controls ──────────────────────────────────────────────────────────
def test_a_rewrite_keeps_the_slot_and_remembers_the_rejection():
    a = _create()
    d = _prepare(a)
    new = engine.redo_draft(d["id"], "太硬了")
    assert new["slot"] == d["slot"] and new["id"] != d["id"] and _draft(a)["id"] == new["id"]
    assert store.get_draft(d["id"])["status"] == engine.REJECTED and store.get_draft(d["id"])["replaced"]
    assert new["plan"]["subject"] != d["plan"]["subject"]
    assert editorial_memory.load(a["id"])["rejected"][0]["reason"] == "太硬了"


def test_simulated_approvals_are_never_the_owners():
    a = _create()
    engine.approve_auto_publish(a["id"], True, simulated=True)
    assert store.get(a["id"])["approval"]["simulated"] is True
    b = _create("幫我經營脆「每日一句」，每天早上九點發生活提醒")
    d = _prepare(b)
    approved = engine.approve_draft(d["id"], simulated=True)
    assert approved["approved_by_simulation"] and not approved.get("approved_by_owner")
    assert any("模擬測試" in h["message"] for h in store.history(b["id"]))


def test_a_restriction_still_pauses_with_simulated_ai():
    a = _create()
    engine.approve_auto_publish(a["id"], True, simulated=True)
    _prepare(a)
    mock_platform.set_condition("facebook", "restricted")
    engine.tick(_day(9, 1))
    assert store.get(a["id"])["status"] == store.PAUSED and mock_platform.feed() == []
