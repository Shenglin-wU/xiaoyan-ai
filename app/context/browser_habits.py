"""Authorized browser bookmark / habits index.

This is the opt-in next layer above the basic environment snapshot. It reads
browser bookmarks by default and can read a summarized History database only
when explicitly requested. It never reads cookies, passwords, form data, cache,
or page contents.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
from typing import Any
from urllib.parse import urlparse, urlunparse

from app import paths


_BROWSERS = (
    ("chrome", ("LOCALAPPDATA", "Google", "Chrome", "User Data")),
    ("edge", ("LOCALAPPDATA", "Microsoft", "Edge", "User Data")),
    ("brave", ("LOCALAPPDATA", "BraveSoftware", "Brave-Browser", "User Data")),
)

_PROFILE_NAMES = ("Default", "Profile 1", "Profile 2", "Profile 3", "Profile 4")
_HISTORY_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)
_INDEX_PATH = paths.DATA_ROOT / "context" / "browser_habits_index.json"


def _browser_root(parts: tuple[str, ...]) -> Path | None:
    env_name, *tail = parts
    base = os.environ.get(env_name)
    if not base:
        return None
    p = Path(base).joinpath(*tail)
    return p if p.exists() else None


def _profile_dirs() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for browser, parts in _BROWSERS:
        root = _browser_root(parts)
        if not root:
            continue
        for name in _PROFILE_NAMES:
            prof = root / name
            if prof.exists():
                out.append({"browser": browser, "profile": name, "path": prof})
    return out


def _safe_url(raw: str) -> str:
    try:
        p = urlparse(raw or "")
    except Exception:  # noqa: BLE001
        return ""
    if p.scheme not in ("http", "https") or not p.netloc:
        return ""
    return urlunparse((p.scheme, p.netloc.lower(), p.path[:220], "", "", ""))


def _domain(raw: str) -> str:
    try:
        host = urlparse(raw or "").netloc.lower()
    except Exception:  # noqa: BLE001
        return ""
    return host[4:] if host.startswith("www.") else host


def _site_category(domain: str, title: str = "") -> str:
    blob = f"{domain} {title}".lower()
    if any(k in blob for k in ("google.", "bing.", "duckduckgo", "search")):
        return "search"
    if any(k in blob for k in ("youtube", "spotify", "netflix", "twitch")):
        return "media"
    if any(k in blob for k in ("facebook", "instagram", "threads", "x.com", "twitter", "linkedin")):
        return "social"
    if any(k in blob for k in ("gmail", "mail.", "outlook", "calendar")):
        return "communication"
    if any(k in blob for k in ("docs.google", "notion", "office", "sheets", "drive.google")):
        return "office"
    if any(k in blob for k in ("github", "stackoverflow", "vercel", "render", "localhost")):
        return "development"
    if any(k in blob for k in ("591", "rakuya", "house", "land", "lvr.land", "realty")):
        return "real_estate"
    if any(k in blob for k in ("maps.google", "map", "moovit")):
        return "maps"
    if any(k in blob for k in ("canva", "figma", "adobe")):
        return "design"
    return "other"


def _walk_bookmark_node(node: dict[str, Any], *, browser: str, profile: str,
                        folder: str = "") -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    typ = node.get("type")
    name = str(node.get("name") or "").strip()
    if typ == "url":
        url = _safe_url(str(node.get("url") or ""))
        dom = _domain(url)
        if url and dom:
            out.append({
                "title": name[:160] or dom,
                "url": url,
                "domain": dom,
                "category": _site_category(dom, name),
                "browser": browser,
                "profile": profile,
                "folder": folder[:120],
                "source": "bookmark",
            })
    for child in node.get("children") or []:
        child_folder = folder
        if typ == "folder" and name:
            child_folder = f"{folder}/{name}".strip("/")
        if isinstance(child, dict):
            out.extend(_walk_bookmark_node(child, browser=browser, profile=profile,
                                           folder=child_folder))
    return out


def read_bookmarks(*, limit: int = 300) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for prof in _profile_dirs():
        path = prof["path"] / "Bookmarks"
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        roots = data.get("roots") or {}
        for root_name, node in roots.items():
            if isinstance(node, dict):
                items.extend(_walk_bookmark_node(
                    node, browser=prof["browser"], profile=prof["profile"], folder=root_name))
    return items[: max(1, min(int(limit or 300), 1000))]


def _chrome_time_to_iso(value: int) -> str:
    try:
        dt = _HISTORY_EPOCH + timedelta(microseconds=int(value))
        return dt.isoformat()
    except Exception:  # noqa: BLE001
        return ""


def _history_cutoff(days: int) -> int:
    dt = datetime.now(timezone.utc) - timedelta(days=max(1, min(days, 365)))
    return int((dt - _HISTORY_EPOCH).total_seconds() * 1_000_000)


def read_history_summary(*, days: int = 30, limit: int = 80) -> list[dict[str, Any]]:
    """Read summarized Chrome-family history from a copied sqlite DB.

    Only title/domain/sanitized URL/visit_count/last_visit_time are returned.
    """
    items: list[dict[str, Any]] = []
    cutoff = _history_cutoff(days)
    sql = """
        SELECT url, title, visit_count, last_visit_time
        FROM urls
        WHERE last_visit_time >= ? AND url LIKE 'http%'
        ORDER BY visit_count DESC, last_visit_time DESC
        LIMIT ?
    """
    for prof in _profile_dirs():
        src = prof["path"] / "History"
        if not src.exists():
            continue
        tmp_name = ""
        try:
            with tempfile.NamedTemporaryFile(delete=False, suffix=".sqlite") as tmp:
                tmp_name = tmp.name
            shutil.copy2(src, tmp_name)
            with sqlite3.connect(tmp_name) as conn:
                for url, title, visit_count, last_visit_time in conn.execute(
                        sql, (cutoff, max(1, min(limit, 300)))):
                    safe = _safe_url(str(url or ""))
                    dom = _domain(safe)
                    if not safe or not dom:
                        continue
                    title = str(title or "").strip()[:160] or dom
                    items.append({
                        "title": title,
                        "url": safe,
                        "domain": dom,
                        "category": _site_category(dom, title),
                        "browser": prof["browser"],
                        "profile": prof["profile"],
                        "visit_count": int(visit_count or 0),
                        "last_visit_time": _chrome_time_to_iso(int(last_visit_time or 0)),
                        "source": "history_summary",
                    })
        except Exception:  # noqa: BLE001
            continue
        finally:
            if tmp_name:
                try:
                    os.unlink(tmp_name)
                except Exception:  # noqa: BLE001
                    pass
    # De-duplicate by URL, keeping the first high-visit row.
    seen = set()
    out = []
    for item in items:
        key = item["url"]
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
        if len(out) >= max(1, min(limit, 300)):
            break
    return out


def _current_tabs() -> list[dict[str, Any]]:
    try:
        from app.context import computer_environment as ce

        snap = ce.browser_snapshot(include_tabs=True)
        out = []
        for tab in snap.get("tabs") or []:
            dom = str(tab.get("domain") or "")
            title = str(tab.get("title") or "")[:160]
            if not dom and not title:
                continue
            out.append({
                "title": title or dom,
                "domain": dom,
                "category": _site_category(dom, title),
                "active": bool(tab.get("active")),
                "source": "current_tab",
            })
        return out
    except Exception:  # noqa: BLE001
        return []


def build_index(*, include_bookmarks: bool = True, include_history: bool = False,
                include_current_tabs: bool = True, history_days: int = 30,
                max_items: int = 120, save: bool = True) -> dict[str, Any]:
    bookmarks = read_bookmarks(limit=max_items * 2) if include_bookmarks else []
    history = read_history_summary(days=history_days, limit=max_items) if include_history else []
    tabs = _current_tabs() if include_current_tabs else []

    all_items = bookmarks + history + tabs
    domains = Counter(i.get("domain", "") for i in all_items if i.get("domain"))
    categories = Counter(i.get("category", "other") for i in all_items)
    top_domains = [
        {"domain": d, "score": c, "category": _site_category(d)}
        for d, c in domains.most_common(30)
    ]
    top_categories = [{"category": k, "score": v} for k, v in categories.most_common()]

    index = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "privacy": {
            "reads_bookmarks": bool(include_bookmarks),
            "reads_browser_history": bool(include_history),
            "reads_cookies": False,
            "reads_passwords": False,
            "reads_page_contents": False,
            "history_is_summarized": True,
        },
        "counts": {
            "bookmarks": len(bookmarks),
            "history_items": len(history),
            "current_tabs": len(tabs),
            "domains": len(domains),
        },
        "top_domains": top_domains,
        "top_categories": top_categories,
        "bookmarks": bookmarks[:max_items],
        "history_summary": history[:max_items],
        "current_tabs": tabs,
    }
    if save:
        _INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
        _INDEX_PATH.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
        index["saved_to"] = str(_INDEX_PATH)
    return index


def load_saved_index() -> dict[str, Any] | None:
    try:
        if not _INDEX_PATH.exists():
            return None
        data = json.loads(_INDEX_PATH.read_text(encoding="utf-8"))
        return {
            "generated_at": data.get("generated_at"),
            "counts": data.get("counts", {}),
            "top_domains": data.get("top_domains", [])[:20],
            "top_categories": data.get("top_categories", []),
            "privacy": data.get("privacy", {}),
            "saved": True,
        }
    except Exception:  # noqa: BLE001
        return None

