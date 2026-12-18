"""Running the owner's social accounts (2026-11-05): who posts, a week of posts, comments
answered after one yes, and how posts did. Pure parts and the tools over a fake browser;
the live checks on the owner's real Facebook / Threads / Instagram come later."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.social import identity, insights, pages, replies, schedule


# ── who posts ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("said, want", [
    ("在「楊梅好房」粉專發一篇", {"as": "page", "name": "楊梅好房"}),
    ("用粉絲專頁發一篇房地產新聞", {"as": "page", "name": ""}),
    ("幫我在FB個人頁面發一篇", {"as": "person", "name": ""}),
    ("幫我在臉書發一篇", {"as": "person", "name": ""}),
])
def test_who_posts_is_read_from_what_was_said(said, want):
    assert identity.post_as(said) == want


def test_a_page_named_by_part_of_its_name_is_the_known_page(monkeypatch):
    monkeypatch.setattr(identity, "known_pages", lambda p: ["楊梅好房 範例房屋", "小言測試頁"])
    assert identity.resolve("facebook", {"as": "page", "name": "楊梅"})["name"] == "楊梅好房 範例房屋"
    monkeypatch.setattr(identity, "known_pages", lambda p: ["只有這個專頁"])
    assert identity.resolve("facebook", {"as": "page", "name": ""})["name"] == "只有這個專頁"


def test_the_guidance_names_the_identity_and_says_to_check_it():
    page = identity.guidance("facebook", {"as": "page", "name": "楊梅好房"})
    assert "楊梅好房" in page and "不要用個人帳號代發" in page
    person = identity.guidance("facebook", {"as": "person", "name": ""})
    assert "個人帳號" in person and "切回個人身分" in person


# ── a week of posts ──────────────────────────────────────────────────────────────
def test_a_scheduled_post_runs_as_a_booked_post_on_its_platform():
    from app.agent import publish_intent

    text = schedule.instruction_for({"platform": "facebook", "as": "page", "page": "楊梅好房",
                                     "text": "今天帶看三房，採光很好。"})
    c = publish_intent.classify(text)
    assert c["level"] == "publish_content" and c["target_platform"] == "facebook"
    assert "楊梅好房" in text and "一個字都不要改" in text and text.endswith("今天帶看三房，採光很好。")
    ig = schedule.instruction_for({"platform": "instagram", "text": "x", "image": "C:\\pic.jpg"})
    assert publish_intent.classify(ig)["target_platform"] == "instagram" and "配圖：C:\\pic.jpg" in ig
    # Phase 0 (2026-11-15): a scheduled run never draws a picture unasked.
    assert "做一張圖" not in schedule.instruction_for({"platform": "instagram", "text": "x"})


def test_a_week_is_booked_and_bad_items_are_said(monkeypatch):
    from app.routines import store

    made = []
    monkeypatch.setattr(store, "create_once", lambda **k: made.append(k) or {"id": len(made)})
    now = datetime(2026, 11, 6, 8, 0, tzinfo=schedule._tz())
    day = now + timedelta(days=1)
    posts = [{"platform": "threads", "when": f"{day:%Y-%m-%d} 09:00", "text": "第一篇"},
             {"platform": "facebook", "when": f"{day:%Y-%m-%d} 12:00", "text": "第二篇"},
             {"platform": "threads", "when": "2026-11-01 09:00", "text": "過去的"},
             {"platform": "myspace", "when": f"{day:%Y-%m-%d} 09:00", "text": "?"}]
    out = schedule.book(posts, now=now)
    assert len(out["booked"]) == 2 and len(made) == 2
    assert {r["why"] for r in out["refused"]} == {"時間已經過了", "不支援的平台"}
    assert made[0]["title"].startswith(schedule.TITLE_PREFIX) and not made[0]["requires_confirmation"]
    s = schedule.summary(posts[:2], now=now)
    assert "排好 2 篇貼文" in s and "不會再問" in s


def test_booking_asks_once_and_listing_does_not():
    from app.agent import safety

    v = safety.evaluate("social_schedule_posts", {"action": "book", "posts": [
        {"platform": "threads", "when": "2099-01-01 09:00", "text": "x"}]})
    assert v["requires_confirmation"] and "排好 1 篇貼文" in v["summary"]
    assert not safety.evaluate("social_schedule_posts", {"action": "list"})["requires_confirmation"]


# ── comments ─────────────────────────────────────────────────────────────────────
NOTIFICATIONS = """通知
全部
未讀
王小明在你的貼文留言：「這間還在嗎？」 3 小時
陳大華回覆了你的留言：「謝謝分享」 1 天
林美麗對你的貼文按讚 2 天
李先生提及你：「推薦這位房仲」 5 天
"""


def test_comment_lines_are_read_from_notifications():
    found = pages.comments_from(NOTIFICATIONS)
    lines = [c["line"] for c in found]
    assert len(found) == 3 and not any("按讚" in l for l in lines)
    assert found[0]["ago"] == "3 小時"


def test_one_yes_covers_exactly_the_approved_replies(monkeypatch):
    from app.agent import cancellation, safety

    monkeypatch.setattr(cancellation, "active", lambda: "c_rep")
    plan = {"platform": "facebook", "replies": [
        {"to": "王小明", "text": "還在喔，歡迎預約看屋"}, {"to": "陳大華", "text": "不客氣！"}]}
    # A list that cannot name the account it goes out as is not offered for a yes (P0, 2026-11-30).
    refused = safety.evaluate("social_reply_plan", plan)
    assert not refused["allow"] and refused["reason"] == "account_not_named"
    from app.safety import action_authorization as aa

    aa.confirm("facebook", "王經理")
    v = safety.evaluate("social_reply_plan", plan)
    assert v["requires_confirmation"] and "送出 2 則留言回覆" in v["summary"] and "王小明" in v["summary"]
    assert "用帳號「王經理」" in v["summary"]
    from app.browser import uia_commit

    replies.approve("c_rep", "facebook", [{"text": "a"}, {"text": "b"}])
    monkeypatch.setitem(uia_commit._PAGE, "url", "https://www.facebook.com/groups/1/posts/2")
    # Looking twice (the loop's pre-flight and the executor) uses nothing up.
    for _ in range(4):
        assert not safety.evaluate("browser_commit_action", {"target_ref": "x"})["requires_confirmation"]
    replies.spend("c_rep")
    replies.spend("c_rep")
    third = safety.evaluate("browser_commit_action", {"target_ref": "x"})
    assert third["requires_confirmation"], "a third press was not approved"


def test_a_reply_approval_does_not_cover_a_press_on_another_platform(monkeypatch):
    from app.agent import cancellation, safety
    from app.browser import uia_commit

    monkeypatch.setattr(cancellation, "active", lambda: "c_rep2")
    replies.approve("c_rep2", "threads", [{"text": "謝謝"}])
    monkeypatch.setitem(uia_commit._PAGE, "url", "https://www.facebook.com/")
    assert safety.evaluate("browser_commit_action", {"target_ref": "x"})["requires_confirmation"]
    monkeypatch.setitem(uia_commit._PAGE, "url", "")
    assert safety.evaluate("browser_commit_action", {"target_ref": "x"})["requires_confirmation"]
    monkeypatch.setitem(uia_commit._PAGE, "url", "https://www.threads.com/@someone/post/abc")
    assert not safety.evaluate("browser_commit_action", {"target_ref": "x"})["requires_confirmation"]


# ── how posts did ────────────────────────────────────────────────────────────────
PROFILE = """楊梅好房
今天帶看三房 1.2萬 次觀看 35 個讚 6 則留言 2 次分享
新案開箱 820 次觀看 12 個讚 1 則留言
"""


def test_post_counts_are_added_up_and_compared(tmp_path, monkeypatch):
    stats = pages.stats_from(PROFILE)
    assert stats["totals"] == {"likes": 47, "comments": 7, "shares": 2, "views": 12820, "followers": 0}
    monkeypatch.setattr(insights, "_file", lambda: tmp_path / "insights.jsonl")
    assert "第一次記錄" in insights.compare(stats, insights.previous("facebook", "x"))
    old = {"totals": {"likes": 40, "comments": 7, "shares": 0, "views": 10000}}
    line = insights.compare(stats, old)
    assert "讚 +7" in line and "觀看 +2,820" in line


# ── the tools over a fake browser ────────────────────────────────────────────────
def _fake_pages(monkeypatch, text):
    from app.browser import runtime_router

    calls = []

    def execute(action, payload, timeout=30):
        calls.append((action, payload.get("url")))
        if action == "read_page":
            return {"success": True, "text": text, "url": "u"}
        return {"success": True}

    monkeypatch.setattr(runtime_router, "execute", execute)
    monkeypatch.setattr("time.sleep", lambda s: None)
    return calls


def test_the_inbox_tool_reads_the_platforms_notifications(monkeypatch):
    from app.tools import social

    calls = _fake_pages(monkeypatch, NOTIFICATIONS)
    res = social._inbox({"platform": "threads"})
    assert res.success and len(res.data["comments"]) == 3
    assert calls[0] == ("open_url", pages.INBOX["threads"])


def test_a_signed_out_platform_is_said_so(monkeypatch):
    from app.tools import social

    _fake_pages(monkeypatch, "Facebook\n登入\n忘記密碼？\n建立新帳號")
    res = social._inbox({"platform": "facebook"})
    assert not res.success and res.error_type == "login_required" and "登入" in res.error_message


def test_the_accounts_tool_remembers_the_pages(monkeypatch):
    from app.tools import social

    kept = {}
    # The layout measured on a real pages list: a heading, the pages, then its own buttons.
    _fake_pages(monkeypatch, "粉絲專頁頁首\n你管理的粉絲專頁\n楊梅好房 範例房屋\n12 則通知\n小言測試頁\n"
                             "建立粉絲專頁\n探索\n")
    monkeypatch.setattr(identity, "remember_pages", lambda p, names, *_a, **_k: kept.setdefault(p, names) or names)
    # 2026-12-04: kept as the owner's Pages only when the page names the account the owner
    # confirmed; otherwise the same list is reported, unconfirmed.
    from app.browser import runtime_router
    from app.safety import action_authorization as aa

    monkeypatch.setattr(aa, "confirmed", lambda p: [{"name": "王小明", "kind": "person"}])
    listed = [{"role": "heading", "name": "你管理的粉絲專頁"}, {"role": "link", "name": "楊梅好房 範例房屋"},
              {"role": "link", "name": "小言測試頁"}, {"role": "button", "name": "建立粉絲專頁"}]
    monkeypatch.setattr(runtime_router, "page_controls",
                        lambda: [{"role": "button", "name": "王小明，在想些什麼？"}] + listed)
    res = social._accounts({"platform": "facebook"})
    assert res.success and res.data["pages"] == ["楊梅好房 範例房屋", "小言測試頁"]
    monkeypatch.setattr(runtime_router, "page_controls",
                        lambda: [{"role": "button", "name": "王小明的大頭貼照"}] + listed)
    kept.clear()
    res = social._accounts({"platform": "facebook"})
    assert res.success and res.data["pages_unconfirmed"] == ["楊梅好房 範例房屋", "小言測試頁"] and not kept
    assert social._accounts({"platform": "threads"}).success


def test_the_counts_as_the_platforms_really_write_them():
    """Measured on real pages (2026-11-05): Facebook 「讚：47人」「2個心情」, Threads
    「124位粉絲」「8.2 萬次最近瀏覽次數」."""
    s = pages.stats_from("讚：47人\n2個心情；查看誰對此傳達了心情\n124位粉絲\n8.2 萬次最近瀏覽次數")
    assert s["totals"]["likes"] == 49 and s["totals"]["followers"] == 124 and s["totals"]["views"] == 82000


def test_a_group_post_that_mentions_comments_is_not_a_comment():
    lines = pages.comments_from('未讀AI咒語公社：" 有人在留言區吵起來 …"45分鐘\n陳志偉回覆林美玲的留言4天前')
    assert [c["line"] for c in lines] == ["陳志偉回覆林美玲的留言4天前"] and lines[0]["ago"] == "4天前"


def test_an_empty_pages_list_has_no_pages():
    """The owner's real list with no page managed: section titles are not page names."""
    real = ("粉絲專頁頁首\n粉絲專頁首頁內容\n你管理的粉絲專頁\n粉絲專頁\n建立粉絲專頁\nMeta Business Suite\n探索\n"
            "Followed Pages\n邀請 23則新通知")
    assert pages.page_names_from(real) == []


