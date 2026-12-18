"""Pasted-posts style learning is decided BEFORE every intent interceptor, so a trigger
word inside the pasted articles (停下來 / 每天 / 卡住) can't let interrupt/schedule/
feedback/approval hijack it. Real interrupt/schedule commands still work."""

from __future__ import annotations

import uuid

import pytest

from app.agent import routine_intent as ri
from app.agent import router, style_profile

# a realistic paste: a style cue + pasted articles that HAPPEN to contain the very
# words other interceptors trigger on (每天 / 停下來 / 卡住).
_REAL = ("學習我的貼文風格 以下是我的貼文：\n\n"
         "做房仲每天最花時間的事，有時累了會停下來喝咖啡再繼續帶看\n\n"
         "專案卡住的時候我會先整理思緒，提醒自己別急，慢慢來反而快\n\n"
         "週末我喜歡用影片分享每一筆成交背後的故事，希望能幫到剛入行的人")


@pytest.fixture(autouse=True)
def _clean():
    style_profile.clear_profile()
    yield
    style_profile.clear_profile()


# ── (a) the real long article -> style learning, NOT interrupt / schedule ───
def test_a_real_paste_goes_to_style_not_intercepted():
    # the trigger words ARE present in the content...
    assert "每天" in _REAL and "停下來" in _REAL and "卡住" in _REAL
    # ...but paste-style wins first (it runs before any interceptor in handle_chat)
    assert router._resolve_paste_style_learning(_REAL, "c1") is not None
    conv = "real_" + uuid.uuid4().hex
    env = router.handle_chat(_REAL, conv)
    assert env["meta"]["reason"] == "style_learning_from_paste"      # learned, not hijacked
    assert env.get("status") != "已取消"                              # not an interrupt/cancel
    assert env["meta"]["reason"] != "routine_created"                # not scheduled
    assert style_profile.load_profile().get("sample_count")          # a profile was saved


# ── (b) a real interrupt command is NOT swallowed by paste ──────────────────
def test_b_bare_stop_is_not_paste():
    assert router._resolve_paste_style_learning("停下來", "c1") is None
    assert router._resolve_paste_style_learning("停止", "c1") is None
    assert router._resolve_paste_style_learning("先不要發", "c1") is None


# ── (c) a real schedule command is NOT swallowed by paste; routine still fires ─
def test_c_schedule_command_still_routes_to_routine():
    assert router._resolve_paste_style_learning("每天9點提醒我吃藥", "c1") is None
    assert ri.classify("每天9點提醒我吃藥")["kind"] == "create_daily"


# ── (d) paste N posts -> learns N + style card ──────────────────────────────
def test_d_paste_multiple_learns_n():
    p = ("學我的風格：\n\n今天看了一場很棒的電影真心推薦給大家\n\n"
         "週末去爬山天氣超好心情也跟著好起來\n\n分享一個我最近超愛用的小工具")
    env = router._resolve_paste_style_learning(p, "c1")
    assert env["meta"]["reason"] == "style_learning_from_paste"
    assert env["meta"]["read_post_count"] == 3
    assert env["content_block"]["type"] == "style_analysis"


# ── front placement: the SKILL layer runs before the system interceptors ─────
# (Phase 1/2) The skill layer is dispatched at the very top via _dispatch_skill,
# before any system interceptor (interrupt etc.). The guarantee is unchanged: a
# style-learning paste is decided before anything can hijack it. (Phase 2 moved
# routine into the skill layer, so it is no longer a separate waterfall call.)
def test_skill_dispatch_is_first_in_dispatch():
    import inspect
    src = inspect.getsource(router._execute_turn_decision)
    i_skill = src.find("_dispatch_skill(")
    i_intr = src.find("interrupt_controller.handle(")
    assert i_skill >= 0
    assert i_skill < i_intr
    for fn in (router.handle_chat, router.handle_chat_stream):
        adapter = inspect.getsource(fn)
        assert adapter.count("_execute_turn_core(") == 1
        assert "_dispatch_skill(" not in adapter
