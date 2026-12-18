"""Step 4 of the coupling root-fix: the 互搶矩陣 (intent-fight matrix).

One corpus of the sentences that have historically fought each other — pasted posts
whose CONTENT carries 每天 / 停下來 / 發文 / 文案, the learn-style command at the
start / end / middle, single-block vs multi-paragraph pastes, genuine schedule
commands, visual-crawl requests, new-draft requests, and bare interrupts — each
asserted to select the CORRECT skill.

This is the regression net the coupling diagnosis called for: shared vocab/state is
allowed, but if a future change helps one skill and breaks another, a row here turns
red immediately. It also asserts the structural invariant that no two tier-1 skills
are ever eligible at once (so the router never goes ambiguous and never silently
drops to the draft line).
"""

from __future__ import annotations

import pytest

from app.agent import publish_intent, router
from app.agent.skills import registry as skill_registry
from app.agent.skills import router as skill_router
from app.agent.skills import routine_reminder as routine
from app.agent.skills import social_draft_preview as draft
from app.agent.skills import style_learning_from_paste as paste
from app.agent.skills import style_learning_from_profile as profile

# real pasted posts (sentence-like, long enough to be real body)
_A1 = "做房仲，每天最花時間的是帶看跟回訊息，真的很需要耐心"
_A2 = "這週成交一間三房，屋主很爽快，分享一下談判的小心得給大家參考"
_A3 = "週末帶看新案，景觀真的無敵，努力幫每位客戶找到理想的家"
_BODY = f"{_A1}\n\n{_A2}\n\n{_A3}"
# single continuous block (0 newlines) with draft words + 每天 in the content
_SINGLE_BLOCK = (
    "請學習我的文章風格 做房仲，每天最花時間的是帶看，我做了一套房仲AI助手幫同業省時間，"
    "雲端一鍵發文、物調表自動生成、傳單快速製作，歡迎同業一起使用看看")


@pytest.fixture(autouse=True)
def _registry():
    skill_registry._reset_for_tests(autoload=True)
    yield
    skill_registry._reset_for_tests(autoload=True)


def _tier1(msg):
    return skill_router.select(msg, {"conversation_id": "c1"},
                               candidates=skill_registry.tier_specs(1))


# ── (1) tier-1 routing matrix: paste vs routine, never ambiguous ────────────
_TIER1_MATRIX = [
    # pasted-posts style learning — command at start / end / middle, multi & single block
    (f"學習我的風格：\n\n{_BODY}",                     "style_learning_from_paste"),
    (f"{_BODY}\n\n學習我的文章風格",                    "style_learning_from_paste"),
    (f"{_A1}\n\n學習我的風格\n\n{_A2}\n\n{_A3}",        "style_learning_from_paste"),
    (f"首頁 設定\n\n{_BODY}\n\n請學習我的文章風格",      "style_learning_from_paste"),
    (_SINGLE_BLOCK,                                    "style_learning_from_paste"),
    # trap words buried in content must not hijack (interrupt/schedule words inside posts)
    (f"學習我的風格：\n\n做房仲每天最花時間，累了會停下來喝咖啡\n\n專案卡住時先整理思緒\n\n用影片分享成交故事",
     "style_learning_from_paste"),
    # genuine standing-order commands -> routine
    ("每天9點提醒我吃藥",                                "routine_reminder"),
    ("每天早上幫我整理收件匣",                            "routine_reminder"),
    # not a tier-1 skill (handled later / elsewhere)
    ("去FB學我的發文習慣",                               None),   # visual crawl is tier-2
    ("幫我寫一篇關於新青安的貼文先給我看",                  None),   # draft is tier-2
    ("停",                                             None),   # interrupt
]


@pytest.mark.parametrize("msg,expected", _TIER1_MATRIX)
def test_tier1_routing_matrix(msg, expected):
    sel = _tier1(msg)
    if expected is None:
        assert not sel.is_skill, f"{msg!r} unexpectedly claimed by {sel.skill_name}"
    else:
        assert sel.skill_name == expected, f"{msg!r} -> {sel.skill_name} ({sel.reason})"
        assert sel.reason == "single_eligible"   # never ambiguous_no_judge


