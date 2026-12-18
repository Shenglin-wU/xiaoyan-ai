"""Planner contract (賈維斯化 §三/§五) — the high-level plan shape the AI planner (or
the deterministic local fallback) emits ONCE, after which the Local Controller runs
the tight observe→act→verify loop without re-asking the LLM each step.

  {goal, site, query, selection_policy, verify, steps}

`deterministic_plan` produces this WITHOUT an LLM for known low-risk templates
(play_media / open_site / screenshot), so a simple task completes when the brain is
offline (§五.B).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Optional


@dataclass
class Plan:
    goal: str
    site: str = ""
    query: str = ""
    selection_policy: str = ""
    verify: str = ""
    steps: list = field(default_factory=list)
    source: str = "deterministic"        # ai_planner | deterministic

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_MUSIC_GENRES = {"搖滾": "搖滾樂", "rock": "rock music", "爵士": "爵士樂", "jazz": "jazz",
                 "古典": "古典音樂", "電音": "電子音樂", "嘻哈": "嘻哈音樂", "流行": "流行音樂"}


def extract_media_query(text: str) -> str:
    """Best-effort query for a 'play media' task; defaults to 音樂 for 'any music'."""
    t = text or ""
    for cue, q in _MUSIC_GENRES.items():
        if cue in t.lower() or cue in t:
            return q
    m = re.search(r"播放?(?:一首|一下|個)?\s*([一-鿿A-Za-z0-9 ]{1,20}?)(?:的)?(?:音樂|歌|影片|mv)", t)
    if m and m.group(1).strip():
        return m.group(1).strip()
    return "音樂"


def deterministic_plan(text: str, *, template: str = "") -> Optional[Plan]:
    """A one-shot plan for a known low-risk template, with no LLM. Returns None when
    the task isn't a known deterministic template (needs the AI planner)."""
    tmpl = template
    if not tmpl:
        from app.agent import degraded_mode
        tmpl = degraded_mode.local_template_for(text)
    if tmpl == "play_media":
        return Plan(goal="play_any_media", site="youtube",
                    query=extract_media_query(text),
                    selection_policy="first_non_ad_non_shorts_playable",
                    verify="media_playing",
                    steps=["open_site_and_search_once", "observe_results",
                           "select_candidate", "click", "verify_playback", "next_on_dead"])
    if tmpl == "screenshot":
        return Plan(goal="screenshot", verify="artifact_saved", steps=["desktop_screenshot"])
    if tmpl == "open_site":
        return Plan(goal="open_site", site="", verify="page_opened",
                    steps=["navigate", "verify_opened"])
    return None
