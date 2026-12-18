"""Module C — posting-style extraction, storage, directive, and C3 injection."""

from __future__ import annotations

import pytest

from app.agent import router, style_profile


@pytest.fixture(autouse=True)
def _clean():
    style_profile.clear_profile()
    yield
    style_profile.clear_profile()


_POSTS = [
    "今天成交一間三房！😆 屋主超佛心～ #房市 #成交",
    "週末帶看新案，景觀無敵 🏙️ 想看私訊我 #賞屋",
    "看房一定要看採光跟通風 ✨ 比裝潢重要 #買房筆記",
    "恭喜屋主交屋！🎉 謝謝信任 #房仲日常",
]


# ── C1: metrics + extraction ────────────────────────────────────────────────
def test_compute_metrics_detects_emoji_and_hashtags():
    m = style_profile.compute_metrics(_POSTS)
    assert m["sample_count"] == 4
    assert m["emoji_per_post"] > 0
    assert m["uses_hashtags"] is True
    assert m["avg_sentence_length"] > 0


def test_extract_style_empty_is_honest():
    assert style_profile.extract_style([])["sample_count"] == 0
    assert style_profile.extract_style([])["description"] == "尚無足夠樣本可分析。"


def test_save_load_roundtrip():
    prof = style_profile.extract_style(_POSTS)
    style_profile.save_profile(prof)
    assert style_profile.load_profile()["sample_count"] == 4


# ── directive ───────────────────────────────────────────────────────────────
def test_style_directive_reflects_profile():
    prof = style_profile.extract_style(_POSTS)
    d = style_profile.style_directive(prof)
    assert "發文風格" in d and "hashtag" in d


def test_style_directive_empty_without_profile():
    assert style_profile.style_directive(None) == ""
    assert style_profile.style_directive({"sample_count": 0}) == ""


# ── C3: router injection ────────────────────────────────────────────────────
def test_c3_injects_for_content_task_with_profile():
    style_profile.save_profile(style_profile.extract_style(_POSTS))
    note = router._style_directive_for({"content_task_level": "draft_content"})
    assert note and "發文風格" in note


def test_c3_silent_for_non_content_task():
    style_profile.save_profile(style_profile.extract_style(_POSTS))
    assert router._style_directive_for({"intent": "real_price_query"}) == ""


def test_c3_silent_without_profile():
    assert router._style_directive_for({"content_task_level": "draft_content"}) == ""
