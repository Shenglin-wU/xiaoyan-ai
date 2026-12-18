"""Lightweight recent-news research for draft generation.

This module gives draft tasks a real current-source path without opening a
browser. It fetches Google News RSS, extracts source/title/date/link, and lets
the drafting layer write from those facts. If the fetch fails, callers get an
honest ``ok=False`` result and must not claim sources were found.
"""

from __future__ import annotations

import re
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Optional
from urllib.parse import quote_plus, urlparse
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET
from datetime import timezone


def _pubdate_dt(value: str):
    """Parse an RSS pubDate to an aware UTC datetime (for sorting), or None."""
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:  # noqa: BLE001
        return None


def parse_feed(raw: bytes, *, limit: int = 5, max_age_days: Optional[int] = None,
               strict: bool = False, today_only: bool = False) -> list[dict]:
    """Pure: RSS bytes → newest-first [{title, source, published_at, url}].

    Sorts by pubDate DESC (so 「今天的新聞」 gets the most recent first, not a relevance mix).
    `today_only` keeps ONLY items from the local calendar day (since local midnight — the
    correct 「今天」, handling the UTC pubDate ↔ +8 offset so yesterday isn't counted as today);
    else `max_age_days` drops items older than that rolling window. strict=False keeps the
    honest 「never empty if all old → newest available」 fallback; strict=True returns an
    EMPTY list when nothing is in range (so the caller can say 「今天沒有」, not pad with old)."""
    from datetime import datetime, timedelta

    root = ET.fromstring(raw)
    parsed = []
    for node in root.findall("./channel/item"):
        title = _text(node, "title")
        if not title:
            continue
        src_node = node.find("source")
        source = src_node.text.strip() if (src_node is not None and src_node.text) else ""
        dt = _pubdate_dt(_text(node, "pubDate"))
        parsed.append({"title": title, "source": source,
                       # Show the LOCAL (Taiwan) date, not UTC — an item published early local
                       # morning is UTC 'yesterday'; showing UTC made today's news look like 6/27.
                       "published_at": (dt.astimezone().date().isoformat() if dt
                                        else _parse_pubdate(_text(node, "pubDate"))),
                       "url": _text(node, "link"), "_dt": dt})
    _floor = datetime.min.replace(tzinfo=timezone.utc)
    parsed.sort(key=lambda x: x["_dt"] or _floor, reverse=True)        # newest first
    if today_only and parsed:
        # 「今天」= 本地日曆日：自今天本地午夜起算(aware datetime 可跨時區比較),不把昨天算進今天。
        cutoff = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        fresh = [p for p in parsed if p["_dt"] is not None and p["_dt"] >= cutoff]
        parsed = fresh if strict else (fresh or parsed)
    elif max_age_days is not None and parsed:
        cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
        fresh = [p for p in parsed if p["_dt"] is not None and p["_dt"] >= cutoff]
        # strict → honest empty when nothing in range; loose → newest available as fallback
        parsed = fresh if strict else (fresh or parsed)
    return [{k: v for k, v in p.items() if k != "_dt"} for p in parsed[:max(1, limit)]]


# Broad CATEGORY queries (國際/財經/科技…) get sparse, poorly-sorted, often-old results from
# keyword search (Google News 「國際新聞」 → newest item days old, low-quality aggregators).
# Google News' official SECTION topic feeds return today's ranked section headlines instead.
# Specific topics (台積電, 房市, 川普) keep keyword search — they surface fine there.
_SECTION_TOPICS = {
    "WORLD": ("國際", "世界", "國外", "全球"),
    "BUSINESS": ("財經", "經濟", "金融", "商業", "股市", "理財", "產業"),
    "TECHNOLOGY": ("科技", "數位", "3c"),
    "SCIENCE": ("科學", "太空"),
    "SPORTS": ("體育", "運動", "球賽", "賽事"),
    "ENTERTAINMENT": ("娛樂", "影劇", "演藝", "明星", "藝人"),
    "HEALTH": ("健康", "醫療", "養生"),
    "NATION": ("台灣", "國內", "政治", "社會", "本土"),
}
_GN_PARAMS = "hl=zh-TW&gl=TW&ceid=TW:zh-Hant"   # region/language; join with & or ? per URL
_GN_TAIL = "?" + _GN_PARAMS                      # for URLs with NO query string (TOP / section)
# Generic news words stripped before the category check, so 「國際新聞」 → 「國際」.
_GENERIC_NEWS_WORDS = ("新聞", "頭條", "快訊", "時事", "即時", "最新", "報導", "消息",
                       # 「最近台灣有什麼重大新聞」 searched the word 重大 and came back with a
                       # finance weekly, a Yahoo redesign notice and a crash in Nigeria. These
                       # say which stories, not what they are about.
                       "重大", "重要", "熱門", "近期", "最近", "今天", "今日", "本日", "有什麼")


