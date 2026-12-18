"""Phase 3: real_price_query is the tool-type, network/browser-backed skill. Its
precondition mirrors the legacy router selection (understanding.target_resolution.
task_type == "real_price_query") EXACTLY; the EXECUTION (page lock / web_task_entry /
form agent) stays in router._run_real_price_query.

End-to-end execution behaviour is locked by test_real_price_lock_and_message and the
real_price_agent / query_form_agent suites (unchanged). This file covers the skill
wiring + precondition equivalence + mutual exclusivity.
"""

from __future__ import annotations

import pytest

from app.agent import router, target_resolver
from app.agent.skills import real_price_query as rp
from app.agent.skills import registry as skill_registry
from app.agent.skills import social_image_asset as image
from app.agent.skills import style_learning_from_paste as paste
from app.agent.skills import style_learning_from_profile as profile

_RP_MSG = "幫我查實價登錄 桃園市楊梅區中正路附近大樓的成交價"


@pytest.fixture(autouse=True)
def _registry():
    skill_registry._reset_for_tests(autoload=True)
    yield
    skill_registry._reset_for_tests(autoload=True)


def _u(task_type):
    return {"target_resolution": {"task_type": task_type}}


def test_skill_registered_tool_type_tier2():
    spec = skill_registry.get("real_price_query")
    assert spec is not None and spec.enabled
    assert spec.kind == "tool" and spec.tier == 2


# ── precondition EXACTLY mirrors understanding.target_resolution.task_type ────
def test_eligible_only_for_real_price_task_type():
    assert rp._eligible(_RP_MSG, {"understanding": _u("real_price_query")}) is True
    assert rp._eligible(_RP_MSG, {"understanding": _u("social_post")}) is False
    assert rp._eligible(_RP_MSG, {"understanding": _u("general")}) is False
    assert rp._eligible(_RP_MSG, {"understanding": {}}) is False
    assert rp._eligible(_RP_MSG, {}) is False


def test_eligibility_matches_target_resolver_on_real_price_message():
    # the deterministic resolver classifies this message as real_price_query...
    resolved = target_resolver.resolve(_RP_MSG)
    assert resolved.get("task_type") == "real_price_query"
    # ...and the skill is eligible under that understanding (mirrors the router guard)
    assert rp._eligible(_RP_MSG, {"understanding": {"target_resolution": resolved}}) is True


# ── mutual exclusivity: a real-price query is no other skill ─────────────────
def test_real_price_message_excludes_other_skills():
    assert paste._eligible(_RP_MSG, {}) is False
    assert profile._eligible(_RP_MSG, {}) is False
    assert image._eligible(_RP_MSG, {}) is False
    assert not router._task_skill_eligible("routine_reminder", _RP_MSG, {}, object())
    # social_draft needs a preview-draft understanding; a real-price query is not one
    assert not router._task_skill_eligible(
        "social_draft_preview", _RP_MSG, {"target_resolution": {"task_type": "real_price_query"}},
        object())


def test_real_price_understanding_does_not_make_paste_or_image_eligible():
    # even carrying the real-price understanding, the message is not a paste/image ask
    ctx = {"understanding": _u("real_price_query")}
    assert paste._eligible(_RP_MSG, ctx) is False
    assert image._eligible(_RP_MSG, ctx) is False
