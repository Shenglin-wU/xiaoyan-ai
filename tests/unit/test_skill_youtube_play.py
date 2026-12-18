"""SKILL youtube_play — 「播 X」用網址直接打開 YouTube,不靠視覺。

鎖住:
  (1) build_target 純函式:播/播放 X -> YouTube 搜尋網址;YouTube 連結 -> 直接開;
      高精準 — 直播/轉播/主播/聽說…/看天氣 等都不誤觸發。
  (2) 互斥:排除 calc/read_document/make_table/file_browse/paste/routine。
  (3) run() 用網址呼叫 browser_navigate(不視覺點擊),回 meta.reason=youtube_play。
  (4) 註冊為 enabled tier-2 tool 型 skill。
"""

from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import quote_plus

import pytest

from app.agent import router
from app.agent.skills import registry as skill_registry
from app.agent.skills import youtube_play as yt
from app.voice import transcript_filter


@pytest.fixture(autouse=True)
def _registry():
    from app.db import database
    database.init_db()
    skill_registry._reset_for_tests(autoload=True)
    yield
    skill_registry._reset_for_tests(autoload=True)


# ── (1) build_target: keyword -> search URL, link -> direct ─────────────────
@pytest.mark.parametrize("msg,query", [
    ("播周杰倫的稻香", "周杰倫的稻香"),
    ("播放五月天", "五月天"),
    ("放一首告白氣球", "告白氣球"),
    ("聽周杰倫的歌", "周杰倫"),
    ("幫我播 lofi 音樂", "lofi 音樂"),
])
def test_build_target_keyword_to_search_url(msg, query):
    t = yt.build_target(msg)
    assert t is not None and t["kind"] == "search"
    assert t["query"] == query
    assert t["url"] == "https://www.youtube.com/results?search_query=" + quote_plus(query)


def test_build_target_youtube_link_opens_directly():
    t = yt.build_target("https://youtu.be/dQw4w9WgXcQ")
    assert t is not None and t["kind"] == "url"
    assert t["url"] == "https://youtu.be/dQw4w9WgXcQ"
    t2 = yt.build_target("播 https://www.youtube.com/watch?v=abc123")
    assert t2["kind"] == "url" and "watch?v=abc123" in t2["url"]


@pytest.mark.parametrize("msg", [
    "聽說你會做表格",          # 聽 but no media word -> not a play command
    "看天氣",                  # 看 but no media word
    "直播主很紅",              # 直播 mid-word, cue not at the imperative start
    "轉播一下比賽",            # 轉播, not a cue
    "新聞主播很專業",          # 主播, not a command
    "https://example.com/x",   # a bare non-YouTube link is not this skill's job
    "幫我寫一篇貼文",          # unrelated
    # B-fix: stripping the nav prefix must NOT open a false-trigger hole —
    "去youtube直播",           # 「去開直播」 is broadcasting, not a play command
    "去散步",                  # nav verb but no platform -> nothing stripped, no cue
])
def test_build_target_does_not_false_trigger(msg):
    assert yt.build_target(msg) is None


# ── B-fix: 「去/上/打開 + 平台 + 播放 X」is claimed (no drop to the visual loop) ──
@pytest.mark.parametrize("msg,query,vague", [
    ("去YOUTUBE播放音樂", "音樂", True),       # nav prefix + bare category -> list
    ("去 YouTube 播放音樂", "音樂", True),
    ("打開YouTube播音樂", "音樂", True),
    ("上youtube聽歌", "歌", True),
    ("去YOUTUBE播放周杰倫", "周杰倫", False),   # nav prefix + concrete title -> play it
    ("去油管播五月天", "五月天", False),
])
def test_nav_prefix_is_claimed(msg, query, vague):
    t = yt.build_target(msg)
    assert t is not None and t["kind"] == "search", msg
    assert t["query"] == query
    assert t["vague"] is vague


# ── B-fix: bare 「播放音樂」(no concrete title) -> LIST options, not None ───────
@pytest.mark.parametrize("msg", ["播放音樂", "播音樂", "放點音樂", "去YOUTUBE播放音樂"])
def test_bare_music_category_lists_not_none(msg):
    t = yt.build_target(msg)
    assert t is not None and t["vague"] is True, msg   # vague -> run() lists to pick
    assert yt._eligible(msg, {}) is True


def test_nav_prefix_claim_is_eligible_end_to_end():
    msg = "去YOUTUBE播放音樂"
    assert yt._eligible(msg, {}) is True
    assert router._task_skill_eligible("youtube_play", msg, None, None)


@pytest.mark.parametrize("msg,query", [
    ("幫我開啟YouTube播放熱血音樂", "熱血音樂"),
    ("開啟 YouTube 撥放搖滾音樂", "搖滾音樂"),
    ("打開 YouTube 熱血音樂", "熱血音樂"),
    ("開 youtube 熱飯音樂", "熱血音樂"),
    ("上 YouTube 放鬆的歌", "放鬆的歌"),
    # 「隨機」 leaves the choice to 小言; it is not a search keyword.
    ("幫我打開YOUTUBE 隨機播放一首音樂", "音樂"),
    ("YouTube 播放隨機音樂", "音樂"),
    ("YT 播放 lofi music", "lofi music"),
])
def test_voice_style_open_youtube_play_routes_to_search(msg, query):
    t = yt.build_target(msg)
    assert t is not None and t["kind"] == "search"
    assert t["query"] == query
    assert yt._eligible(msg, {}) is True