def test_tier1_never_ambiguous_across_corpus():
    # the structural invariant: at most one tier-1 skill eligible for any message.
    for msg, _ in _TIER1_MATRIX:
        elig = skill_registry.eligible_skills(
            msg, {"conversation_id": "c1"}, candidates=skill_registry.tier_specs(1))
        assert len(elig) <= 1, f"tier-1 ambiguity on {msg!r}: {[s.name for s in elig]}"


# ── (2) tier-2 exclusivity: paste owns its blob; profile/draft own theirs ────
# Use the REAL understanding the stream path builds (router._social_draft_understanding),
# not an injected one — so the matrix reflects actual routing. Tier-2 is dispatched
# sequentially (profile before draft), and the understanding is draft's real gate.
def _real_u(msg):
    return router._social_draft_understanding(msg) or {}


def _draft_u():
    return {"content_task_level": publish_intent.PREVIEW,
            "requested_actions": ["compose", "show_preview"]}


def test_paste_blob_excluded_from_both_tier2_skills():
    # a pasted-posts style-learning blob is neither a visual crawl nor a new draft.
    # Even with a (hypothetical) preview-draft understanding, the paste exclusion in
    # social_draft._eligible short-circuits it — defense in depth.
    for blob in (_SINGLE_BLOCK, f"學習我的風格：\n\n{_BODY}"):
        assert paste._eligible(blob, {}) is True
        assert profile._eligible(blob, {}) is False
        assert not router._task_skill_eligible("social_draft_preview", blob, _draft_u(), object())


def test_visual_crawl_request_owns_profile_not_paste():
    msg = "去FB學我的發文習慣"   # cue, no pasted body
    assert paste._eligible(msg, {}) is False
    assert profile._eligible(msg, {}) is True
    # the real understanding for a crawl request is NOT a preview-draft -> draft skips it
    assert not router._task_skill_eligible("social_draft_preview", msg, _real_u(msg), object())


def test_new_draft_request_owns_draft_not_paste_or_profile():
    msg = "幫我寫一篇關於新青安的貼文先給我看"
    assert paste._eligible(msg, {}) is False
    assert profile._eligible(msg, {}) is False
    # the real understanding for a new-post-preview request IS a preview-draft
    assert router._task_skill_eligible("social_draft_preview", msg, _real_u(msg), object())


def test_direct_image_request_owns_image_not_paste_or_profile_or_draft():
    from app.agent.skills import social_image_asset as image
    msg = "幫我配一張圖"
    assert image._eligible(msg, {}) is True
    assert paste._eligible(msg, {}) is False
    assert profile._eligible(msg, {}) is False
    # a direct image-only ask is not a social-post preview-draft
    assert not router._task_skill_eligible("social_draft_preview", msg, _real_u(msg), object())


def test_calculate_owns_calc_request_not_other_skills():
    from app.agent.skills import calculate as calc
    from app.agent.skills import social_image_asset as image
    msg = "幫我算這幾個的平均:35 42 50 28"
    assert calc._eligible(msg, {}) is True
    # no other skill claims a pure calculation request
    assert paste._eligible(msg, {}) is False
    assert profile._eligible(msg, {}) is False
    assert image._eligible(msg, {}) is False
    assert not _tier1(msg).is_skill          # not a tier-1 (paste/routine) skill
    assert not router._task_skill_eligible("social_draft_preview", msg, _real_u(msg), object())
    assert router._task_skill_eligible("calculate", msg, None, None)


def test_read_document_owns_read_request_not_other_skills():
    from app.agent.skills import calculate as calc
    from app.agent.skills import read_document as rd
    msg = "幫我讀 C:\\Users\\me\\Desktop\\報表.xlsx"
    assert rd._eligible(msg, {}) is True
    assert paste._eligible(msg, {}) is False
    assert profile._eligible(msg, {}) is False
    assert calc._eligible(msg, {}) is False
    assert not _tier1(msg).is_skill
    assert not router._task_skill_eligible("social_draft_preview", msg, _real_u(msg), object())
    assert router._task_skill_eligible("read_document", msg, None, None)


