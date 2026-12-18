"""One collection round over a profile's APPROVED sources (no AI, nothing spent).

For each source: read it politely (fetch.py), turn what came back into items
(feeds.py), keep each NEW item once - the same address, the same text or the same
headline seen before is not stored again - with its evidence and how far it can be
trusted, and remember how the source did. A source that fails is skipped and the round
goes on; one that fails on three different days in a row is paused and the owner is
told. Network time happens outside the database lock.

Reliability of an item (`reliability`), always with the reasons in `flags`:
  official      the address is a government or school site, or the owner marked it official
  authorized    a website the owner authorised
  news          a story found under a news subject the owner authorised (headline only)
  lead          a feed entry that points to a site NOT on the list - a lead, never evidence
  low_quality   a known content farm or spam - kept as a lead, never as evidence
Flags: no_date, date_from_page_text, stale, headline_only, looks_like_instructions,
outside_authorized_site.
"""

from __future__ import annotations

import hashlib
import re
import time
from datetime import date, datetime
from typing import Any, Optional
from urllib.parse import urlparse, urlunparse

from app.research import source_quality
from app.research.desk import feeds, fetch, sources, store

FAIL_DAYS_TO_PAUSE = 3
MIN_SUMMARY_FOR_EXCERPT = 20          # a shorter summary sends us to read the story page itself
RELIABILITY_ZH = {"official": "官方來源", "authorized": "你授權的網站", "news": "新聞（只有標題）",
                  "lead": "連到授權清單以外的網站（只當線索）", "low_quality": "內容農場或垃圾內容（只當線索）"}
EVIDENCE_GRADES = ("official", "authorized", "news")     # what may back a fact; the rest are leads
FLAG_ZH = {"no_date": "沒有發布日期", "date_from_page_text": "日期是從頁面文字找到的", "stale": "超過時效",
           "headline_only": "只有標題，沒讀到內文", "looks_like_instructions": "內容裡有像是對 AI 下指令的文字（當資料看，不會照做）",
           "outside_authorized_site": "不在授權的網站上（只當線索）"}


def _canonical(url: str) -> str:
    try:
        p = urlparse((url or "").strip())
    except ValueError:
        return url or ""
    query = "&".join(q for q in (p.query or "").split("&") if q and not q.lower().startswith(("utm_", "fbclid", "gclid")))
    return urlunparse((p.scheme.lower(), (p.netloc or "").lower(), p.path or "/", "", query, ""))


def _title_key(title: str) -> str:
    return re.sub(r"[\s\W_]+", "", (title or "").lower())[:60]


def _hash(text: str) -> str:
    return hashlib.sha1(re.sub(r"\s+", "", text or "").encode("utf-8")).hexdigest()


def _today(now: float) -> str:
    from zoneinfo import ZoneInfo

    return datetime.fromtimestamp(now, ZoneInfo("Asia/Taipei")).date().isoformat()


def judge(item: dict[str, Any], source: dict[str, Any], *, freshness_days: int, today: str) -> tuple[str, list[str]]:
    """(reliability, flags) for one item from one source."""
    flags: list[str] = []
    host = sources.host_of(item.get("final_url") or item["url"])
    outside = (source.get("kind") != "news" and bool(host)
               and sources.site_of(item.get("final_url") or item["url"]) != source.get("site"))
    if source_quality.low_quality(item["url"], item.get("title") or ""):
        reliability = "low_quality"
    elif source.get("kind") == "news":
        reliability = "news"
        flags.append("headline_only")
    elif outside:
        reliability = "lead"                               # a link to another site: a lead only
        flags.append("outside_authorized_site")
    elif source.get("official") or sources.is_official_host(host):
        reliability = "official"
    else:
        reliability = "authorized"
    if not item.get("published_at"):
        flags.append("no_date")
    else:
        if item.get("date_from_text"):
            flags.append("date_from_page_text")
        try:
            age = (date.fromisoformat(today) - date.fromisoformat(item["published_at"])).days
            if age > freshness_days:
                flags.append("stale")
        except ValueError:
            flags.append("no_date")
    if feeds.looks_like_instructions(f"{item.get('title')} {item.get('summary')}"):
        flags.append("looks_like_instructions")
    return reliability, flags


