"""A range names its endpoints, not its members.

「算 1 到 100 的總和」 parsed as the two numbers 1 and 100 and came back 「總和 101」 —
stated as fact, and wrong by a factor of fifty. The aggregate path is for a list of
samples; a range is not one, so it declines and the loop answers (5050, verified live).
"""

from __future__ import annotations

from app.agent import data_analysis, task_complexity
from app.agent.skills import calculate


def test_a_range_is_recognised_in_the_forms_people_write():
    for text in ("算 1 到 100 的總和", "從 1 到 100 的總和", "算 1~100 的平均",
                 "1 至 50 的平均", "計算 1～20 的總和"):
        assert data_analysis.mentions_a_range(text), text


def test_a_list_of_samples_is_not_a_range():
    for text in ("幫我算 120、340、55、780 的平均",
                 "這五筆 980萬、1250萬、870萬 的平均",
                 "幫我算 12 和 34 的總和"):
        assert not data_analysis.mentions_a_range(text), text


def test_the_aggregate_skill_declines_a_range():
    assert calculate._eligible("算 1 到 100 的總和") is False
    assert calculate._eligible("幫我算 120、340、55 的平均") is True


def test_the_classifier_agrees_with_the_skill_it_mirrors():
    """task_complexity restates the skill's precondition, so a range must not be
    routed to an owner that has just refused it."""
    assert task_complexity.classify("算 1 到 100 的總和").reason != "local_calculation"
    assert task_complexity.classify("幫我算 120、340、55 的平均").reason == "local_calculation"


def test_the_range_rule_has_one_definition():
    import inspect

    skill_source = inspect.getsource(calculate)
    complexity_source = inspect.getsource(task_complexity)
    assert "da.mentions_a_range(" in skill_source
    assert "data_analysis.mentions_a_range(" in complexity_source
    assert "到|至" not in skill_source and "到|至" not in complexity_source
