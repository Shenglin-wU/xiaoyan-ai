"""publish_intent — 小言 defaults to a general assistant; "make a social post" is ONE
feature, triggered only on an EXPLICIT post intent.

Root principle (the hard gate): the post-draft path (DRAFT_CONTENT / PREVIEW) requires a
compose ACTION (寫/擬/做一篇…) AND a social TARGET (platform / 貼文 / 發文…). Generic compose
(寫email/寫報告/寫程式) and bare review words (確認/給我看) are NOT posts — they stay general
tasks / queries. These tests pin the gate AND the no-false-negative guarantee for real
post requests, plus the platform-detection hardening (Excel≠X, online≠LINE).
"""

from __future__ import annotations

import pytest

from app.agent import publish_intent as pi


# ── the general-assistant battery: these must NOT become a post draft ────────
@pytest.mark.parametrize("text", [
    "幫我查今天的天氣",
    "台積電股價多少",
    "解釋一下量子糾纏",
    "幫我確認這封信有沒有錯字",      # 確認 (review word) alone
    "先看一下今天有什麼新聞",        # 先看 alone
    "幫我寫一封email給客戶",         # 寫 (compose) but no social target
    "幫我寫一份會議記錄",
    "幫我寫個Python腳本",
    "幫我寫一篇關於台灣歷史的介紹",
    "翻譯這段文字成英文",
    "幫我整理這些資料",
    "這篇貼文在講什麼",              # 貼文 noun but no compose action — a question
    "這個文案幫我看看有沒有問題",
    "幫我研究一下電動車市場再給我看",  # 給我看 = show me the result
    "查一下最新的AI新聞給我看",
    "幫我總結這篇文章",
    "我要確認一下流程",
    "幫我做一份Excel報表",          # 做一份 + "x" in Excel must NOT be Twitter
    "幫我規劃一份旅遊行程",
])
def test_general_tasks_do_not_become_a_post(text):
    level = pi.classify(text)["level"]
    assert level not in (pi.DRAFT_CONTENT, pi.PREVIEW), f"{text} → {level}"


# ── explicit post requests: these MUST still trigger the post draft ──────────
@pytest.mark.parametrize("text", [
    "幫我寫一篇FB貼文",
    "做個IG文案",
    "生成一則PO文",
    "幫我擬一篇貼文先給我看",
    "幫我在FB發一篇關於父親節的文先給我看",
    "寫一則限動文案",
    "貼在IG的貼文幫我擬一份",
])
def test_explicit_post_requests_still_draft(text):
    level = pi.classify(text)["level"]
    assert level in (pi.DRAFT_CONTENT, pi.PREVIEW), f"{text} → {level}"


# ── the bug: query/report → research, never a post draft ─────────────────────
def test_house_market_news_report_is_research_not_draft():
    r = pi.classify("幫我查今天的房市新聞,然後告訴我詳細內容")
    assert r["level"] == pi.RESEARCH_ONLY
    assert "compose" not in r["requested_actions"]
    assert "show_preview" not in r["requested_actions"]


@pytest.mark.parametrize("text", [
    "幫我查房市新聞告訴我詳細內容",
    "查一下台積電最新消息,報給我聽",
    "搜尋今天的新聞,講重點給我",
    "幫我研究一下電動車市場,整理給我",
])
def test_report_query_variants_are_research(text):
    assert pi.classify(text)["level"] == pi.RESEARCH_ONLY, text


def test_bare_content_noun_with_report_is_not_draft():
    r = pi.classify("告訴我這篇文章的內容")
    assert r["level"] != pi.DRAFT_CONTENT
    assert "compose" not in r["requested_actions"]


# ── protect real draft requests (no false negatives) ─────────────────────────
def test_write_fb_post_is_still_draft():
    r = pi.classify("幫我寫一篇房市FB貼文")
    assert r["level"] == pi.DRAFT_CONTENT
    assert "compose" in r["requested_actions"]


def test_generic_compose_without_social_target_is_not_a_post():
    # 做一份(compose) + 內容 but NO platform / post noun → a general compose task,
    # NOT a social post draft (小言 defaults to a general assistant).
    r = pi.classify("幫我做一份房地產內容")
    assert r["level"] != pi.DRAFT_CONTENT
    assert r["level"] != pi.PREVIEW


def test_compose_with_platform_is_draft():
    # platform present → "compose content for that platform" is a genuine post draft
    r = pi.classify("在FB幫我用房市新聞弄一份內容")
    assert r["level"] in (pi.DRAFT_CONTENT, pi.PREVIEW)


def test_draft_for_review_still_preview():
    r = pi.classify("幫我寫一篇FB貼文先給我看")
    assert r["level"] in (pi.PREVIEW, pi.DRAFT_CONTENT)
    assert "show_preview" in r["requested_actions"]


def test_research_and_draft_for_review_unchanged():
    # the canonical research+draft+review request must stay PREVIEW with research
    r = pi.classify("我想發關於房地產的文章 你去搜尋最新的房地產資訊 "
                    "幫我打一份稿 發在FB上 我先看稿OK再發")
    assert r["level"] == pi.PREVIEW
    assert r["requested_actions"] == ["research", "compose", "show_preview"]


def test_plain_research_only_still_research():
    r = pi.classify("幫我查今天的房市新聞")
    assert r["level"] == pi.RESEARCH_ONLY


# ── item 3: the report message must NOT make the draft path eligible ─────────
def test_report_message_does_not_trigger_draft_path():
    from app.agent import understanding
    from app.agent.skills import social_draft_preview as sdp

    msg = "幫我查今天的房市新聞,然後告訴我詳細內容"
    u = understanding.understand(msg, {})
    assert u["content_task_level"] == pi.RESEARCH_ONLY
    # the social-post-draft fast path must NOT claim this turn
    assert sdp._eligible(msg, {"understanding": u, "has_provider": True}) is False


def test_real_draft_message_still_triggers_draft_path():
    from app.agent import understanding
    from app.agent.skills import social_draft_preview as sdp

    msg = "幫我寫一篇房市FB貼文"
    u = understanding.understand(msg, {})
    assert u["content_task_level"] == pi.DRAFT_CONTENT
    assert sdp._eligible(msg, {"understanding": u, "has_provider": True}) is True