def _read_source(source: dict, profile: dict, budget: dict[str, int], known: frozenset = frozenset()) -> dict[str, Any]:
    """Fetch and parse one source (network). {ok, items, why, pages_read}."""
    got = fetch.get(source["url"], purpose=f"source:{source['kind']}")
    if not got.get("ok"):
        return {"ok": False, "items": [], "why": got.get("why") or got.get("error") or "沒有讀到", "error": got.get("error")}
    words = [w for p in profile.get("pillars") or [] for w in [p["name"], *p.get("keywords", [])]]
    limit = int(profile.get("max_items_per_source") or 15)
    if source["kind"] == "page":
        from app.browser import web_read

        ext = web_read.extract_readable(got["text"])
        if not ext.get("text"):
            return {"ok": False, "items": [], "why": "這個網頁讀不到文字（可能要登入或靠 JavaScript）", "error": "no_text"}
        item = feeds.page_item(ext["text"], ext.get("title") or "", got.get("final_url") or source["url"])
        item["excerpt"] = feeds.excerpt(ext["text"], words)
        return {"ok": True, "items": [item], "why": got.get("why", ""), "pages_read": 0}
    try:
        parsed = feeds.parse_feed(got["text"], limit=limit)
    except ValueError:
        return {"ok": False, "items": [], "why": "這個網址不是 RSS／Atom 格式", "error": "not_a_feed"}
    for it in parsed:
        if source["kind"] == "news":
            it["title"] = feeds.clean_news_title(it["title"], it.get("publisher") or "")
            it["excerpt"] = it["title"]                      # the headline is all that was read
            continue
        it["excerpt"] = feeds.excerpt(it.get("summary") or "", words)
        if len(it["excerpt"]) < MIN_SUMMARY_FOR_EXCERPT and budget["pages"] > 0 \
                and _canonical(it["url"]) not in known and sources.site_of(it["url"]) == source.get("site"):
            budget["pages"] -= 1
            page = fetch.get(it["url"], purpose="story")
            if page.get("ok"):
                from app.browser import web_read

                ext = web_read.extract_readable(page["text"])
                if ext.get("text"):
                    it["excerpt"] = feeds.excerpt(ext["text"], words)
                    it["final_url"] = page.get("final_url") or it["url"]
                    it["read_story"] = True
    return {"ok": True, "items": parsed, "why": got.get("why", "")}


