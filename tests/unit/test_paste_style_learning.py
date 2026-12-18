"""Paste-to-learn: the user pastes their own posts and says "learn my style" -> learn
via learn_posting_style (same extract_style / output as the visual path), with NO vision
crawl. Reliable path: no drift, no mis-judge, no filter failure."""

from __future__ import annotations

import uuid

import pytest

from app.agent import router, style_profile

_P1 = "今天看了一場很棒的電影，真心推薦給大家去看看"
_P2 = "週末去爬山，天氣超好，心情也跟著好起來了"
_P3 = "分享一個我最近超愛用的小工具，省了我好多時間"


@pytest.fixture(autouse=True)
def _clean():
    style_profile.clear_profile()
    yield
    style_profile.clear_profile()


# ── splitting pasted posts ──────────────────────────────────────────────────
def test_split_blank_line_separated():
    msg = f"學我這些貼文的風格：\n\n{_P1}\n\n{_P2}\n\n{_P3}"
    assert router._split_pasted_posts(msg) == [_P1, _P2, _P3]


def test_split_numbered():
    msg = f"學我的風格\n1. {_P1}\n2. {_P2}"
    assert router._split_pasted_posts(msg) == [_P1, _P2]


def test_split_single_newlines():
    msg = f"學這些貼文：\n{_P1}\n{_P2}"
    assert router._split_pasted_posts(msg) == [_P1, _P2]


# ── (Check) N pasted posts -> learns N, profile saved, style_analysis card ──
def test_paste_learns_and_outputs_style_analysis():
    msg = f"學我這些貼文的風格：\n\n{_P1}\n\n{_P2}\n\n{_P3}"
    env = router._resolve_paste_style_learning(msg, "c1")
    assert env is not None
    assert env["meta"]["reason"] == "style_learning_from_paste"
    assert env["meta"]["read_post_count"] == 3                  # learned exactly N=3
    assert env["content_block"]["type"] == "style_analysis"     # same card as the visual path
    assert "你的發文風格" in env["content_block"]["title"]
    # profile actually saved (same store the draft path reads)
    saved = style_profile.load_profile()
    assert saved and saved.get("sample_count") == 3


# ── (Exit) too few -> honest "paste more", NOT a crawl / draft ──────────────
def test_one_post_asks_for_more():
    msg = f"學我的風格：\n\n{_P1}"     # a single (long enough) pasted post
    env = router._resolve_paste_style_learning(msg, "c1")
    assert env is not None
    assert env["meta"]["reason"] == "style_learning_from_paste_too_few"
    assert "多貼幾篇" in env["friendly_message"]
    assert "content_block" not in env


def test_crawl_command_without_body_is_not_paste():
    # "去FB學我的發文習慣" has the cue but NO pasted body -> None (crawl path handles it)
    assert router._resolve_paste_style_learning("去FB學我的發文習慣", "c1") is None
    assert router._resolve_paste_style_learning("學我的風格", "c1") is None


# ── end-to-end via handle_chat, WITHOUT an AI key (deterministic path) ───────
def test_handle_chat_paste_path_no_provider_needed():
    conv = "paste_" + uuid.uuid4().hex
    msg = f"學我這些貼文的風格：\n\n{_P1}\n\n{_P2}\n\n{_P3}"
    env = router.handle_chat(msg, conv)
    assert env["meta"]["reason"] == "style_learning_from_paste"   # dispatched here, no FB crawl
    assert env.get("content_blocks")                              # rendered as a card
    assert style_profile.load_profile().get("sample_count") == 3
