"""Phase 0 SKILL skeleton tests.

These cover the data structures, the registry's enabled/precondition gating, and
the router's selection algorithm — INCLUDING the property that solves the intent
fight: skills with mutually-exclusive preconditions are never compared, and any
genuine ambiguity falls back to the general loop instead of guessing.

Phase 0 is not wired into app/agent/router.py; a separate test asserts that.
"""

import pytest

from app.agent.skills import registry as skill_registry
from app.agent.skills.router import GENERAL, Selection, select
from app.agent.skills.spec import (DETERMINISTIC, TOOL_LOOP, Inputs,
                                    Preconditions, Safety, SkillSpec, Steps)


@pytest.fixture(autouse=True)
def _clean_registry():
    # Isolated empty registry for these structural tests; restore the REAL
    # registered skills on teardown so later tests (and handle_chat) are not
    # left with an empty skill registry regardless of run order.
    skill_registry._reset_for_tests()
    yield
    skill_registry._reset_for_tests(autoload=True)


def _skill(name, *, enabled=True, custom=None, steps=None, priority=50,
           intent="do a thing"):
    return SkillSpec(
        name=name,
        intent_description=intent,
        steps=steps or Steps.deterministic(f"run_{name}"),
        preconditions=Preconditions(custom=custom),
        enabled=enabled,
        priority_hint=priority,
    )


# --- spec value types -------------------------------------------------------

def test_steps_validity():
    assert Steps.deterministic("h").is_valid()
    assert not Steps(kind=DETERMINISTIC, handler="").is_valid()
    assert Steps.tool_loop(["browser_navigate"]).is_valid()
    assert Steps.tool_loop().is_valid()
    assert not Steps(kind="nonsense").is_valid()


def test_preconditions_default_holds_and_custom():
    assert Preconditions().holds("anything")
    pre = Preconditions(custom=lambda m, ctx: "yes" in m)
    assert pre.holds("yes please")
    assert not pre.holds("no")


def test_preconditions_bad_predicate_is_safe():
    pre = Preconditions(custom=lambda m, ctx: 1 / 0)  # raises
    assert pre.holds("x") is False


def test_safety_is_declaration_only_defaults_low():
    s = Safety()
    assert s.risk == "low"
    assert s.external_side_effect is False
    assert s.requires_confirmation is False


def test_disabled_skill_is_never_eligible():
    sk = _skill("disabled_one", enabled=False)
    assert sk.is_eligible("matches") is False


def test_eligible_requires_valid_steps():
    sk = SkillSpec(name="bad", intent_description="x",
                   steps=Steps(kind=DETERMINISTIC, handler=""), enabled=True)
    assert sk.is_eligible("anything") is False


# --- registry ---------------------------------------------------------------

def test_registry_register_get_and_enabled_filter():
    a = _skill("a", enabled=True)
    b = _skill("b", enabled=False)
    skill_registry.register(a)
    skill_registry.register(b)
    assert skill_registry.get("a") is a
    assert {s.name for s in skill_registry.enabled_specs()} == {"a"}


def test_registry_rejects_duplicate():
    skill_registry.register(_skill("dup"))
    with pytest.raises(ValueError):
        skill_registry.register(_skill("dup"))


def test_eligible_skills_applies_preconditions():
    skill_registry.register(_skill("has_cue", custom=lambda m, ctx: "cue" in m))
    skill_registry.register(_skill("always"))
    got = {s.name for s in skill_registry.eligible_skills("with cue")}
    assert got == {"has_cue", "always"}
    got2 = {s.name for s in skill_registry.eligible_skills("nothing here")}
    assert got2 == {"always"}


# --- router selection -------------------------------------------------------

def test_select_no_eligible_falls_back():
    skill_registry.register(_skill("x", custom=lambda m, ctx: False))
    sel = select("anything")
    assert isinstance(sel, Selection)
    assert sel.fallback_to_general is True
    assert sel.skill_name is None
    assert sel.reason == "no_eligible_skill"


