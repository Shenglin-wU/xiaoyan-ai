"""The sources a profile may read - only the ones the owner put on the list.

Three kinds, each read for free:

  news   a news SUBJECT the owner names (「居家節能」). Read as Google News' public RSS
         feed for that subject: headline, publisher, date and link per story. Only the
         headline is kept as the excerpt - the story itself sits behind a redirect.
  feed   a website's own RSS / Atom feed (its address). The feed's summary is the
         excerpt; when it is too short, the story page on THAT site may be read (a few
         per round), never a page on another site.
  page   one public page, read whole - for a notice board or a page that changes.

A source is used only after the owner approved it (`approved`). Search results, links
inside pages and redirects to other sites are never followed to new sources.
"""

from __future__ import annotations

import hashlib
import re
import time
from typing import Any, Optional
from urllib.parse import urlparse

KINDS = ("news", "feed", "page")
KIND_NAMES = {"news": "新聞主題", "feed": "網站的 RSS／Atom", "page": "公開網頁"}
_OFFICIAL_SUFFIXES = (".gov.tw", ".gov", ".edu.tw", ".gov.uk", ".go.jp")
DEFAULTS = {"enabled": False, "auto_collect": False, "freshness_days": 14, "max_items_per_source": 15,
            "max_pages_per_run": 3, "pillars": [], "sources": []}


def host_of(url: str) -> str:
    try:
        return (urlparse(url or "").hostname or "").lower()
    except ValueError:
        return ""


def site_of(url: str) -> str:
    """The registrable site (three labels for a country's second level)."""
    from app.browser import site_profiles

    return site_profiles.registrable(host_of(url)) or host_of(url)


def is_official_host(host: str) -> bool:
    return any((host or "").endswith(s) for s in _OFFICIAL_SUFFIXES)


def news_feed_url(query: str) -> str:
    from app.agent import news_research

    return news_research._feed_url(query, query.strip())


def source_id(kind: str, target: str) -> str:
    return kind[0] + hashlib.sha1(f"{kind}|{target.strip()}".encode("utf-8")).hexdigest()[:10]


def make_source(kind: str, target: str, *, name: str = "", pillar: str = "", approved: bool = False,
                official: Optional[bool] = None) -> dict[str, Any]:
    """A source entry. Raises ValueError for one that cannot be read safely."""
    kind = (kind or "").strip()
    target = (target or "").strip()
    if kind not in KINDS:
        raise ValueError("不認得的來源種類")
    if not target:
        raise ValueError("來源是空的")
    if kind == "news":
        if len(target) > 40 or re.search(r"https?://", target):
            raise ValueError("新聞主題請寫成幾個字的主題，不是網址")
        url = news_feed_url(target)
    else:
        url = target
        p = urlparse(url)
        if p.scheme != "https" and p.scheme != "http":
            raise ValueError("網站來源要是 http 或 https 的網址")
        if not p.hostname:
            raise ValueError("網址看不出網站")
    host = host_of(url)
    return {"id": source_id(kind, target), "kind": kind, "target": target, "url": url,
            "name": name or (f"新聞：{target}" if kind == "news" else host),
            "host": host, "site": site_of(url), "pillar": pillar,
            "official": is_official_host(host) if official is None else bool(official),
            "approved": bool(approved), "approved_at": time.time() if approved else None,
            "added_at": time.time()}


def normalise(profile: Optional[dict]) -> dict[str, Any]:
    out = {**DEFAULTS, **(profile or {})}
    pillars = []
    for p in out.get("pillars") or []:
        if isinstance(p, str):
            p = {"name": p, "keywords": []}
        name = str((p or {}).get("name") or "").strip()
        if name:
            words = [w.strip() for w in (p.get("keywords") or []) if str(w).strip()]
            pillars.append({"name": name, "keywords": words})
    out["pillars"] = pillars
    out["sources"] = [s for s in out.get("sources") or [] if isinstance(s, dict) and s.get("kind") in KINDS]
    return out


def approved(profile: dict) -> list[dict]:
    return [s for s in normalise(profile)["sources"] if s.get("approved")]


def profile_for_assignment(assignment: dict) -> dict[str, Any]:
    """The research profile of a standing assignment: its research settings, plus what the
    assignment already says (goal, readers, topics as pillars, what to avoid - the
    account's own rules and the owner's later 「不要寫…」)."""
    from app.social import editorial_memory

    spec = assignment.get("spec") or {}
    prof = normalise(spec.get("research"))
    if not prof["pillars"]:
        prof["pillars"] = [{"name": t, "keywords": []} for t in (spec.get("topics") or []) if t]
    prof["goal"] = str(spec.get("goal") or "")
    prof["audience"] = str(spec.get("audience") or "")
    prof["avoid"] = [w for w in (spec.get("avoid") or []) + editorial_memory.load(assignment["id"])["avoid"] if w]
    prof["key"] = f"assignment-{int(assignment['id'])}"
    prof["account"] = str(spec.get("account") or assignment.get("title") or "")
    return prof
