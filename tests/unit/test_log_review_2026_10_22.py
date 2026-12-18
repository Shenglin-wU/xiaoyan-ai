"""Found reading today's run logs (2026-10-22): 「我住哪裡」 - a question with no 「？」 -
was stored as the home region 「哪裡」, overwriting 桃園, and the weather shortcut then
had no place and handed every weather question to the model (3 s -> 9 s)."""

from __future__ import annotations

import pytest

from app.agent import user_memory


@pytest.mark.parametrize("question", ["我住哪裡", "我住台北嗎", "我叫誰", "我家在哪個區", "我住哪邊"])
def test_a_question_about_yourself_is_never_stored_as_a_fact(question):
    assert user_memory.extract(question)["facts"] == []


@pytest.mark.parametrize("said, place", [
    ("記住我住桃園", "桃園"), ("我住在新竹", "新竹"), ("我住台北好幾年了", "台北"),
    ("我家在中壢附近", "中壢"), ("我住楊梅", "楊梅"),
])
def test_where_you_live_is_the_place_and_only_the_place(said, place):
    facts = [f for f in user_memory.extract(said)["facts"] if f["key"] == "home_region"]
    assert facts and facts[0]["value"] == place


def test_traditional_ma_marks_a_question():
    assert user_memory.is_asking("你記得我住台北嗎") and user_memory.is_asking("我叫什麼名字")
    assert not user_memory.is_asking("我住台北好幾年了")


@pytest.mark.parametrize("said, read, answer, exact", [
    ("1200乘以12再扣掉3000是多少", "1,200 × 12 − 3,000", "11,400", True),
    ("幫我算 (35+42)*2", "(35 + 42) × 2", "154", True),
    ("100除以3", "100 ÷ 3", "33.3333", False),
    ("15*(3-1)/4 等於多少？", "15 × (3 − 1) ÷ 4", "7.5", True),
    # Amounts as said are read since 2026-11-09 (they went to the model before).
    ("三千乘以二", "3,000 × 2", "6,000", True),
    ("1.5萬乘以12", "15,000 × 12", "180,000", True),
])
def test_a_sentence_that_is_only_a_sum_is_answered_locally(said, read, answer, exact):
    from app.agent.skills import calculate

    assert calculate.arithmetic(said) == (read, answer, exact)


@pytest.mark.parametrize("said", ["2026/10/22", "2026-10-22 是星期幾", "0912-345-678",
                                  "我有100元，花了30", "10除以0", "台積電漲了5%",
                                  "幫我算 35 42 50 的平均"])
def test_anything_more_than_a_sum_goes_to_the_model(said):
    from app.agent.skills import calculate

    assert calculate.arithmetic(said) is None


def test_a_pasted_message_is_material_not_the_question():
    from app.agent import loop

    assert loop._is_simple_lookup("這個簡訊是不是詐騙：您的包裹地址不全，請點 http://bit.ly/3abcd 補資料")
    assert not loop._is_simple_lookup("這個簡訊是不是詐騙，如果是幫我封鎖：xxxxxxxxxxxxxxxxxxxxxxxxxxxxxx")
    assert "check_scam_signals" in loop._ANSWERS_ITSELF


def test_two_signals_are_not_called_one():
    from app.agent import scam_check

    text = scam_check.summarise(scam_check.analyse("您的包裹地址不全，請點 http://bit.ly/3abcd 補資料"))
    # A lured parcel SMS opens with the verdict since 2026-11-07 (「這則很可能是詐騙，有幾個…」);
    # what this guards is that two signals are not spoken of as one.
    assert "幾個" in text and "有一個地方" not in text