def test_the_account_is_read_where_the_page_names_it(monkeypatch):
    """Second live run (2026-12-04): the Pages list names nobody, so the account was always
    「看不出」. The feed's composer names it: read there, for that only. Not confirmed by the
    owner, it is reported as seen and the list is not kept as theirs."""
    from app.browser import runtime_router
    from app.safety import action_authorization as aa
    from app.tools import social

    _fake_pages(monkeypatch, "你管理的粉絲專頁\n小言測試頁\n建立粉絲專頁\n")
    opened = []
    real_execute = runtime_router.execute

    def execute(action, payload, timeout=30):
        if action in ("open_url", "open_url_new_tab"):
            opened.append(payload.get("url"))
        return real_execute(action, payload, timeout)

    monkeypatch.setattr(runtime_router, "execute", execute)
    pages_list = [{"role": "heading", "name": "你管理的粉絲專頁"}, {"role": "link", "name": "小言測試頁"}]
    feed = [{"role": "button", "name": "王小明，在想些什麼？"}]
    monkeypatch.setattr(runtime_router, "page_controls",
                        lambda: feed if opened and opened[-1] == "https://www.facebook.com/me" else pages_list)
    # The composer entry is read from the WHOLE page of the account's own profile (2026-12-05),
    # in the task's own tab on that profile.
    monkeypatch.setattr(runtime_router, "page_census", lambda name=None: {
        "available": True, "complete": True, "controls": feed if opened[-1:] == ["https://www.facebook.com/me"] else []})
    monkeypatch.setattr(social, "_own_profile_address", lambda: (True, True))
    monkeypatch.setattr(identity, "remember_pages", lambda p, names, *_a, **_k: pytest.fail("kept without the owner's word"))
    monkeypatch.setattr(aa, "confirmed", lambda p: [])
    res = social._accounts({"platform": "facebook"})
    assert opened[-1] == "https://www.facebook.com/me"
    assert res.data["account"]["status"] == "seen" and res.data["account"]["seen"] == ["王小明"]
    assert res.data["pages_unconfirmed"] == ["小言測試頁"] and "我的 Facebook 帳號是" in res.summary
    monkeypatch.setattr(aa, "confirmed", lambda p: [{"name": "王小明", "kind": "person"}])
    kept = {}
    monkeypatch.setattr(identity, "remember_pages", lambda p, names, *_a, **_k: kept.setdefault(p, names) or names)
    res = social._accounts({"platform": "facebook"})
    assert res.data["pages"] == ["小言測試頁"] and kept


