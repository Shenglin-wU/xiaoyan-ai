"""上下文延續:「相關的新聞/更多/類似/還有嗎」延續上一輪主題,不被當成字面搜尋詞
(真機 bug:問「相關的新聞有嗎」→ 搜『無相關新聞』回空)。無前文不誤套、一般查詢不誤判。"""
from __future__ import annotations

from app.agent import understanding as U


def test_related_carries_previous_topic():
    ctx = {"previous_task_summary": "台積電最新新聞"}
    for m in ["相關的新聞有嗎", "還有嗎", "更多", "類似的", "還有沒有"]:
        r = U.resolve_implicit_context(m, ctx)
        assert r["reference_type"] == "related", m
        assert "台積電" in r["note"]                      # 帶入上一輪主題
        assert "不要把" in r["note"]                      # 明確不要當搜尋詞


def test_related_needs_prev_topic():
    # 沒有前文 → 不硬套(交給正常流程)
    assert U.resolve_implicit_context("相關的新聞有嗎", {})["reference_type"] is None


def test_normal_query_not_misfired():
    ctx = {"previous_task_summary": "台積電最新新聞"}
    for m in ["幫我查台北天氣", "台積電股價多少", "幫我寫一封信"]:
        assert U.resolve_implicit_context(m, ctx)["reference_type"] != "related", m
