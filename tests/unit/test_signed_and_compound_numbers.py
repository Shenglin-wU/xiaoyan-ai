"""Numbers are read with their sign, their decimal point and their whole amount, and a
count of the data is never counted as a datum. A wrong number presented as a fact is
the worst thing these tools can produce.
"""
from __future__ import annotations

import pytest

from app.agent import data_analysis as da
from app.agent.skills import calculate
from app.tools import analysis


@pytest.mark.parametrize("raw, expected", [
    ("-5", -5.0),
    ("−3.2%", -3.2),          # U+2212 minus sign
    ("－12", -12.0),          # full-width
    ("負3", -3.0),
    (".5", 0.5),
    ("1億2000萬", 120_000_000.0),
    ("3萬5千", 35_000.0),
    ("1.2億", 120_000_000.0),
    ("約 3,500 元/坪", 3500.0),
    ("35.2萬", 352_000.0),
])
def test_parse_number_reads_the_whole_value(raw, expected):
    assert da.parse_number(raw) == pytest.approx(expected)


def test_a_mean_of_signed_percentages():
    a = da.analyze(["-3%", "5%", "-1.5%"])
    assert a["mean"] == pytest.approx(0.17, abs=0.01)
    assert a["min"] == -3


def test_income_and_expenses_sum_with_their_signs():
    nums = da.extract_numbers("收入 500、支出 -200、支出 -100")
    assert nums == [500.0, -200.0, -100.0] and sum(nums) == 200


def test_a_dash_between_numbers_is_not_a_sign():
    assert da.extract_numbers("2024-05-01") == [2024.0, 5.0, 1.0]
    assert da.extract_numbers("35-42") == [35.0, 42.0]


def test_a_compound_amount_is_one_sample():
    assert da.extract_numbers("總價 1億2000萬，另一間 8500萬") == [120_000_000.0, 85_000_000.0]


def test_a_stated_count_is_not_data():
    sample = da.sample_numbers("幫我算這 3 個的平均：35 42 50")
    assert sample["values"] == [35.0, 42.0, 50.0] and sample["stated_count"] == 3
    assert da.sample_numbers("35 42 50 這三個的平均")["values"] == [35.0, 42.0, 50.0]
    assert da.sample_numbers("以下 4 筆算總和 10 20 30 40")["values"] == [10.0, 20.0, 30.0, 40.0]


def test_a_clock_colon_does_not_hide_the_data():
    assert da.sample_numbers("平均 12 18 30")["values"] == [12.0, 18.0, 30.0]


def test_calculate_skill_averages_the_data_not_the_count():
    env = calculate.run("幫我算這 3 個的平均：35 42 50", "t")
    calc = env["meta"]["calculation"]
    assert calc["count"] == 3 and calc["mean"] == pytest.approx(42.33, abs=0.01)
    assert "3 筆" in env["friendly_message"]


def test_calculate_skill_says_when_the_count_does_not_match():
    env = calculate.run("這 4 個的平均：35 42 50", "t")
    assert env["meta"]["calculation"]["count"] == 3
    assert "4 筆" in env["friendly_message"] and "3 筆" in env["friendly_message"]


def test_a_group_given_as_one_string_is_a_list_of_numbers():
    r = analysis._analyze({"groups": {"每坪單價": "35.2萬, 42萬"}})
    g = r.data["groups"]["每坪單價"]
    assert g["count"] == 2 and g["mean"] == pytest.approx(386_000)


def test_values_given_as_one_string_are_a_list_of_numbers():
    r = analysis._analyze({"values": "-3%, 5%, -1.5%"})
    assert r.data["overall"]["count"] == 3
    assert r.data["overall"]["mean"] == pytest.approx(0.17, abs=0.01)