def collect(profile: dict[str, Any], *, now: Optional[float] = None) -> dict[str, Any]:
    """One round. {run_id, sources: [{id, name, ok, new, seen, why}], new_items, requests}."""
    key = profile["key"]
    now = now or time.time()
    today = _today(now)
    freshness = int(profile.get("freshness_days") or 14)
    states = store.source_state(key)
    journal_start = len(fetch.JOURNAL)
    budget = {"pages": int(profile.get("max_pages_per_run") or 3)}
    with store.connect(key) as con:
        run_id = store.start_run(con)
        # what is already stored: its story page is never read again
        known = frozenset(r[0] for r in con.execute("SELECT url FROM items").fetchall())
    results: list[dict[str, Any]] = []
    new_total = 0
    for src in sources.approved(profile):
        state = states.get(src["id"]) or {}
        if state.get("paused"):
            results.append({"id": src["id"], "name": src["name"], "ok": False, "new": 0, "seen": 0,
                            "why": f"這個來源暫停中：{state.get('paused_reason') or ''}"})
            continue
        try:
            read = _read_source(src, profile, budget, known)
        except Exception as exc:  # noqa: BLE001 - one source never stops the round
            read = {"ok": False, "items": [], "why": f"讀取時出錯（{type(exc).__name__}）", "error": "exception"}
        new = seen = 0
        with store.connect(key) as con:
            if not read["ok"]:
                fail_days = int(state.get("fail_days") or 0)
                if state.get("last_fail_day") != today:
                    fail_days += 1
                paused = fail_days >= FAIL_DAYS_TO_PAUSE
                store.save_state(con, src["id"], last_try=now, fail_days=fail_days, last_fail_day=today,
                                 last_error=read.get("why"), paused=1 if paused else 0,
                                 paused_reason=f"連續 {fail_days} 天讀不到（{read.get('why')}）" if paused else None)
                if paused:
                    _notify(profile, src, read.get("why") or "")
                results.append({"id": src["id"], "name": src["name"], "ok": False, "new": 0, "seen": 0,
                                "why": read.get("why") or "沒有讀到", "fail_days": fail_days, "paused": paused})
                continue
            for it in read["items"]:
                url = _canonical(it.get("final_url") or it["url"])
                text = it.get("excerpt") or it.get("title") or ""
                item_id = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
                content_hash = _hash(f"{it.get('title')}|{text}")
                title_key = _title_key(it.get("title") or "")
                dup = store.find_duplicate(con, item_id=item_id, content_hash=content_hash, title_key=title_key)
                if dup:
                    store.seen_again(con, dup["id"], now)
                    seen += 1
                    continue
                reliability, flags = judge(it, src, freshness_days=freshness, today=today)
                if it.get("read_story"):
                    flags = [f for f in flags if f != "headline_only"]
                store.put_item(con, {"id": item_id, "source_id": src["id"], "kind": src["kind"], "url": url,
                                     "final_url": it.get("final_url") or url, "title": it.get("title") or url,
                                     "publisher": it.get("publisher") or src.get("name") or "",
                                     "published_at": it.get("published_at") or "", "retrieved_at": now,
                                     "excerpt": text, "content_hash": content_hash, "title_key": title_key,
                                     "reliability": reliability, "flags": flags, "run_id": run_id})
                new += 1
            store.save_state(con, src["id"], last_ok=now, last_try=now, fail_days=0, last_fail_day=None,
                             last_error=None, last_new=new)
        new_total += new
        results.append({"id": src["id"], "name": src["name"], "ok": True, "new": new, "seen": seen,
                        "why": read.get("why") or ""})
    requests = fetch.JOURNAL[journal_start:]
    with store.connect(key) as con:
        store.finish_run(con, run_id, results, requests)
    return {"run_id": run_id, "sources": results, "new_items": new_total, "requests": requests}


def _notify(profile: dict, src: dict, why: str) -> None:
    try:
        from app.runtime import notifications

        notifications.add("alert", f"研究來源「{src['name']}」已暫停",
                          f"連續 {FAIL_DAYS_TO_PAUSE} 天讀不到（{why}）。{profile.get('account') or ''}的研究會先不讀它，請你看一下來源還對不對。")
    except Exception:  # noqa: BLE001 - a notice never stops the round
        pass


def resume_source(key: str, source_id: str) -> None:
    with store.connect(key) as con:
        store.save_state(con, source_id, paused=0, paused_reason=None, fail_days=0, last_fail_day=None)


def due(profile: dict[str, Any], *, now: Optional[float] = None, every_h: float = 20.0) -> bool:
    """Should the daily round run now? Only when the owner turned automatic collection on."""
    if not profile.get("enabled") or not profile.get("auto_collect") or not sources.approved(profile):
        return False
    last = store.runs(profile["key"], limit=1)
    return not last or (now or time.time()) - float(last[0].get("started") or 0) >= every_h * 3600


def recent_items(key: str, *, within_days: int, now: Optional[float] = None) -> list[dict[str, Any]]:
    """Items dated within `within_days`, or undated ones read within that time. Whether an
    item is still fresh is judged again by whoever uses it, on today's date."""
    now = now or time.time()
    today = date.fromisoformat(_today(now))
    out = []
    for it in store.items(key, limit=400):
        try:
            if it.get("published_at"):
                if (today - date.fromisoformat(it["published_at"])).days > within_days:
                    continue
            elif now - float(it.get("retrieved_at") or 0) > within_days * 86400:
                continue
        except ValueError:
            continue
        out.append(it)
    return out


def describe(item: dict[str, Any]) -> dict[str, Any]:
    """An item as the page shows it: reliability and flags in words."""
    return {**item, "reliability_zh": RELIABILITY_ZH.get(item.get("reliability") or "", item.get("reliability")),
            "flags_zh": [FLAG_ZH.get(f, f) for f in item.get("flags") or []]}
