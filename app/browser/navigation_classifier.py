"""Navigation intent classifier (開發指令 §一).

Splits a browser_navigate target into:

  user_navigation : the user asked to OPEN a site (YouTube / Facebook / Google /
                    Maps / Gmail / general browsing). NO research-source 404 /
                    reachability / data-source-exclusion logic applies — we just
                    open it (a transient blip must not block normal browsing).
  research_source : a data source 小言 chose for a research task. THIS is where
                    URL validity + DNS/HTTP reachability matters (don't open a
                    guessed/404 data source).

The caller (or the loop) may force a role via payload `source_role`; otherwise we
classify by destination. Default is user_navigation — research validation is
OPT-IN, so YouTube etc. are never treated as a 404'd data source.
"""

from __future__ import annotations

from urllib.parse import urlparse

USER_NAVIGATION = "user_navigation"
RESEARCH_SOURCE = "research_source"

# Everyday destinations the user navigates to — never research sources.
_USER_NAV_DOMAINS = (
    "youtube.com", "youtu.be", "facebook.com", "fb.com", "instagram.com",
    "twitter.com", "x.com", "threads.com", "threads.net", "google.com", "bing.com", "maps.google.com",
    "mail.google.com", "gmail.com", "outlook.com", "spotify.com", "twitch.tv",
    "reddit.com", "linkedin.com", "tiktok.com", "netflix.com", "line.me",
)
# Open-data / property-price / structured sources — validated as research sources.
_RESEARCH_DOMAINS = (
    "data.gov.tw", "lvr.land.moi.gov.tw", "591.com.tw", "stat.gov", "gov.tw/dataset",
    "opendata", "api.", "/api/",
)


def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return ""


def is_local(url: str) -> bool:
    low = (url or "").strip().lower()
    return (low.startswith(("file:", "about:", "data:", "chrome:", "edge:"))
            or "://127.0.0.1" in low or "://localhost" in low
            or low.startswith(("http://127.0.0.1", "http://localhost")))


def classify(url: str, *, declared_role: str | None = None) -> str:
    if declared_role in (USER_NAVIGATION, RESEARCH_SOURCE):
        return declared_role
    if is_local(url):
        return USER_NAVIGATION
    host = _host(url)
    low = (url or "").lower()
    if host and any(host == d or host.endswith("." + d) for d in _USER_NAV_DOMAINS):
        return USER_NAVIGATION
    if any(d in low for d in _RESEARCH_DOMAINS):
        return RESEARCH_SOURCE
    # Default: treat as normal user navigation (research validation is opt-in).
    return USER_NAVIGATION
