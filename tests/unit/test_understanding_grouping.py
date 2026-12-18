"""Understanding enrichment (requested_outputs/ambiguities) + grouped snapshot."""

from app.agent import understanding
from app.tools import browser as browser_tools


def test_research_price_query_has_requested_outputs_and_ambiguities():
    u = understanding.understand(
        "幫我查桃園市楊梅區中正路275巷附近的實價登錄，我需要均價。", context={})
    assert u["intent"] == "research"
    assert "均價（每坪成交單價平均）" in u["requested_outputs"]
    assert "資料來源" in u["requested_outputs"]
    amb = {a.get("field"): a for a in u["ambiguities"]}
    assert amb["average_type"]["default"] == "每坪成交單價平均"
    # low-risk default present → should not force a clarifying question
    assert u["clarification_required"] is False


def test_non_research_has_no_requested_outputs():
    u = understanding.understand("幫我打開記事本", context={})
    assert u["requested_outputs"] == []
    assert u["ambiguities"] == []


def test_group_elements_buckets_by_kind():
    elements = [
        {"ref": "e1", "role": "searchbox", "name": "搜尋"},
        {"ref": "e2", "role": "button", "name": "送出"},
        {"ref": "e3", "role": "link", "name": "結果一"},
        {"ref": "e4", "role": "combobox", "name": "縣市"},
        {"ref": "e5", "role": "dialog", "name": "提示"},
        {"ref": "e6", "role": "generic", "name": "noise"},
    ]
    groups, relevant = browser_tools._group_elements(elements)
    assert {g["ref"] for g in groups["forms"]} == {"e1", "e4"}
    assert groups["primary_actions"][0]["ref"] == "e2"
    assert groups["result_links"][0]["ref"] == "e3"
    assert groups["dialogs"][0]["ref"] == "e5"
    assert relevant == 5  # 'other' (generic) excluded
    assert "other" in groups  # generic kept under other, but not counted as relevant
