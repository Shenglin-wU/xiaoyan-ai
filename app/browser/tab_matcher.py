"""Tab matcher (開發指令 §五/§六) — score how well an existing tab matches a target
site/task, so 小言 reuses a relevant open tab instead of opening another one.

Pure + offline-testable. Site-agnostic: it works from the URL/domain + a generic
task_type, never per-site hard-coding.
"""

from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import urlparse

# Generic domain -> task_type hints (not a fixed per-site flow; just classification).
_TASK_TYPE_DOMAINS = {
    "media": ("youtube.com", "youtu.be", "spotify.com", "soundcloud.com", "twitch.tv"),
    "social": ("facebook.com", "fb.com", "instagram.com", "twitter.com", "x.com", "threads.com", "threads.net"),
    "maps": ("google.com/maps", "maps.google.com", "maps.apple.com"),
    "mail": ("mail.google.com", "outlook.", "mail.yahoo"),
    "research": ("data.gov.tw", "lvr.land.moi.gov.tw", "591.com.tw", "google.com/search"),
    "shopping": ("shopee.", "momoshop", "pchome", "amazon."),
}


def domain_of(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:  # noqa: BLE001
        host = ""
    return re.sub(r"^www\.", "", host)


def _registrable(host: str) -> str:
    """Best-effort registrable domain (last two labels) — youtube.com from
    m.youtube.com, etc. Not a full PSL, but enough for matching."""
    from app.browser import site_profiles

    return site_profiles.registrable(host)


def task_type_for(url: str) -> str:
    u = (url or "").lower()
    for ttype, doms in _TASK_TYPE_DOMAINS.items():
        if any(d in u for d in doms):
            return ttype
    return "general"


def match_score(tab: dict[str, Any], target_url: str, *, task_type: str = "") -> float:
    """0..1 how well `tab` matches the target site/task. Same registrable domain is
    the strong signal; same task_type is a weaker one."""
    t_host = domain_of(tab.get("url", "")) or domain_of(tab.get("domain", ""))
    g_host = domain_of(target_url)
    if not g_host:
        return 0.0
    score = 0.0
    if t_host and (t_host == g_host):
        score = 1.0
    elif t_host and _registrable(t_host) == _registrable(g_host):
        score = 0.85
    elif task_type and task_type != "general" and task_type_for(tab.get("url", "")) == task_type:
        score = 0.5
    # a control tab never matches an external target
    if tab.get("role") == "control":
        return 0.0
    return round(score, 3)


def best_match(tabs: list[dict[str, Any]], target_url: str, *,
               task_type: str = "", min_score: float = 0.8) -> Optional[dict[str, Any]]:
    """The best reusable tab for the target, or None. Excludes control tabs."""
    tt = task_type or task_type_for(target_url)
    scored = [(match_score(t, target_url, task_type=tt), t) for t in tabs
              if t.get("role") != "control"]
    scored = [(s, t) for s, t in scored if s >= min_score]
    if not scored:
        return None
    scored.sort(key=lambda st: st[0], reverse=True)
    best = dict(scored[0][1])
    best["match_score"] = scored[0][0]
    return best