def test_open_youtube_without_media_query_is_not_youtube_play():
    assert yt.build_target("打開 YouTube") is None
    assert yt.build_target("YouTube") is None


def test_cloud_stt_han_spacing_still_uses_youtube_fast_route():
    message = transcript_filter.normalize_domain_terms(
        "打 開 YouTube ， 音 樂 。"
    )
    target = yt.build_target(message)

    assert message == "打開 YouTube，音樂。"
    assert target is not None
    assert target["kind"] == "search"
    assert target["query"] == "音樂"
    assert target["vague"] is True
    assert yt._eligible(message, {}) is True


# ── (2) mutual exclusion ────────────────────────────────────────────────────
def test_play_request_owns_it_not_other_skills():
    from app.agent.skills import calculate as calc
    from app.agent.skills import file_browse as fb
    from app.agent.skills import make_table as mt
    from app.agent.skills import read_document as rd
    msg = "播周杰倫的稻香"
    assert yt._eligible(msg, {}) is True
    assert calc._eligible(msg, {}) is False
    assert rd._eligible(msg, {}) is False
    assert mt._eligible(msg, {}) is False
    assert fb._eligible(msg, {}) is False
    assert router._task_skill_eligible("youtube_play", msg, None, None)


def test_file_browse_phrase_is_not_youtube():
    # 「看一下 D:\work 裡有什麼」is file_browse, never youtube_play.
    msg = "看一下 D:\\work 裡有什麼"
    from app.agent.skills import file_browse as fb
    assert fb._eligible(msg, {}) is True
    assert yt._eligible(msg, {}) is False


# ── (1b) specific vs vague classifier + music intent ────────────────────────
@pytest.mark.parametrize("q,vague", [
    ("周杰倫的稻香", False), ("五月天", False), ("告白氣球", False),
    ("適合上班的音樂", True), ("讀書音樂", True), ("lofi", True), ("歌單", True),
    ("純音樂", True), ("音樂", True), ("放鬆的歌", True),
])
def test_is_vague_query(q, vague):
    assert yt.is_vague_query(q) is vague


def test_has_music_intent():
    assert yt.has_music_intent("適合上班的音樂") is True
    assert yt.has_music_intent("周杰倫的歌") is True
    assert yt.has_music_intent("周杰倫的稻香") is False   # a title, no music word


# ── (3) run(): play first/best by URL; list for vague; honest fallback ───────
def _capture_navigate(monkeypatch):
    calls = {}
    from app.agent import executor

    def _fake_run_tool(name, payload, confirmed=False):
        calls["name"] = name
        calls["payload"] = payload
        return SimpleNamespace(success=True, error_type=None)
    monkeypatch.setattr(executor, "run_tool", _fake_run_tool)
    return calls


def _stub_results(monkeypatch, results):
    from app.browser import youtube_search
    monkeypatch.setattr(youtube_search, "fetch_results", lambda q, **k: list(results))


def test_run_plays_best_when_resolved(monkeypatch):
    _stub_results(monkeypatch, [{"video_id": "AAAAAAAAAAA", "title": "稻香", "length_seconds": 240}])
    calls = _capture_navigate(monkeypatch)
    env = yt.run("播周杰倫的稻香", "c1")
    assert calls["payload"]["url"] == "https://www.youtube.com/watch?v=AAAAAAAAAAA&autoplay=1"
    assert env["meta"]["mode"] == "play_first"
    assert "直接播" in env["friendly_message"]


def test_a_vague_request_is_played_not_listed(monkeypatch):
    # 「隨機播放一首流行音樂」 was answered with a list; the owner: 「你不用問我要哪一首」.
    cands = [{"video_id": f"VID{i:08d}", "title": f"上班音樂{i}", "length_seconds": 3600}
             for i in range(5)]
    _stub_results(monkeypatch, cands)
    calls = _capture_navigate(monkeypatch)
    env = yt.run("播放適合上班的音樂", "c_vague_play")
    assert env["meta"]["mode"] == "play_first"
    assert "換一首" in env["friendly_message"]
    assert calls, "something was played"


def test_run_lists_only_when_asked_to_choose(monkeypatch):
    from app.db import database
    cands = [{"video_id": f"VID{i:08d}", "title": f"上班音樂{i}", "length_seconds": 3600}
             for i in range(5)]
    _stub_results(monkeypatch, cands)
    calls = _capture_navigate(monkeypatch)
    env = yt.run("播放適合上班的音樂，列出幾個選項給我選", "c_vague")
    assert env["meta"]["mode"] == "list" and env["meta"]["count"] == 5
    assert "要播第幾個" in env["friendly_message"]
    assert "上班音樂0" in env["friendly_message"]
    assert "name" not in calls           # NOTHING navigated — it stopped to ask
    ts = database.get_task_state("c_vague")
    assert len(ts["youtube_candidates"]) == 5


