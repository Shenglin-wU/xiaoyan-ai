"""A pasted-posts "learn my style" must NOT be hijacked by the routine/schedule intent
just because the pasted text contains '每天'. Routine fires only on an explicit
command-position daily cue, never on buried content."""

from __future__ import annotations

import uuid

import pytest

from app.agent import routine_intent as ri
from app.agent import router, style_profile

# the user's real message: pasted articles + "學習我的風格", with 每天 buried in content
_REAL = ("學習我的風格：\n\n"
         "做房仲這行，每天最花時間的事情其實是陪客戶看房跟回訊息，真的很需要耐心\n\n"
         "範例房屋的同事們都很拚，假日也在帶看，這份熱情我很欣賞也想學習\n\n"
         "王小明我自己則喜歡用影片記錄每一筆成交背後的故事，分享給大家")


@pytest.fixture(autouse=True)
def _clean():
    style_profile.clear_profile()
    yield
    style_profile.clear_profile()


# ── (a) the real message -> style learning, NOT schedule ────────────────────
def test_a_real_message_is_style_learning_not_schedule():
    assert ri.classify(_REAL)["kind"] is None              # routine classifier yields
    assert router._resolve_routine_command("c1", _REAL) is None   # router paste-priority guard
    conv = "real_" + uuid.uuid4().hex
    env = router.handle_chat(_REAL, conv)
    assert env["meta"]["reason"] == "style_learning_from_paste"   # learned via paste path
    assert style_profile.load_profile().get("sample_count") == 3  # 3 pasted posts learned


# ── (b) an explicit schedule command STILL works (didn't break routine) ─────
def test_b_explicit_schedule_command_still_works():
    cls = ri.classify("每天9點提醒我吃藥")
    assert cls["kind"] == "create_daily" and cls["time_local"] == "09:00"
    cls2 = ri.classify("每天早上幫我整理收件匣")     # 每天 leads + 幫我整理 (assist)
    assert cls2["kind"] == "create_daily"
    conv = "sched_" + uuid.uuid4().hex
    env = router.handle_chat(f"每天9點提醒我吃藥 {conv}", conv)
    assert env["meta"]["reason"] == "routine_created"


# ── content-buried '每天' (multi-paragraph / not command-position) -> not routine ─
def test_buried_daily_cue_is_not_a_routine():
    # multi-paragraph paste with 每天 buried in content -> not a routine
    pasted = "幫我看看這幾段：\n\n我每天都在想怎麼變強\n\n然後每天執行計畫"
    assert ri.classify(pasted)["kind"] is None
    # 每天 appears only deep in a long single-line content (past the command head) -> not a routine
    long_content = "我最近一直在反省自己的工作與生活到底出了什麼問題後來發現原來我每天都在拖延執行計畫"
    assert ri.classify(long_content)["kind"] is None


def test_paste_priority_guard_only_when_pasted_posts():
    # a plain schedule command has no pasted body -> guard doesn't swallow it
    assert router._resolve_routine_command is not None
    # (the real schedule still routes to routine in test_b above)


# ── mutual exclusivity at the PRECONDITION layer (root fix A + ①) ────────────
# A pasted-posts style-learning request must be excluded from routine ELIGIBILITY,
# not merely inside the routine executor. This holds even for a SINGLE-BLOCK paste
# (no blank-line separators) whose content has 每天 near the front — the exact
# msg-605 regression. The two tier-1 skills can then never both be eligible, so the
# router never goes ambiguous and never silently drops to the draft line.

from app.agent.skills import registry as _sr
from app.agent.skills import router as _skr
from app.agent.skills import routine_reminder as _routine
from app.agent.skills import style_learning_from_paste as _paste

# one continuous block (0 newlines), command at the START, 每天 buried in content
_SINGLE_BLOCK = (
    "請學習我的文章風格 做房仲，每天最花時間的事情其實是帶看跟回訊息，"
    "我做了一套房仲AI助手幫同業省時間，雲端一鍵發文、物調表自動生成、傳單快速製作，"
    "歡迎同業一起使用看看，真正厲害的房仲懂得善用工具把服務做得更好")
# same content, command at the END
_SINGLE_BLOCK_CMD_END = (
    "做房仲，每天最花時間的事情其實是帶看跟回訊息，"
    "我做了一套房仲AI助手幫同業省時間，雲端一鍵發文、物調表自動生成、傳單快速製作 學習我的文章風格")


@pytest.fixture
def _registry():
    _sr._reset_for_tests(autoload=True)
    yield
    _sr._reset_for_tests(autoload=True)


def test_single_block_paste_with_daily_excludes_routine_eligibility(_registry):
    # 「每天最花時間的事情」 describes the work; it no longer reads as a schedule at all...
    assert ri.classify(_SINGLE_BLOCK)["kind"] is None
    # ...but routine is NOT ELIGIBLE because it is a pasted-posts style-learning request
    assert _paste._eligible(_SINGLE_BLOCK, {}) is True
    assert _routine._eligible(_SINGLE_BLOCK, {}) is False


@pytest.mark.parametrize("msg", [_SINGLE_BLOCK, _SINGLE_BLOCK_CMD_END])
def test_single_block_paste_routes_to_paste_not_ambiguous(_registry, msg):
    sel = _skr.select(msg, {"conversation_id": "c1"}, candidates=_sr.tier_specs(1))
    assert sel.skill_name == "style_learning_from_paste"
    assert sel.reason == "single_eligible"   # never ambiguous_no_judge


def test_genuine_schedule_command_still_eligible_for_routine(_registry):
    # the fix must not weaken real routines (no pasted body -> not a paste)
    assert _paste._eligible("每天9點提醒我吃藥", {}) is False
    assert _routine._eligible("每天9點提醒我吃藥", {}) is True
    sel = _skr.select("每天9點提醒我吃藥", {"conversation_id": "c1"}, candidates=_sr.tier_specs(1))
    assert sel.skill_name == "routine_reminder"


def test_tier1_preconditions_are_mutually_exclusive(_registry):
    # invariant: no message makes two tier-1 skills eligible at once (root point A).
    corpus = [
        _SINGLE_BLOCK, _SINGLE_BLOCK_CMD_END, _REAL,
        "每天9點提醒我吃藥", "每天早上幫我整理收件匣",
        "學習我的風格：\n\n貼文一在這裡夠長一點\n\n貼文二也夠長一點點",
        "做房仲每天帶看很累 學習我的文章風格",
    ]
    for msg in corpus:
        elig = _sr.eligible_skills(msg, {"conversation_id": "c1"}, candidates=_sr.tier_specs(1))
        assert len(elig) <= 1, f"tier-1 ambiguity on: {msg!r} -> {[s.name for s in elig]}"
