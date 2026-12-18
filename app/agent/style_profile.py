"""Posting-style learning (Module C1) — the core of "write in MY voice".

extract_style() analyses a batch of the user's own posts into a structured style
profile: tone, average sentence length, emoji frequency/types, hashtag habits,
opening/closing patterns, punctuation habits, paragraph structure, bullet usage,
frequent vocabulary, plus a natural-language style description for injection.

Design: the measurable metrics are computed in PURE PYTHON (always available,
offline-testable, honest) and an LLM optionally enriches the tone tags + natural
description — but it is never required, so this works with or without an API key.

Storage is the DB settings table (one profile per install) — never a forbidden
path. style_directive() renders the profile into a concise instruction string
that the draft/compose path injects so future posts match the user's voice.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from app.db import database

_PROFILE_KEY = "posting_style_profile"

# A broad emoji range (pictographs, emoticons, symbols, transport, flags, dingbats).
_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\U00002190-\U000021FF\U00002B00-\U00002BFF\U0000FE00-\U0000FE0F\U00002700-\U000027BF]",
    flags=re.UNICODE,
)
_HASHTAG_RE = re.compile(r"#\S+")
_SENT_SPLIT = re.compile(r"[。！？!?\n]+")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT.split(text or "") if s.strip()]


def compute_metrics(posts: list[str]) -> dict[str, Any]:
    """Pure deterministic style metrics over the posts (no LLM, no network)."""
    posts = [p for p in (posts or []) if (p or "").strip()]
    n = len(posts)
    if not n:
        return {"sample_count": 0}

    sent_lengths, emojis, hashtags = [], [], []
    para_counts, bullet_posts = [], 0
    openings, closings = [], []
    excl = ques = ellipsis = 0
    words: Counter = Counter()

    for p in posts:
        sents = _sentences(p)
        sent_lengths.extend(len(s) for s in sents)
        emojis.extend(_EMOJI_RE.findall(p))
        hashtags.extend(_HASHTAG_RE.findall(p))
        paras = [ln for ln in p.splitlines() if ln.strip()]
        para_counts.append(len(paras))
        if re.search(r"(^|\n)\s*([-*•·]|\d+[.、)])\s", p):
            bullet_posts += 1
        if sents:
            openings.append(sents[0][:12])
            closings.append(sents[-1][:12])
        excl += p.count("！") + p.count("!")
        ques += p.count("？") + p.count("?")
        ellipsis += len(re.findall(r"\.{3,}|…+", p))
        for w in re.findall(r"[一-鿿]{2,4}", p):
            words[w] += 1

    avg_sent = round(sum(sent_lengths) / len(sent_lengths), 1) if sent_lengths else 0
    emoji_per_post = round(len(emojis) / n, 2)
    hashtag_per_post = round(len(hashtags) / n, 2)
    top_emoji = [e for e, _ in Counter(emojis).most_common(6)]
    top_hashtags = [h for h, _ in Counter(hashtags).most_common(8)]
    top_words = [w for w, _ in words.most_common(12)]

    return {
        "sample_count": n,
        "avg_sentence_length": avg_sent,
        "emoji_per_post": emoji_per_post,
        "emoji_level": _bucket(emoji_per_post, (0.3, 1.5)),  # none/low/high-ish
        "top_emoji": top_emoji,
        "hashtag_per_post": hashtag_per_post,
        "uses_hashtags": hashtag_per_post >= 0.5,
        "top_hashtags": top_hashtags,
        "avg_paragraphs": round(sum(para_counts) / n, 1) if para_counts else 0,
        "uses_bullets": bullet_posts >= max(1, n // 2),
        "exclaim_per_post": round(excl / n, 2),
        "question_per_post": round(ques / n, 2),
        "ellipsis_per_post": round(ellipsis / n, 2),
        "common_openings": _dedup(openings)[:5],
        "common_closings": _dedup(closings)[:5],
        "frequent_words": top_words,
    }


def _bucket(value: float, thresholds: tuple[float, float]) -> str:
    lo, hi = thresholds
    if value < lo:
        return "none"
    if value < hi:
        return "low"
    return "high"


def _dedup(items: list[str]) -> list[str]:
    seen, out = set(), []
    for it in items:
        if it and it not in seen:
            seen.add(it)
            out.append(it)
    return out


def _deterministic_description(m: dict[str, Any]) -> str:
    if not m.get("sample_count"):
        return "尚無足夠樣本可分析。"
    bits = [f"句子平均約 {m['avg_sentence_length']} 字"]
    el = m["emoji_level"]
    bits.append("幾乎不用 emoji" if el == "none" else
                ("偶爾用 emoji" if el == "low" else "常用 emoji"))
    if m.get("top_emoji"):
        bits.append("常用 " + "".join(m["top_emoji"][:4]))
    bits.append("會帶 hashtag" if m.get("uses_hashtags") else "很少用 hashtag")
    if m.get("uses_bullets"):
        bits.append("喜歡條列重點")
    if m.get("exclaim_per_post", 0) >= 1:
        bits.append("語氣偏熱情（常用驚嘆號）")
    return "、".join(bits) + "。"


def _llm_enrich(posts: list[str], metrics: dict[str, Any]) -> dict[str, Any]:
    """風格描述:用確定性(deterministic)分析。小言 只用 Gemini 當大腦,不再走外部
    (OpenAI)風格分析;此處給穩定的本機描述,永不失敗、不需要任何額外金鑰。"""
    return {"tone_tags": [], "description": _deterministic_description(metrics)}


def extract_style(posts: list[str]) -> dict[str, Any]:
    """Analyse posts into a style profile (deterministic metrics + optional LLM
    enrichment). Honest: with no posts it returns sample_count=0."""
    metrics = compute_metrics(posts)
    if not metrics.get("sample_count"):
        return {**metrics, "tone_tags": [], "description": "尚無足夠樣本可分析。"}
    enriched = _llm_enrich(posts, metrics)
    return {**metrics, **enriched}


def save_profile(profile: dict[str, Any]) -> None:
    database.set_setting(_PROFILE_KEY, profile)


def load_profile() -> dict[str, Any] | None:
    return database.get_setting(_PROFILE_KEY, None)


def clear_profile() -> None:
    database.set_setting(_PROFILE_KEY, None)


def summary(profile: dict[str, Any]) -> str:
    """A short human-facing confirmation of what was learned."""
    if not profile or not profile.get("sample_count"):
        return "沒有足夠的貼文可以學習風格。"
    parts = [f"已從 {profile['sample_count']} 篇貼文學到你的發文風格：",
             profile.get("description", "")]
    if profile.get("tone_tags"):
        parts.append("語氣標籤：" + "、".join(profile["tone_tags"]))
    if profile.get("top_hashtags"):
        parts.append("常用 hashtag：" + " ".join(profile["top_hashtags"][:5]))
    return "\n".join(p for p in parts if p)


def style_directive(profile: dict[str, Any] | None) -> str:
    """Render the profile into a concise instruction string for the draft path."""
    if not profile or not profile.get("sample_count"):
        return ""
    bits = [f"句長約 {profile.get('avg_sentence_length')} 字"]
    el = profile.get("emoji_level")
    if el == "none":
        bits.append("不要用 emoji")
    elif el == "low":
        bits.append("少量 emoji" + ("（如 " + "".join(profile.get("top_emoji", [])[:3]) + "）"
                                    if profile.get("top_emoji") else ""))
    elif el == "high":
        bits.append("適量穿插 emoji" + ("（如 " + "".join(profile.get("top_emoji", [])[:3]) + "）"
                                       if profile.get("top_emoji") else ""))
    if profile.get("uses_hashtags"):
        tags = " ".join(profile.get("top_hashtags", [])[:4])
        bits.append("結尾帶 hashtag" + (f"（風格如 {tags}）" if tags else ""))
    else:
        bits.append("少用或不用 hashtag")
    if profile.get("uses_bullets"):
        bits.append("可用條列呈現重點")
    if profile.get("tone_tags"):
        bits.append("語氣：" + "、".join(profile["tone_tags"][:4]))
    desc = profile.get("description")
    head = "撰寫發文草稿時，請依使用者本人的發文風格："
    line = head + "；".join(bits) + "。"
    if desc:
        line += f"（整體風格：{desc}）"
    return line