# ── the account named by its own profile page (2026-12-04, before filling the creation form) ──
def _profile(monkeypatch, title, headings, confirmed):
    from app.browser import runtime_router
    from app.safety import action_authorization as aa
    from app.tools import social

    calls = []

    def read(url, **kw):
        calls.append((url, kw))
        if url.endswith("/me"):
            return {"ok": True, "text": "", "controls": [], "title": title, "url": "https://www.facebook.com/x"}
        return {"ok": True, "text": "你管理的粉絲專頁 建立粉絲專頁", "controls": [], "title": "粉絲專頁 | Facebook"}

    monkeypatch.setattr(pages, "open_and_read", read)
    # A profile not yet naming anyone is read once more, in the same tab (2026-12-05).
    monkeypatch.setattr(pages, "read_here", lambda **kw: read(calls[-1][0]))
    monkeypatch.setattr(social, "PAGE_SETTLE_S", 0.0)
    state = {"page": "list"}

    def controls():
        return [{"role": "heading", "name": h} for h in headings] if calls and calls[-1][0].endswith("/me") else             [{"role": "link", "name": "你的個人檔案"}]

    monkeypatch.setattr(runtime_router, "page_controls", controls)
    monkeypatch.setattr(aa, "confirmed", lambda p: [{"name": n, "kind": "person"} for n in confirmed])
    kept = {}
    monkeypatch.setattr(identity, "remember_pages", lambda p, names, *_a, **_k: kept.setdefault(p, list(names)))
    out = social._accounts({"platform": "facebook"})
    return out, calls, kept


@pytest.mark.parametrize("title, headings, confirmed, status, seen", [
    ("(3) 王小明 | Facebook", ["王小明", "動態消息"], ["王小明"], "ok", ["王小明"]),
    ("王小明 | Facebook", ["王小明"], [], "seen", ["王小明"]),
    ("陳大華 | Facebook", ["陳大華"], ["王小明"], "mismatch", ["陳大華"]),
    ("王小明 | Facebook", [], ["王小明"], "unknown", []),                 # the title alone is not taken
    ("王小明 | Facebook", ["陳大華"], ["王小明"], "unknown", []),          # title and heading disagree
    ("Facebook", ["王小明"], ["王小明"], "unknown", []),
])
def test_the_account_is_named_by_its_own_profile_title_and_heading(monkeypatch, title, headings, confirmed,
                                                                  status, seen):
    out, calls, kept = _profile(monkeypatch, title, headings, confirmed)
    assert calls[1] == ("https://www.facebook.com/me", {"same_tab": True})       # same tab, no new one
    assert out.data["account"]["status"] == status and out.data["account"]["seen"] == seen
    assert bool(kept) is (status == "ok")                                          # only a match is kept
