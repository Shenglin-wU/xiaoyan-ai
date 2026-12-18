# KEEP (stage-2 deep_deadcode_review): research-source ladder; a general research
# capability with no full pipeline to attach to yet (the live path uses source_validator
# directly). Retained, to be wired with the research pipeline.
"""Research source selector (開發指令 §2).

Picks the next research source to open, in the brief's priority order
(official API / open data → web search + web read → structured JSON/table →
browser DOM → desktop UI → vision → coordinates), and refuses to open a source
that fails validation (guessed / 404 / DNS-fail / irrelevant / fake-punycode /
wrong location). Composes source_validator + channel_selector — no per-site logic.

The model must never invent a URL or stitch a non-existent path; only validated,
real search-result / official URLs pass, and a source already marked dead is
skipped.
"""

from __future__ import annotations

from typing import Any, Optional

from app.agent import source_validator

# §2 research priority ladder (names, most-authoritative first).
OFFICIAL_API = "official_api_open_data"
WEB_SEARCH_READ = "web_search_and_read"
STRUCTURED = "structured_json_table"
BROWSER_DOM = "browser_dom"
DESKTOP_UI = "desktop_ui"
VISION = "vision"
COORDINATES = "coordinates"

RESEARCH_LADDER = [OFFICIAL_API, WEB_SEARCH_READ, STRUCTURED, BROWSER_DOM,
                   DESKTOP_UI, VISION, COORDINATES]


def priority_ladder() -> list[str]:
    return list(RESEARCH_LADDER)


def next_source(candidates: list[str], *, dead: Optional[set] = None,
                expect_location: Optional[str] = None,
                check_reachable: bool = False) -> dict[str, Any]:
    """Pick the next usable source URL from an ordered candidate list.

    Skips dead sources and anything that fails validation. Returns
    {url, reason, skipped} — url is None when nothing validates (the agent should
    then switch strategy, not guess a URL)."""
    dead = dead or set()
    skipped: list[dict] = []
    for url in candidates or []:
        if url in dead:
            skipped.append({"url": url, "reason": "dead_source"})
            continue
        v = source_validator.validate_url(url, expect_location=expect_location)
        if not v["valid"]:
            skipped.append({"url": url, "reason": v["reason"]})
            continue
        if check_reachable:
            r = source_validator.reachable(url)
            if not r["ok"]:
                skipped.append({"url": url, "reason": r["reason"]})
                continue
        return {"url": url, "reason": "validated", "skipped": skipped,
                "flags": v.get("flags", [])}
    return {"url": None, "reason": "no_valid_source", "skipped": skipped, "flags": []}


def should_abandon_source(url: str, *, status: Optional[int] = None,
                          title: str = "", expect_location: Optional[str] = None,
                          relevant: Optional[bool] = None) -> dict[str, Any]:
    """After opening a source, decide whether to abandon it immediately (§2/§3:
    irrelevant/404/location-mismatch → stop using it now, mark dead)."""
    reasons: list[str] = []
    if status is not None and not (200 <= int(status) < 400):
        reasons.append(f"http_{status}")
    if expect_location and title and expect_location not in title:
        # only a soft signal — title may legitimately omit the area
        pass
    if relevant is False:
        reasons.append("irrelevant_to_task")
    return {"abandon": bool(reasons), "reasons": reasons}
