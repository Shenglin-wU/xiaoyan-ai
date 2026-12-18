"""「把客戶名單匯入 Excel」 fell through; 「把這份報價單轉成 PDF」 routed.

匯出 was in the deliverable verbs and 匯入 was not. Both end in a file — which way
the preposition points is not what makes something a deliverable. A format word is
still required nearby, so 「把資料匯入系統」 stays out.
"""

from __future__ import annotations

import pytest

from app.agent import task_complexity


@pytest.mark.parametrize("message", [
    "把客戶名單匯入 Excel",
    "把這份報價單轉成 PDF",
    "把成交紀錄存到試算表",
    "把名單填進表格",
    "做一個 Excel",
])
def test_a_file_at_the_end_is_a_deliverable(message):
    assert task_complexity.classify(message).reason == "bounded_deliverable", message


@pytest.mark.parametrize("message", [
    "把資料匯入系統",        # no format word: not a file
    "學生報告很重要",        # 報告 is part of a noun, not a request
])
def test_things_that_only_look_like_one(message):
    assert task_complexity.classify(message).reason != "bounded_deliverable", message


def test_a_mortgage_calculation_is_deliberately_not_claimed():
    """data_analyze does statistics; it documents that it does not do expression
    arithmetic. A rule here would promise an owner that cannot deliver — the exact
    mistake this module's own comments record about code execution."""
    assert task_complexity.classify("幫我算一下貸款月付").reason != "calculation"
