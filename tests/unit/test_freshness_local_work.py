"""Local work is not a live-fact lookup.

The volatile-topic words are substrings of ordinary local requests - 庫存 in a
spreadsheet template, 新聞 in a file name, 指數 in a formula question, 得分 in data
the user handed over - and each was enforced Tier A, forcing web searches (and, after
create_spreadsheet had already succeeded, two more rounds that replaced a good reply).
"""

from __future__ import annotations

import pytest

from app.agent import freshness


@pytest.mark.parametrize("text", [
    "幫我做一份庫存管理的 Excel",
    "打開桌面上的新聞稿.docx",
    "BMI 指數怎麼算",
    "把這些學生的得分算平均",
])
def test_local_work_is_not_enforced(text):
    fresh = freshness.classify(text)
    assert fresh["tier"] == freshness.TIER_C, fresh
    assert not freshness.should_enforce(fresh)


@pytest.mark.parametrize("text", [
    "今天的新聞",
    "把今天的房地產新聞整理成 Word",
    "台積電股價多少",
    "明天台北天氣",
    "這家店有沒有庫存",
])
def test_live_facts_are_still_enforced(text):
    assert freshness.should_enforce(freshness.classify(text))


def test_a_question_about_this_computer_is_looked_at_not_looked_up():
    """「我現在電腦上開著哪些東西？」 was pushed toward a web search after the window
    list was already in hand, and the reply asked which live facts to search for."""
    from app.agent import freshness

    for text in ("我現在電腦上開著哪些東西？", "桌面上現在有哪些檔案", "現在開著哪些視窗",
                 "下載資料夾裡現在有什麼"):
        assert freshness.classify(text)["tier"] == freshness.TIER_C, text
    for text in ("現在台北天氣如何", "今天有哪些新聞", "現在美金匯率多少"):
        assert freshness.classify(text)["tier"] == freshness.TIER_A, text
