"""Read-aloud: ALWAYS speak the whole reply (no truncation, no 「整篇念嗎」 ask). The
structured walk reads paragraphs in full + each list item (by title) and skips link blocks.
"""

from __future__ import annotations

import pytest

from app.agent import read_aloud as ra


# ── always full: the whole reply is spoken, never truncated, never an ask ────
@pytest.mark.parametrize("text", [
    "今天台北多雲，氣溫 28 度，傍晚可能有雷陣雨，出門記得帶傘。",
    "台積電今天收盤 1005 元，上漲 1.2%。",
])
def test_short_reply_reads_full(text):
    p = ra.plan(text)
    assert p["mode"] == "full" and p["speak_text"] == text.strip()


def test_long_reply_still_reads_full_no_ask():
    body = "。".join(f"第{i}段重點內容說明" for i in range(1, 16)) + "。"   # long article
    p = ra.plan(body)
    assert p["mode"] == "full"                       # no ask, ever
    assert p["speak_text"] == body.strip()           # whole thing spoken
    assert "整篇念" not in p["speak_text"]            # no 「要整篇念嗎」 question


def test_empty_is_full_empty():
    p = ra.plan("")
    assert p["mode"] == "full" and p["speak_text"] == ""


# ── structured read-aloud: paragraphs full, list每項都念, links skipped ───────
def test_structured_reads_intro_list_outro_and_skips_links():
    blocks = [
        {"type": "paragraph", "text": "這是個好問題，房市受很多因素影響。"},
        {"type": "list", "items": ["桃園市", "基隆市", "嘉義縣市"]},   # the 三縣市 bug case
        {"type": "paragraph", "text": "如果你想更深入，我可以幫你找資料。"},
        {"type": "source_list", "items": [{"label": "來源", "url": "https://x.example/a"}]},
        {"type": "news_list", "items": [{"headline": "H", "url": "https://n/1"}]},
    ]
    p = ra.plan_blocks(blocks)
    sp = p["speak_text"]
    assert p["mode"] == "full"
    assert "這是個好問題" in sp                       # intro paragraph full
    assert "桃園市" in sp and "基隆市" in sp and "嘉義縣市" in sp   # list NOT skipped
    assert "如果你想更深入" in sp                     # outro paragraph full
    assert "https" not in sp and "x.example" not in sp  # link/source/news blocks skipped


def test_structured_list_colon_reads_title_only():
    blocks = [{"type": "list", "items": [
        "薪資福利：薪水是否符合期待、有沒有年終獎金、調薪幅度如何",
        "職涯發展：升遷空間、輪調機會、公司前景",
        "工作環境：通勤距離、團隊氛圍"]}]
    sp = ra.plan_blocks(blocks)["speak_text"]
    assert "薪資福利" in sp and "職涯發展" in sp and "工作環境" in sp   # every title read
    assert "年終獎金" not in sp and "升遷空間" not in sp              # explanations NOT read


def test_structured_collapses_long_list_so_it_reads_in_full():
    # raw is huge (each item has a long explanation) but structured collapses to titles → full
    blocks = [
        {"type": "paragraph", "text": "幫你整理常見原因。"},
        {"type": "list", "items": [f"原因{i}：" + "這是一段很長的解釋說明文字" * 6
                                   for i in range(1, 6)]},
        {"type": "paragraph", "text": "需要的話我可以再細談。"},
    ]
    p = ra.plan_blocks(blocks)
    assert p["mode"] == "full"                          # collapsed → not long
    sp = p["speak_text"]
    assert all(f"原因{i}" in sp for i in range(1, 6))   # every title read
    assert "很長的解釋" not in sp                       # explanations dropped


def test_structured_long_paragraphs_read_in_full():
    long_para = "這是一段非常長的說明文字內容。" * 20
    p = ra.plan_blocks([{"type": "paragraph", "text": long_para}])
    assert p["mode"] == "full" and p["speak_text"] == long_para.strip()   # 全念，不截不問


def test_outro_paragraph_after_list_is_read_in_full():
    # regression: the 結尾段 after a list must still be read (川習會-shaped reply).
    blocks = [
        {"type": "paragraph", "text": "最近的會面，幫你整理了幾個重點："},
        {"type": "list", "items": [
            "恢復軍事溝通：雙方同意恢復高層軍事對話",
            "打擊毒品芬太尼：協助管制原料",
            "台灣問題：重申既有立場",
            "AI 人工智慧：就風險展開對話",
            "民間交流：增加直飛航班"]},
        {"type": "paragraph", "text": "簡單來說，這次會面主要目標是讓關係降溫，但核心矛盾依然存在。"},
    ]
    p = ra.plan_blocks(blocks)
    assert p["mode"] == "full"                                  # list collapsed → under門檻
    sp = p["speak_text"]
    assert "簡單來說" in sp and "核心矛盾依然存在" in sp          # OUTRO read (the bug)
    assert "恢復軍事溝通" in sp and "民間交流" in sp              # list titles read
    assert "雙方同意恢復" not in sp                              # explanations not read


def test_structured_recurses_article_card():
    blocks = [{"type": "content", "blocks": [
        {"type": "paragraph", "text": "卡片內文第一段。"},
        {"type": "list", "items": ["甲", "乙"]}]}]
    sp = ra.plan_blocks(blocks)["speak_text"]
    assert "卡片內文第一段" in sp and "甲" in sp and "乙" in sp


# ── compose() attaches the plan to the envelope ──────────────────────────────
def test_compose_attaches_read_aloud_plan():
    from app.agent import response_composer as rc

    long_reply = "。".join(f"第{i}點是一段比較完整的說明文字內容" for i in range(1, 16)) + "。"
    env = {"status": "已完成", "friendly_message": long_reply, "context_update": {}}
    out = rc.compose(env, understanding={})
    plan = out["read_aloud"]
    assert plan["mode"] == "full"                       # always full
    assert "第1點" in plan["speak_text"] and "第15點" in plan["speak_text"]  # whole thing

    short_env = {"status": "已完成", "friendly_message": "今天天氣晴，氣溫 26 度。",
                 "context_update": {}}
    out2 = rc.compose(short_env, understanding={})
    assert out2["read_aloud"]["mode"] == "full"
