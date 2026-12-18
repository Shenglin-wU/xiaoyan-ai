"""「只要執行使用者指令即可」 / 「看到甚麼最新 開什麼」 (owner, 2026-10-15).

「幫我打開YOUTUBE 我要看最新新聞」 played a news video and then wrote a page of 桃園 news:
最新 / 新聞 made the turn research_only with requested_actions [research], the research
directive demanded verified, cited news, and the freshness gate (Tier A) sent the model
back to web_search. The same held for any site opened to be looked at. And the video was
one the model picked (a TVBS live stream), not the newest one.
"""

from __future__ import annotations

import pytest

from app.agent import freshness, loop, router, understanding

_ON_SCREEN = [
    "幫我打開YOUTUBE 我要看最新新聞",
    "幫我打開 youtube 我要看最新房地產新聞",
    "幫我打開FB 看最新貼文",
    "幫我打開591 看最新物件",
    "打開 Threads 看最新動態",
    "打開Google地圖看最新路況",
    "幫我播放周杰倫最新的歌",
]


@pytest.mark.parametrize("text", _ON_SCREEN)
def test_what_opens_is_the_answer(text):
    u = understanding.understand(text, {})
    assert u["answer_on_screen"] is True
    assert u["requested_actions"] == [], "opening or playing is not research"
    assert not freshness.should_enforce(freshness.classify(text, u))
    assert router._research_directive(u, text) == ""
    assert any("不另外搜尋" in c for c in u["success_conditions"])
    assert any("網站自己的最新排序" in c for c in u["success_conditions"]), "newest is the site's newest"


@pytest.mark.parametrize("text", ["今天有什麼新聞", "幫我查最新房地產新聞"])
def test_a_news_question_still_gets_a_real_search(text):
    u = understanding.understand(text, {})
    assert not u["answer_on_screen"]
    assert freshness.classify(text, u)["tier"] == freshness.TIER_A
    assert router._research_directive(u, text)


@pytest.mark.parametrize("text", ["我想發文 fb 關於最新的房地產新聞 幫我發文",
                                  "打開FB 幫我發文 寫最新的房市消息"])
def test_a_post_is_still_a_post(text):
    u = understanding.understand(text, {})
    assert not u["answer_on_screen"]
    assert "publish" in u["requested_actions"] or u["content_task_level"]


def test_without_newest_there_is_no_newest_rule():
    u = understanding.understand("幫我打開記事本", {})
    assert u["answer_on_screen"] is True
    assert not any("最新" in c for c in u["success_conditions"])


def test_the_prompt_says_so():
    assert "只做使用者要的事" in loop.SYSTEM_PROMPT
    assert "網站自己的最新排序" in loop.SYSTEM_PROMPT


# ── 「看到甚麼最新 開什麼」: the site's own newest-first list ─────────────────────────

from app.agent import site_catalog  # noqa: E402
from app.agent.skills import youtube_play  # noqa: E402


def test_youtube_has_a_newest_first_search():
    url = site_catalog.newest_search_url("youtube", "新聞")
    assert url.startswith("https://www.youtube.com/results?search_query=")
    assert "sp=CAI%253D" in url, "YouTube's own 依上傳日期 sort"
    assert site_catalog.newest_search_url("facebook", "x") == ""


def test_the_loop_is_told_where_the_newest_list_is():
    u = understanding.understand("幫我打開YOUTUBE 我要看最新新聞", {})
    hint = router._newest_hint(u, "幫我打開YOUTUBE 我要看最新新聞")
    assert "sp=CAI%253D" in hint and "不要自己挑" in hint
    assert router._newest_hint(understanding.understand("幫我打開YOUTUBE", {}), "幫我打開YOUTUBE") == ""


def test_the_play_skill_plays_the_newest_from_the_top(monkeypatch):
    seen = {}

    def fake_fetch(query, *, limit=8, timeout=6.0, newest=False):
        seen.update(query=query, newest=newest)
        return [{"video_id": "first", "title": "剛上傳"}, {"video_id": "second", "title": "熱門"}]

    def fake_nav(url, how, query, t, prefix, *, started):
        seen.update(url=url, how=how)
        return {"status": "x"}

    from app.browser import youtube_search
    monkeypatch.setattr(youtube_search, "fetch_results", fake_fetch)
    monkeypatch.setattr(youtube_play, "_navigate_and_reply", fake_nav)
    youtube_play.run("播放最新的新聞", "t-newest")
    assert seen["newest"] is True and seen["query"] == "新聞"
    assert "v=first" in seen["url"], "the top of the newest list, no taste applied"