def _without_generic_words(topic: str) -> str:
    t = (topic or "").strip()
    for w in _GENERIC_NEWS_WORDS:
        t = t.replace(w, "")
    return t.strip(" 的、，,")


def _section_for(topic: str) -> Optional[str]:
    """A broad news CATEGORY → Google News section topic code, else None.

    Match only when the topic (after stripping generic 新聞/頭條 words) EQUALS a category
    word — never a mere substring, so a SPECIFIC topic that happens to contain a category
    word (台灣台積電 / 金融科技 / 國際油價 / 全球半導體) stays on keyword search, not the section.
    """
    t = (topic or "").strip().lower()
    for w in _GENERIC_NEWS_WORDS:
        t = t.replace(w.lower(), "")
    t = t.strip()
    if not t:
        return None
    for code, words in _SECTION_TOPICS.items():
        if t in [w.lower() for w in words]:
            return code
    return None


def _feed_url(topic: str, query: str) -> str:
    """Pick the freshest feed: general → TOP headlines; a category → its section topic feed;
    a specific topic → keyword search (recency-ranked, no 「最新」 padding)."""
    if not _without_generic_words(topic):
        return "https://news.google.com/rss" + _GN_TAIL            # general TOP headlines
    section = _section_for(topic)
    if section:
        return f"https://news.google.com/rss/headlines/section/topic/{section}" + _GN_TAIL
    # The search URL already has a query string (?q=…), so join the region params with & —
    # NOT _GN_TAIL's leading ? (a second ? made hl/gl/ceid part of the q value, breaking
    # region + recency and returning near-empty/irrelevant results — the 「房地產→1 則離題」 bug).
    return "https://news.google.com/rss/search?q=" + quote_plus(query) + "&" + _GN_PARAMS


def recent_news(topic: str, *, region: str = "台灣", limit: int = 5, timeout: int = 10,
                max_age_days: Optional[int] = None, strict: bool = False,
                today_only: bool = False) -> dict[str, Any]:
    # IMPORTANT: the literal keywords 「最新 新聞」 in the search query make Google News rank by
    # RELEVANCE (surfacing weeks-old evergreen articles) instead of recency. Use just the
    # topic + 新聞; the region is set by the gl/ceid params, so 「today's news」 really gets
    # today's. (Diagnosed 6/26: 「房市 最新 新聞」→ newest 3 days old; 「房市 新聞」→ dozens today.)
    # The topic ALONE. This is a news feed, so the word 「新聞」 adds no relevance — it
    # only adds a keyword an article must also match, and that costs today's stories.
    # Measured on 2026-08-22 17:20 local, same minute, 100 items each:
    #   房地產 → 5 items from today | 房地產 新聞 → 0
    #   房市   → 15                 | 房市 新聞   → 6
    # 「今天的房地產新聞」 answered 「今天沒有找到」 all afternoon while five were sitting
    # in the plain feed. An earlier fix cut 「最新 新聞」 down to 「新聞」; the rest of it
    # had the same cost and was never measured.
    query = (topic or "").strip()
    # No topic is not an empty query: it is 「今天有什麼新聞」, and _feed_url answers it
    # with the top-headlines feed. Returning empty_query here, before that branch was
    # reached, made every general news question read 「今天沒有找到「最新」的新聞」.
    # General → TOP headlines; broad category → official section feed; specific → keyword
    # search. (Diagnosed 6/27: 「國際 新聞」keyword → newest 6/26, only 2 in range; the WORLD
    # section feed → 15 items, today's, from real media — not the old aggregator.)
    url = _feed_url(topic, query)
    try:
        req = Request(url, headers={"User-Agent": "XiaoyanAI/0.6"})
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"fetch_failed:{type(e).__name__}",
                "query": query, "items": []}
    try:
        items = parse_feed(raw, limit=limit, max_age_days=max_age_days, strict=strict,
                           today_only=today_only)
        return {"ok": bool(items), "reason": "ok" if items else "no_items",
                "query": query, "items": items}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"parse_failed:{type(e).__name__}",
                "query": query, "items": []}


# ── Google News redirect resolution ─────────────────────────────────────────
# A Google News RSS link (news.google.com/rss/articles/CBMi…) is a JS REDIRECT shell,
# not the article — reading it yields 「Google 新聞」, not real content. The modern opaque
# format can't be decoded offline. So we resolve it by SEARCHING the headline and picking
# the real publisher article (reusing web_search), then read THAT.

_AGGREGATOR_HOSTS = ("news.google.", "google.", "bing.", "search.yahoo", "duckduckgo",
                     "wikipedia.org", "grokipedia", "facebook.", "twitter.", "t.co",
                     "youtube.", "msn.com")
