"""The experience store recorded outcomes and nothing read them back.

312 lines of situation→action→outcome memory, a user-feedback path that flips a
whole task's records on 讚/倒讚 — and exactly one consumer, ranking visual click
targets. `advise()`, the function for 「reorder these by what worked」, was called
from nowhere. So an approach that timed out yesterday was still chosen first
today, which is the same producer-with-no-consumer shape as the rest of this week.

The click memory already holds real data from a live run, so the strategy memory
uses its own key namespace rather than changing the existing keys.
"""

from __future__ import annotations

import pytest

from app.agent import experience_memory as memory
from app.agent import strategy_planner


@pytest.fixture()
def clean_store(monkeypatch, tmp_path):
    monkeypatch.setattr(memory, "_dir", lambda: tmp_path)
    memory.reset_cache()
    yield
    memory.reset_cache()


def test_an_approach_that_failed_is_not_offered_first_next_time(clean_store):
    understanding = {"intent": "research"}
    first = strategy_planner.plan(understanding)["primary_strategy"]

    memory.note_strategy("-", "research", first, "timeout")

    assert strategy_planner.plan(understanding)["primary_strategy"] != first


def test_succeeding_again_brings_an_approach_back(clean_store):
    understanding = {"intent": "research"}
    original = strategy_planner.plan(understanding)["primary_strategy"]
    memory.note_strategy("-", "research", original, "timeout")
    assert strategy_planner.plan(understanding)["primary_strategy"] != original

    for _ in range(3):
        memory.note_strategy("-", "research", original, "completed")

    assert strategy_planner.plan(understanding)["primary_strategy"] == original, \
        "one bad moment must not retire an approach for good"


def test_with_no_experience_the_ladder_is_untouched(clean_store):
    understanding = {"intent": "research"}
    ladder = strategy_planner.plan(understanding)["channel_ladder"]
    assert ladder == strategy_planner.plan(understanding)["channel_ladder"]
    assert ladder[0] == "official_structured_data", "no churn without evidence"


def test_strategy_memory_does_not_disturb_the_click_memory(clean_store):
    memory.record({"page_type": "profile", "stage": "read_posts"},
                  {"role": "expand_control", "position": "bl"}, "expanded")
    memory.note_strategy("-", "read_posts", "expand_control", "timeout")

    assert memory.prior({"page_type": "profile", "stage": "read_posts"},
                        {"role": "expand_control", "position": "bl"}) > 0, \
        "the click record is keyed differently and must survive"


def test_learning_never_blocks_a_plan(monkeypatch):
    def explode(*_a, **_k):
        raise RuntimeError("store unavailable")

    monkeypatch.setattr(memory, "advise", explode)
    plan = strategy_planner.plan({"intent": "research"})
    assert plan["primary_strategy"], "a broken store degrades to the plain ladder"


@pytest.mark.parametrize("outcome,expected", [
    ("timeout", False), ("blocked", False), ("unreachable", False),
    ("completed", True), ("ok", True),
])
def test_strategy_outcomes_are_understood(outcome, expected):
    assert memory.classify_success(outcome) is expected