def test_make_table_owns_table_request_not_other_skills():
    from app.agent.skills import calculate as calc
    from app.agent.skills import make_table as mt
    from app.agent.skills import read_document as rd
    msg = "幫我做成excel：\n名稱,數量\n蘋果,12\n香蕉,8"
    assert mt._eligible(msg, {}) is True
    assert paste._eligible(msg, {}) is False
    assert profile._eligible(msg, {}) is False
    assert calc._eligible(msg, {}) is False
    assert rd._eligible(msg, {}) is False
    assert not _tier1(msg).is_skill
    assert router._task_skill_eligible("make_table", msg, None, None)


def test_file_browse_owns_list_request_not_other_skills():
    from app.agent.skills import calculate as calc
    from app.agent.skills import file_browse as fb
    from app.agent.skills import read_document as rd
    msg = "列出我桌面的檔案"
    assert fb._eligible(msg, {}) is True
    assert paste._eligible(msg, {}) is False
    assert profile._eligible(msg, {}) is False
    assert calc._eligible(msg, {}) is False
    assert rd._eligible(msg, {}) is False
    assert not _tier1(msg).is_skill
    assert router._task_skill_eligible("file_browse", msg, None, None)


def test_youtube_play_owns_play_request_not_other_skills():
    from app.agent.skills import calculate as calc
    from app.agent.skills import file_browse as fb
    from app.agent.skills import make_table as mt
    from app.agent.skills import read_document as rd
    from app.agent.skills import youtube_play as yt
    msg = "播周杰倫的稻香"
    assert yt._eligible(msg, {}) is True
    # no other skill claims a 「播 X」request
    assert paste._eligible(msg, {}) is False
    assert profile._eligible(msg, {}) is False
    assert calc._eligible(msg, {}) is False
    assert rd._eligible(msg, {}) is False
    assert mt._eligible(msg, {}) is False
    assert fb._eligible(msg, {}) is False
    assert not _tier1(msg).is_skill
    assert router._task_skill_eligible("youtube_play", msg, None, None)
    # and a file-browse 「看一下…」must NOT be hijacked by youtube_play
    assert yt._eligible("看一下 D:\\work 裡有什麼", {}) is False


def test_read_webpage_owns_url_read_not_other_skills():
    from app.agent.skills import file_browse as fb
    from app.agent.skills import read_document as rd
    from app.agent.skills import read_webpage as rw
    from app.agent.skills import youtube_play as yt
    msg = "讀這個網址在講什麼 https://news.site/article"
    assert rw._eligible(msg, {}) is True
    assert yt._eligible(msg, {}) is False        # not a YouTube play
    assert rd._eligible(msg, {}) is False        # not a local file
    assert fb._eligible(msg, {}) is False
    assert not _tier1(msg).is_skill
    assert router._task_skill_eligible("read_webpage", msg, None, None)
    # a YouTube link is NOT read_webpage (youtube_play owns it)
    assert rw._eligible("播這個 https://youtu.be/x", {}) is False


def test_real_price_query_owns_real_price_not_other_skills():
    from app.agent import target_resolver
    from app.agent.skills import real_price_query as realprice
    from app.agent.skills import social_image_asset as image
    msg = "幫我查實價登錄 桃園市楊梅區中正路附近大樓的成交價"
    u = {"target_resolution": target_resolver.resolve(msg)}
    assert realprice._eligible(msg, {"understanding": u}) is True
    # no other skill claims a real-price query
    assert paste._eligible(msg, {}) is False
    assert profile._eligible(msg, {}) is False
    assert image._eligible(msg, {}) is False
    assert not _tier1(msg).is_skill          # not a tier-1 (paste/routine) skill either
    assert not router._task_skill_eligible("social_draft_preview", msg, u, object())


# ── (3) bare interrupt is not any skill ─────────────────────────────────────
def test_bare_interrupt_is_not_a_skill():
    from app.agent import interrupt_intent
    assert interrupt_intent.classify("停")["kind"] == interrupt_intent.CANCEL
    assert not _tier1("停").is_skill
    assert paste._eligible("停", {}) is False
    assert routine._eligible("停", {}) is False
