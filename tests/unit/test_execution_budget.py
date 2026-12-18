"""Execution budget tests (work-package B/C, §3)."""

import inspect

from app.agent import execution_budget as eb


def test_defaults_match_brief():
    b = eb.ExecutionBudget()
    assert b.max_llm_rounds == 6
    assert b.max_strategy_switches == 3
    assert b.max_source_failures == 3


def test_only_limits_that_are_enforced_are_offered():
    """max_repeated_action sat here at 1 and should_stop never read it — a number that
    looked like a rule and governed nothing, pinned by a test that only checked it
    existed. The working repeat guard is LOOP_REPEAT_LIMIT in the loop."""
    b = eb.ExecutionBudget()
    assert not hasattr(b, "max_repeated_action")
    for name in vars(b):
        if name.startswith("max_"):
            assert name in inspect.getsource(eb.ExecutionBudget.should_stop), name


def test_repeats_are_still_counted_for_the_trace():
    b = eb.ExecutionBudget()
    b.record_repeat()
    assert b.to_dict()["repeated_actions"] == 1


def test_publish_gets_more_rounds():
    b = eb.from_understanding({"content_task_level": "publish_content"})
    assert b.max_llm_rounds >= 8


def test_rounds_stop():
    b = eb.ExecutionBudget(max_llm_rounds=2)
    b.record_round(); b.record_round()
    stop, reason = b.should_stop()
    assert stop and reason == "max_llm_rounds"


def test_dead_source_tracking():
    b = eb.ExecutionBudget()
    b.record_source_failure("https://bad.example")
    assert b.is_dead_source("https://bad.example")
    assert not b.is_dead_source("https://good.example")


def test_strategy_switch_overflow_stops():
    b = eb.ExecutionBudget(max_strategy_switches=1)
    b.record_strategy_switch(); b.record_strategy_switch()
    stop, reason = b.should_stop()
    assert stop and reason == "max_strategy_switches"