_SECTION_SEGS = ("category", "categories", "cate", "tag", "tags", "topic", "topics",
                 "section", "channel", "list", "index", "archive", "author", "publisher",
                 # listing / 即時新聞 landing pages — never a single article body.
                 # NOTE: bare "live" is intentionally NOT here — a liveblog article
                 # (/news/live/<id>) is readable; _has_article_signal lets a strong id
                 # through while a signal-less live listing is still rejected.
                 "livenews", "realtime", "breakingnews", "newslist",
                 "latest", "feed", "rss", "search")


def is_google_news_url(url: str) -> bool:
    return isinstance(url, str) and "news.google.com" in url


def clean_headline(title: str, source: str = "") -> str:
    """Strip Google News' trailing ' - 媒體' / ' | 媒體' suffix so the search is the headline."""
    t = (title or "").strip()
    if source:
        t = re.sub(r"\s*[-|｜–]\s*" + re.escape(source.strip()) + r"\s*$", "", t).strip()
    # also drop a generic short trailing ' - X' / ' | X' media tag (≤14 chars)
    t = re.sub(r"\s*[-|｜–]\s*[^-|｜–]{1,14}$", "", t).strip()
    return t


def _has_article_signal(path: str) -> bool:
    """A REAL article url carries a positive signal: a long numeric id, a page
    extension, or a multi-word title slug. Section/landing/listing paths carry none —
    `livenews/house`, `latest-news`, `world-news`, `/2026/06/27/` — so they are NOT
    treated as articles. (The old `\\d{3,}` + short-hyphen-slug heuristics falsely
    accepted 4-digit years and 「分類詞-news」 listing slugs.)"""
    low = path.lower()
    last = low.rstrip("/").split("/")[-1] if low else ""
    if re.search(r"\d{5,}", low):                     # real article id, not a 4-digit year
        return True
    if low.endswith((".html", ".htm", ".aspx", ".shtml")):
        return True
    # a dated article: /YYYY/MM/DD/<slug> — the dominant shape at Guardian/NYT/BBC/WaPo.
    # Require a REAL date block (year / month-num-or-abbr / day), then a non-numeric slug:
    # a pure date archive ends at the day (numeric last) and a /YYYY/<category> page lacks
    # the month+day, so both are rejected. Structural, no section word-list.
    if (re.search(r"(?:^|/)(?:19|20)\d{2}/(?:\d{1,2}|[a-z]{3,9})/\d{1,2}/", low + "/")
            and last and not last.isdigit()):
        return True
    # a headline slug: several hyphen-joined words (taiwan-housing-price-surge-today),
    # or one long token. A short 「分類詞-news」 slug (latest-news/world-news) is NOT enough
    # (structurally identical to a real 2-word slug; we let the date/id signal carry those).
    if "-" in last:
        return last.count("-") >= 2 or len(last) >= 20
    return len(last) >= 20


def _looks_article(url: str) -> bool:
    try:
        p = urlparse(url)
    except Exception:  # noqa: BLE001
        return False
    path = (p.path or "").strip("/")
    if not path:
        return False                                  # homepage
    segs = path.lower().split("/")
    if any(s in _SECTION_SEGS for s in segs):
        return False                                  # category/publisher/section/listing page
    return _has_article_signal(path)


def pick_article_url(results: list, source: str = "") -> Optional[str]:
    """From web_search results pick the best REAL article url: drop aggregators/search/
    social/wikipedia; prefer an article-looking page over a homepage/section."""
    cands = []
    for r in (results or []):
        u = (r.get("url") or "").strip()
        if not u.startswith("http"):
            continue
        host = (urlparse(u).netloc or "").lower()
        if any(b in host for b in _AGGREGATOR_HOSTS):
            continue
        cands.append(u)
    if not cands:
        return None
    # Only return a url that actually LOOKS like an article. If search surfaced just
    # section/landing pages, return None so the caller stays honest ("找不到原文，
    # 點連結看") instead of reading a 版面頁 and producing junk.
    article = [u for u in cands if _looks_article(u)]
    return article[0] if article else None


def resolve_article_url(title: str, source: str = "", *,
                        search: Optional[Callable] = None) -> Optional[str]:
    """Resolve a Google News headline to a real publisher article url via web_search.
    `search` is injectable for offline tests. None when nothing usable is found."""
    headline = clean_headline(title, source)
    if not headline:
        return None
    if search is None:
        from app.research import web_search as ws
        search = ws.search
    try:
        sr = search(headline, max_results=6)
    except Exception:  # noqa: BLE001
        return None
    if not sr.get("ok"):
        return None
    return pick_article_url(sr.get("results") or [], source)


def _text(node, name: str) -> str:
    child = node.find(name)
    return (child.text or "").strip() if child is not None and child.text else ""


def _parse_pubdate(value: str) -> str:
    if not value:
        return ""
    try:
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).date().isoformat()
    except Exception:  # noqa: BLE001
        return value[:40]
