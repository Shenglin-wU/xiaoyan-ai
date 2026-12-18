"""Freshness three-tier judgment — GENERIC across domains (not topic-specific).

A = volatile fact → force a real search; B = encourage; C = leave it to the model.
The key guarantees: volatile facts in ANY domain land in A; creative/opinion/explain/
given-content land in C EVEN with a time word (不變笨); the gate enforces only when there
is no genuinely-missing required subject.
"""

from __future__ import annotations

import pytest

from app.agent import freshness as fr


# ── A: volatile facts across many domains → force search ─────────────────────
@pytest.mark.parametrize("text", [
    "今天的房市新聞有哪些",
    "幫我列出一些房市新聞",
    "今天有什麼國際新聞",
    "台積電股價多少",
    "現在美金對台幣匯率",
    "比特幣現在多少",
    "今天台北天氣怎麼樣",
    "現在台北氣溫幾度",
    "昨天大谷翔平的比分",
    "這禮拜有什麼新上映的電影",
    "現在油價多少",
    "最新的颱風消息",
    "誰是現任的台北市長",
    "今天台股大盤收盤多少",
])
def test_tier_A_volatile_facts(text):
    assert fr.classify(text)["tier"] == fr.TIER_A, text


# ── C overrides win even with a time word (the 不變笨 protection) ─────────────
@pytest.mark.parametrize("text", [
    "幫我想一句房市標語",
    "幫我想今天的天氣文案",          # creative + 今天/天氣 → still C
    "你覺得現在該買房嗎",            # opinion + 現在 → still C
    "你覺得今天適合進場買股票嗎",     # opinion + 今天/股票 → still C
    "幫我寫一封給客戶的email",
    "解釋一下量子糾纏的原理",
    "什麼是通貨膨脹",
    "珠穆朗瑪峰有多高",              # stable fact → model answers
    "分析這份財報的重點",            # analysis of GIVEN content
    "分析一下這個行銷策略",
    "翻譯這段英文",
    "你比較推薦哪一個方案",
    "幫我想三個產品名稱",
])
def test_tier_C_creative_opinion_explain_given(text):
    assert fr.classify(text)["tier"] == fr.TIER_C, text


# ── B: time word + general topic, no clear volatile word → encourage ─────────
@pytest.mark.parametrize("text", [
    "最新的 AI 發展方向",
    "最近有什麼好用的生產力工具",
    "這個月有什麼值得關注的科技動向",
])
def test_tier_B_encourage(text):
    assert fr.classify(text)["tier"] == fr.TIER_B, text


# ── gate: enforce only when answerable now; allow a missing-subject clarification ─
def test_should_enforce_news_no_subject_required():
    f = fr.classify("今天的房市新聞有哪些")
    assert f["tier"] == fr.TIER_A and not f["requires_subject"]
    assert fr.should_enforce(f) is True               # listable → must search, no 太極


def test_should_enforce_market_with_subject():
    f = fr.classify("台積電股價多少")
    assert f["requires_subject"] and f["has_subject"]
    assert fr.should_enforce(f) is True


def test_market_without_subject_is_a_legit_question_not_gated():
    f = fr.classify("股價多少")                       # no company → asking is legit
    assert f["tier"] == fr.TIER_A and f["requires_subject"] and not f["has_subject"]
    assert fr.should_enforce(f) is False


def test_should_enforce_false_for_B_and_C():
    assert fr.should_enforce(fr.classify("最新的 AI 發展方向")) is False
    assert fr.should_enforce(fr.classify("你覺得該不該買房")) is False


# ── directives: A gets a search directive, C gets nothing ────────────────────
def test_directive_A_forces_search_no_taiji():
    d = fr.directive(fr.classify("今天的房市新聞有哪些"))
    assert "web_search" in d and "不要反問" in d and "編造" in d


def test_directive_market_no_subject_allows_one_question():
    d = fr.directive(fr.classify("股價多少"))
    assert "web_search" in d and ("可以先問一句" in d or "缺少具體標的" in d)


def test_directive_B_is_soft_and_C_is_empty():
    assert "建議" in fr.directive(fr.classify("最新的 AI 發展方向"))
    assert fr.directive(fr.classify("幫我想一句標語")) == ""
    # Settled knowledge: explain it, do not search it (「為什麼天空是藍的」 cited a blog).
    assert "不用上網搜尋" in fr.directive(fr.classify("解釋什麼是通膨"))


def test_why_something_happened_is_not_settled_knowledge():
    """「台積電股價為什麼跌」 was explain_knowledge, answered from memory with no data."""
    assert fr.classify("台積電股價為什麼跌")["tier"] == "A"
    assert fr.should_enforce(fr.classify("台積電股價為什麼跌"))
    assert fr.classify("為什麼今天台股大跌")["tier"] == "A"
    assert fr.classify("為什麼天空是藍的")["kind"] == "explain_knowledge"
    assert fr.classify("BMI 指數怎麼算")["tier"] == "C"
    assert fr.classify("你覺得現在該買房嗎")["kind"] == "opinion"


def test_advice_on_getting_ready_is_know_how_unless_it_is_about_now():
    from app.agent import freshness

    assert freshness.classify("跟我說一個關於颱風天要準備什麼的小建議")["tier"] == "C"
    assert freshness.classify("颱風天有什麼注意事項")["tier"] == "C"
    assert freshness.classify("明天颱風要注意什麼")["tier"] == "A"
    assert freshness.classify("颱風現在在哪裡")["tier"] == "A"