def test_select_single_eligible_is_chosen_without_judge():
    skill_registry.register(_skill("only", custom=lambda m, ctx: "go" in m))
    sel = select("go now")
    assert sel.is_skill
    assert sel.skill_name == "only"
    assert sel.reason == "single_eligible"


def test_mutually_exclusive_preconditions_never_fight():
    # This is the core anti-"intent fight" property: a message that satisfies only
    # ONE skill's preconditions selects that skill deterministically, even though
    # another skill exists whose keywords might overlap.
    skill_registry.register(_skill(
        "paste_style", custom=lambda m, ctx: m.count("\n") >= 2))   # multi-line paste
    skill_registry.register(_skill(
        "routine", custom=lambda m, ctx: m.count("\n") < 2 and "每天" in m))
    # A pasted blob that happens to contain 每天 must NOT be grabbed by routine.
    pasted = "今天天氣很好每天都想出門\n第二篇貼文內容\n第三篇貼文內容"
    sel = select(pasted)
    assert sel.skill_name == "paste_style"
    # A short reminder with no paste goes to routine.
    sel2 = select("每天九點提醒我")
    assert sel2.skill_name == "routine"


def test_ambiguous_without_judge_falls_back():
    skill_registry.register(_skill("a", custom=lambda m, ctx: True))
    skill_registry.register(_skill("b", custom=lambda m, ctx: True))
    sel = select("ambiguous")
    assert sel.fallback_to_general is True
    assert sel.reason == "ambiguous_no_judge"
    assert set(sel.eligible) == {"a", "b"}


def test_judge_selects_high_confidence():
    skill_registry.register(_skill("a", custom=lambda m, ctx: True))
    skill_registry.register(_skill("b", custom=lambda m, ctx: True))
    judge = lambda msg, manuals: {"name": "b", "confidence": 0.9}
    sel = select("ambiguous", judge=judge)
    assert sel.skill_name == "b"
    assert sel.reason == "judge_selected"
    assert sel.confidence == 0.9


def test_judge_low_confidence_falls_back():
    skill_registry.register(_skill("a", custom=lambda m, ctx: True))
    skill_registry.register(_skill("b", custom=lambda m, ctx: True))
    judge = lambda msg, manuals: {"name": "b", "confidence": 0.2}
    sel = select("ambiguous", judge=judge)
    assert sel.fallback_to_general is True
    assert sel.reason == "low_confidence"


def test_judge_choosing_general_falls_back():
    skill_registry.register(_skill("a", custom=lambda m, ctx: True))
    skill_registry.register(_skill("b", custom=lambda m, ctx: True))
    judge = lambda msg, manuals: {"name": GENERAL, "confidence": 0.95}
    sel = select("ambiguous", judge=judge)
    assert sel.fallback_to_general is True
    assert sel.reason == "judge_chose_general"


def test_judge_error_falls_back():
    skill_registry.register(_skill("a", custom=lambda m, ctx: True))
    skill_registry.register(_skill("b", custom=lambda m, ctx: True))
    def boom(msg, manuals):
        raise RuntimeError("provider down")
    sel = select("ambiguous", judge=boom)
    assert sel.fallback_to_general is True
    assert sel.reason == "judge_error"


def test_judge_unavailable_returns_none_falls_back():
    skill_registry.register(_skill("a", custom=lambda m, ctx: True))
    skill_registry.register(_skill("b", custom=lambda m, ctx: True))
    judge = lambda msg, manuals: None
    sel = select("ambiguous", judge=judge)
    assert sel.fallback_to_general is True
    assert sel.reason == "judge_unavailable"


def test_candidates_can_be_scoped_explicitly():
    a = _skill("a", custom=lambda m, ctx: True)
    b = _skill("b", custom=lambda m, ctx: True)
    # Not registered; passed directly. Only `a` is offered as a candidate.
    sel = select("x", candidates=[a])
    assert sel.skill_name == "a"
