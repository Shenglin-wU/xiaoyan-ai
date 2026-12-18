"""Phase 4 — the general `calculate` skill (local aggregate statistics).

Characterization tests that lock the behaviour the skill introduces:
  (1) precondition — an explicit aggregation cue AND ≥2 parseable numbers, and
      NOT a paste/routine message (mutual exclusion at the precondition layer);
  (2) the local computation — count/sum/mean/median/min/max match data_analysis,
      the model never hand-calculates;
  (3) mutual exclusivity with every other skill (no intent fight);
  (4) registration as an enabled tier-2 tool-type skill.
"""

from __future__ import annotations

import pytest

from app.agent import data_analysis as da
from app.agent import router
from app.agent.skills import calculate as calc
from app.agent.skills import registry as skill_registry


@pytest.fixture(autouse=True)
def _registry():
    skill_registry._reset_for_tests(autoload=True)
    yield
    skill_registry._reset_for_tests(autoload=True)


# ── (0) the multi-number extractor in the calc engine ───────────────────────
@pytest.mark.parametrize("text,expected", [
    ("35 42 50 28", [35.0, 42.0, 50.0, 28.0]),
    ("35、42 和 50.5萬", [35.0, 42.0, 505000.0]),
    ("1,234 與 5,678", [1234.0, 5678.0]),     # thousands separators preserved
    ("35,42", [35.0, 42.0]),                   # non-grouping comma splits the list
    ("一筆 3.5 一筆 4.2", [3.5, 4.2]),
    ("沒有數字", []),
])
def test_extract_numbers(text, expected):
    assert da.extract_numbers(text) == expected


# ── (1) precondition: aggregation cue + ≥2 numbers ──────────────────────────
@pytest.mark.parametrize("msg", [
    "幫我算這幾個的平均:35 42 50 28",
    "這幾筆的中位數和總和 12,000 8,500 9,300",
    "算一下平均 3.5 4.2 5.1",
    "統計這些 10 20 30",
])
def test_eligible_for_real_calc_requests(msg):
    assert calc._eligible(msg, {}) is True


@pytest.mark.parametrize("msg", [
    "幫我算平均 35",            # only one number -> not a statistic
    "幫我寫一篇貼文",            # no cue, no numbers
    "算稅費 1500萬",            # one number + no aggregation term (domain math, deferred)
    "查台北市大安區實價登錄均價",  # 均價 is not an aggregation cue; no bare numbers
    "每天9點提醒我吃藥",         # a routine (has a digit, but excluded)
])
def test_not_eligible_for_non_calc_requests(msg):
    assert calc._eligible(msg, {}) is False


# ── (2) the computation is correct + local (no hand-calc) ───────────────────
def test_run_computes_aggregate_stats_locally():
    env = calc.run("幫我算這幾個的平均:35 42 50 28", "c1")
    assert env is not None
    stats = env["meta"]["calculation"]
    assert stats == {"count": 4, "sum": 155.0, "mean": 38.75,
                     "median": 38.5, "min": 28.0, "max": 50.0}
    # the friendly message reports the same numbers (no fabricated value)
    msg = env["friendly_message"]
    assert "4 筆" in msg and "155" in msg and "38.75" in msg and "38.5" in msg


def test_run_handles_units_and_separators():
    env = calc.run("這幾筆的總和 12,000 8,500 9,300", "c1")
    assert env["meta"]["calculation"]["sum"] == 29800.0
    assert env["meta"]["calculation"]["count"] == 3


def test_result_survives_presentation_layer():
    # Regression: the friendly reply 「…我幫你算好了：總和 …」must reach the user WHOLE.
    # The 我幫你 filler word once made the formatter eat the numbers (display cut to
    # 「這 3 筆」). End-to-end through _with_conv: every number must be in display_text.
    from app.db import database
    database.init_db()
    env = calc.run("幫我算 35、42、50.5萬 的平均和總和", "c_pres")
    full = router._with_conv(dict(env), "c_pres", understanding={"intent": "calculation"})
    dt = full["display_text"]
    for token in ("總和", "平均", "505,077", "168,359"):
        assert token in dt, f"presentation dropped: {token}\n{dt!r}"


def test_run_returns_none_when_no_usable_numbers():
    # _eligible guards this, but run stays honest if called directly.
    assert calc.run("算個平均吧", "c1") is None


# ── (3) mutual exclusivity: no other skill claims a calc request, and calc ──
#        claims none of theirs.
def test_calc_request_owns_calculate_not_other_skills():
    from app.agent.skills import routine_reminder as routine
    from app.agent.skills import social_image_asset as image
    from app.agent.skills import style_learning_from_paste as paste
    from app.agent.skills import style_learning_from_profile as profile

    msg = "幫我算這幾個的平均:35 42 50 28"
    assert calc._eligible(msg, {}) is True
    assert paste._eligible(msg, {}) is False
    assert profile._eligible(msg, {}) is False
    assert image._eligible(msg, {}) is False
    assert routine._eligible(msg, {}) is False
    # tier-2 router gate agrees; no tier-1 skill claims it either
    from app.agent.skills import router as skill_router
    assert not skill_router.select(
        msg, {"conversation_id": "c1"}, candidates=skill_registry.tier_specs(1)).is_skill
    assert router._task_skill_eligible("calculate", msg, None, None)


def test_calculate_does_not_claim_other_skills_requests():
    for msg in ("幫我寫一篇FB貼文先給我看", "幫我配一張圖",
                "查台北市大安區實價登錄均價", "每天9點提醒我吃藥"):
        assert calc._eligible(msg, {}) is False


# ── (4) registration: enabled, tier-2, tool-type, valid ─────────────────────
def test_registered_as_enabled_tier2_tool():
    spec = skill_registry.get("calculate")
    assert spec is not None and spec.enabled
    assert spec.kind == "tool" and spec.tier == 2
    assert spec.steps.is_valid()
    assert spec in skill_registry.tier_specs(2)
    assert spec not in skill_registry.tier_specs(1)
