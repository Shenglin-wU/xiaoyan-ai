"""「程式」 and 「寫」 send a turn to the reasoning model only in the sense they were
put in the rule table for: writing code, and writing something long.

Measured on the owner's machine: 「我現在最前面的是哪個程式」 and 「幫我寫一段請假的
訊息」 went to the Pro model at 7-11 s; on Flash they take about 2 s.
"""
from __future__ import annotations

import pytest

from app.agent import brain_selector

CASES = {
    "我現在最前面的是哪個程式": "fast",
    "把這個程式關掉": "fast",
    "打開記事本程式": "fast",
    "幫我寫一段請假的訊息給主管，明天身體不舒服，語氣客氣": "fast",
    "幫我寫個簡短回覆": "fast",
    "幫我寫一個 Python 程式算平均": "reasoning",
    "這個程式碼哪裡錯了": "reasoning",
    "幫我寫一封正式的合作提案信": "reasoning",
    "幫我寫一份年度行銷企劃書": "reasoning",
    "幫我寫一篇部落格文章": "reasoning",
    "幫我分析這份報表": "reasoning",
}


@pytest.mark.parametrize("message,tier", list(CASES.items()))
def test_the_brain_tier(message, tier):
    assert brain_selector.decide(message)["tier"] == tier


def test_the_rule_table_did_not_grow():
    assert len(brain_selector.DEFAULT_PRO_RULES) == brain_selector.RULE_CAP["pro"]
    assert len(brain_selector.DEFAULT_FLASH_RULES) == brain_selector.RULE_CAP["flash"]
