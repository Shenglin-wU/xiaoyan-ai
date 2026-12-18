"""Phase 1: the first real skill — style_learning_from_paste — is registered,
selected by the skill router for a genuine paste, and NOT selected (so the
waterfall keeps handling) for schedule/interrupt commands.

Behaviour-preservation of the paste path itself is covered by the existing
test_paste_style_learning / test_paste_style_priority / test_schedule_vs_paste_style
suites (unchanged). This file covers the new selection wiring.
"""

from __future__ import annotations

import uuid

import pytest

from app.agent import router, style_profile
from app.agent.skills import registry as skill_registry
from app.agent.skills import router as skill_router

_P1 = "今天看了一場很棒的電影，真心推薦給大家去看看"
_P2 = "週末去爬山，天氣超好，心情也跟著好起來了"
_P3 = "分享一個我最近超愛用的小工具，省了我好多時間"
_PASTE = f"學我這些貼文的風格：\n\n{_P1}\n\n{_P2}\n\n{_P3}"
# pasted blob whose CONTENT contains the words schedule/interrupt trigger on
_PASTE_WITH_TRAPS = ("學習我的貼文風格 以下是我的貼文：\n\n"
                     "做房仲每天最花時間的是帶看，累了會停下來喝咖啡再繼續\n\n"
                     "專案卡住時我會先整理思緒，提醒自己慢慢來反而快\n\n"
                     "週末我喜歡用影片分享每一筆成交背後的故事")


@pytest.fixture(autouse=True)
def _real_registry():
    # Load the real registered skills (not the isolated empty registry).
    skill_registry._reset_for_tests(autoload=True)
    style_profile.clear_profile()
    yield
    style_profile.clear_profile()
    skill_registry._reset_for_tests(autoload=True)


def test_skill_is_registered_and_enabled():
    spec = skill_registry.get("style_learning_from_paste")
    assert spec is not None and spec.enabled
    assert skill_registry.executor_for(spec) is not None


def test_router_selects_paste_skill_for_real_paste():
    sel = skill_router.select(_PASTE, {"conversation_id": "c1"})
    assert sel.is_skill
    assert sel.skill_name == "style_learning_from_paste"


def test_router_selects_skill_even_with_trap_words_in_content():
    # The anti-intent-fight guarantee at the routing layer: schedule/interrupt are
    # not even candidates, so 每天/停下來/卡住 in the body cannot hijack it.
    sel = skill_router.select(_PASTE_WITH_TRAPS, {"conversation_id": "c1"})
    assert sel.skill_name == "style_learning_from_paste"


@pytest.mark.parametrize("cmd", [
    "學習我的風格",          # the known-good baseline
    "請學習我的文章風格",     # the reported-broken wording (請 + 文章)
    "學我的發文風格",
    "分析我的文筆",
    "幫我抓出我平常的文筆",
    "學習一下我的寫作風格",
])
def test_paste_precondition_robust_to_wording(cmd):
    # The precondition is an INTENT cue (learn-style / analyse-writing) + enough
    # pasted body — small wording changes (請/文章/發文/文筆) must not drop it, and a
    # 停下來 inside the body must not let interrupt grab it.
    paste = f"{cmd}：\n\n{_P1}\n\n{_P2}\n\n{_P3}"
    sel = skill_router.select(paste, {"conversation_id": "c1"})
    assert sel.skill_name == "style_learning_from_paste"


def test_router_does_not_select_paste_for_bare_schedule_command():
    # A bare schedule command must not be claimed by the PASTE skill. (Phase 2: it
    # is claimed by the routine_reminder skill instead — see test_skill_routine.)
    sel = skill_router.select("每天9點提醒我吃藥", {"conversation_id": "c1"})
    assert sel.skill_name != "style_learning_from_paste"


def test_router_does_not_select_for_bare_stop():
    sel = skill_router.select("停下來", {"conversation_id": "c1"})
    assert not sel.is_skill


def test_router_does_not_select_paste_for_crawl_command_without_body():
    # "去FB學我的發文習慣" has the cue but NO pasted body. Per the mutually-exclusive
    # preconditions (有貼內容走貼文字 / 沒貼內容走視覺), the paste skill must NOT claim it;
    # the visual-crawl skill (style_learning_from_profile) owns the no-content path.
    sel = skill_router.select("去FB學我的發文習慣", {"conversation_id": "c1"})
    assert sel.skill_name == "style_learning_from_profile"


def test_handle_chat_routes_paste_through_skill_layer():
    conv = "skill_" + uuid.uuid4().hex
    env = router.handle_chat(_PASTE_WITH_TRAPS, conv)
    assert env["meta"]["reason"] == "style_learning_from_paste"
    assert env.get("content_blocks")
    assert style_profile.load_profile().get("sample_count") == 3


# --- command position + web-copy noise robustness (cue at start/end, leading chrome) --

def _tier1():
    return skill_registry.tier_specs(1)


def test_paste_with_leading_chrome_and_trailing_command_routes_to_paste():
    # The reported bug: leading web-copy chrome ('首頁 設定') + the command at the END.
    # Must route to style_learning_from_paste, NOT fall through to a draft.
    msg = f"首頁 設定\n\n{_P1}\n\n{_P2}\n\n{_P3}\n\n學習我的風格"
    sel = skill_router.select(msg, {"conversation_id": "c1"}, candidates=_tier1())
    assert sel.skill_name == "style_learning_from_paste"
    # the chrome line and the command line are stripped — only the 3 real posts remain
    posts = router._split_pasted_posts(msg)
    assert len(posts) == 3
    assert all("首頁" not in p and "學習我的風格" not in p for p in posts)


@pytest.mark.parametrize("msg", [
    f"學習我的風格：\n\n{_P1}\n\n{_P2}\n\n{_P3}",          # cue at START
    f"{_P1}\n\n{_P2}\n\n{_P3}\n\n學習我的風格",            # cue at END
    f"{_P1}\n\n學習我的風格\n\n{_P2}\n\n{_P3}",            # cue in the MIDDLE
    f"首頁 設定 搜尋\n{_P1}\n{_P2}\n{_P3}\n學習我的風格",    # chrome + cue at END
])
def test_cue_position_independent_routes_to_paste(msg):
    sel = skill_router.select(msg, {"conversation_id": "c1"}, candidates=_tier1())
    assert sel.skill_name == "style_learning_from_paste"


def test_real_post_mentioning_style_word_is_not_stripped():
    # A genuine post that happens to mention 風格 (no learn-style verb) must survive.
    msg = f"{_P1}\n\n我最近愛上這種穿搭風格\n\n{_P3}\n\n學習我的風格"
    posts = router._split_pasted_posts(msg)
    assert any("穿搭風格" in p for p in posts)
    assert all("學習我的風格" != p for p in posts)


def test_write_new_post_request_is_not_paste_style_learning():
    # Producing NEW content ('幫我寫一篇關於X') is a draft, not learning existing posts.
    for draft in ("幫我寫一篇關於新青安的貼文", "幫我寫一篇母親節貼文", "寫一篇關於房市的文章"):
        sel = skill_router.select(draft, {"conversation_id": "c1"}, candidates=_tier1())
        assert sel.skill_name != "style_learning_from_paste"