def test_run_pick_plays_selected(monkeypatch):
    from app.db import database
    ts = database.get_task_state("c_pick") or {}
    ts["youtube_candidates"] = [{"video_id": "FIRST111111", "title": "一"},
                                {"video_id": "SECOND22222", "title": "二"}]
    database.save_task_state("c_pick", ts)
    calls = _capture_navigate(monkeypatch)
    env = yt.run_pick("c_pick", "播第2個")
    assert env["meta"]["mode"] == "play_pick"
    assert calls["payload"]["url"] == "https://www.youtube.com/watch?v=SECOND22222&autoplay=1"
    # the pending list is cleared after the pick
    assert not (database.get_task_state("c_pick") or {}).get("youtube_candidates")


def test_run_pick_none_when_no_pending_list():
    assert yt.run_pick("c_empty", "播第2個") is None


# ── B-fix-2: 「第二個」(Chinese numeral) picks via the DIRECT watch URL, not vision ──
@pytest.mark.parametrize("msg,idx", [
    ("第二個", 1), ("第2個", 1), ("播第二個", 1), ("二", 1), ("第二支", 1),
    ("第三首", 2), ("第五個", 4), ("3", 2),
])
def test_resolve_pick_chinese_numerals(msg, idx):
    cands = [{"video_id": f"VID{i}", "title": f"音樂{i}"} for i in range(1, 6)]
    pick = yt.resolve_pick(msg, cands)
    assert pick is not None and pick["video_id"] == f"VID{idx + 1}", msg


def test_resolve_pick_out_of_range_or_unclear_is_none():
    cands = [{"video_id": "A", "title": "一"}, {"video_id": "B", "title": "二"}]
    assert yt.resolve_pick("第九個", cands) is None      # out of range
    assert yt.resolve_pick("隨便啦", cands) is None       # not a pick


def test_run_pick_chinese_numeral_uses_direct_url(monkeypatch):
    # The exact reported failure: 「第二個」after a list must play the 2nd candidate by
    # URL (watch?v=<id>&autoplay=1) in ONE navigate — never the visual loop.
    from app.db import database
    ts = database.get_task_state("c_cn") or {}
    ts["youtube_candidates"] = [{"video_id": "FIRST111111", "title": "一"},
                                {"video_id": "SECOND22222", "title": "二"},
                                {"video_id": "THIRD333333", "title": "三"}]
    database.save_task_state("c_cn", ts)
    calls = _capture_navigate(monkeypatch)
    env = yt.run_pick("c_cn", "第二個")
    assert env is not None and env["meta"]["mode"] == "play_pick"
    assert calls["name"] == "browser_navigate"                       # URL path, not vision
    assert calls["payload"]["url"] == "https://www.youtube.com/watch?v=SECOND22222&autoplay=1"
    assert env["meta"]["tool_loop"] is False                         # deterministic, no loop
    assert not (database.get_task_state("c_cn") or {}).get("youtube_candidates")


def test_run_degrades_to_search_when_no_candidates(monkeypatch):
    _stub_results(monkeypatch, [])
    calls = _capture_navigate(monkeypatch)
    env = yt.run("播周杰倫的稻香", "c1")
    assert calls["payload"]["url"].startswith("https://www.youtube.com/results?search_query=")
    assert env["meta"]["mode"] == "search_fallback"
    assert "沒抓到" in env["friendly_message"]


def test_run_reports_failure_honestly(monkeypatch):
    from app.agent import executor
    _stub_results(monkeypatch, [])
    monkeypatch.setattr(executor, "run_tool",
                        lambda *a, **k: SimpleNamespace(success=False, error_type="browser_unavailable"))
    env = yt.run("播五月天", "c1")
    assert env["meta"]["reason"] == "youtube_play_failed"
    assert env["status"] != "已完成"


# ── (3b) the STREAM path routes 「播 X」to youtube_play too (not the loop) ────
def test_stream_path_routes_play_to_youtube(monkeypatch):
    import json

    from app.agent import executor
    _stub_results(monkeypatch, [])            # no network; degrade to search page
    monkeypatch.setattr(
        router,
        "select_provider",
        lambda: (_ for _ in ()).throw(
            AssertionError("deterministic YouTube route probed the AI provider")),
    )
    monkeypatch.setattr(executor, "run_tool",
                        lambda *a, **k: SimpleNamespace(success=True, error_type=None))
    frames = list(router.handle_chat_stream("播周杰倫的稻香"))
    evs = [json.loads(f[6:].strip()) for f in frames if f.startswith("data: ")]
    res = next(e["result"] for e in evs if e.get("event") == "result")
    assert res["meta"]["reason"] == "youtube_play"


# ── (4) registration ────────────────────────────────────────────────────────
def test_registered_as_enabled_tier2_tool():
    spec = skill_registry.get("youtube_play")
    assert spec is not None and spec.enabled
    assert spec.kind == "tool" and spec.tier == 2 and spec.steps.is_valid()
    assert spec in skill_registry.tier_specs(2)
    assert spec not in skill_registry.tier_specs(1)
