"""Sums with amounts as people say them are worked out exactly, here.

「一萬二加三千」, 「3.5萬乘以12」, 「兩千五乘以四」, 「1,200元加850元」, 「三加五乘二」, 「8的平方」,
「2500打九折再打九五折」 all went to the model (2026-11-09): slower, and a sum is exactly what
a language model can slip on.
"""

from __future__ import annotations

import pytest

from app.agent.skills import calculate as c


@pytest.mark.parametrize("text,answer", [
    ("一萬二加三千是多少", "15,000"), ("1萬2千加3千是多少", "15,000"), ("3.5萬乘以12是多少", "420,000"),
    ("兩千五乘以四", "10,000"), ("1,200元加850元是多少", "2,050"), ("980萬除以32", "306,250"),
    ("12萬減8萬5千", "35,000"), ("十萬除以四", "25,000"), ("2億除以5", "40,000,000"), ("一千零五加五", "1,010"),
    ("一萬零五百加一", "10,501"), ("三加五乘二", "13"), ("一百二十加三十", "150"),
    ("15%的3600", "540"), ("百分之十五的3600", "540"), ("3600 的百分之十五是多少", "540"),
    ("2500打九折再打九五折", "2,137.5"), ("8的平方", "64"), ("3的5次方", "243"), ("根號16", "4"),
    ("幫我算一下 2的10次方", "1,024"),
])
def test_the_answer_is_exact(text, answer):
    got = c.arithmetic(text)
    assert got is not None and got[1] == answer, got


@pytest.mark.parametrize("text", ["今天幾號", "一共有幾個", "我有三個蘋果", "九五乘以二", "2的100次方"])
def test_not_a_sum_or_too_big_is_left_to_the_model(text):
    assert c.arithmetic(text) is None
