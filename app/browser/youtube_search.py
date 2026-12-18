"""Resolve a YouTube search query to its FIRST organic video — keyless, by URL only.

Approach A (使用者確認): HTTP-GET the search results page and pull the first
`videoRenderer` videoId out of the embedded `ytInitialData` JSON — skipping ads,
Shorts shelves and playlists (those use other renderer keys, never `videoRenderer`).
No API key, no visual clicking. Every failure path returns None so the caller can
HONESTLY fall back to opening the search-results page — it never fabricates a play.

The parsing (`extract_first_video_id`) is PURE and offline-testable with a fixture;
only `fetch_first_video_id` touches the network (and swallows every error to None).

Future stability upgrade (recorded, not built): YouTube Data API v3 search.list — more
stable, but needs a Google API key + quota; keep this keyless scrape as the default.
"""

from __future__ import annotations

import json
import re
import urllib.request
from typing import Any, Optional
from urllib.parse import quote_plus

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
# Last-resort: the first organic videoRenderer videoId in the raw HTML. Ads use
# adSlotRenderer / promotedVideoRenderer and Shorts use reelShelfRenderer /
# shortsLockupViewModel, so the first "videoRenderer":{"videoId" is the top video.
_VR_ID_RE = re.compile(r'"videoRenderer":\s*\{\s*"videoId":\s*"([A-Za-z0-9_-]{11})"')
_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def watch_url(video_id: str) -> str:
    """The canonical watch URL (autoplay is the watch page's default behaviour;
    &autoplay=1 is a harmless nudge — sound autoplay may still be gated by the
    browser, which is a browser limitation, not 小言's)."""
    return f"https://www.youtube.com/watch?v={video_id}&autoplay=1"


def _slice_json_object(s: str, start: int) -> Optional[str]:
    """The balanced {...} substring beginning at s[start] ('{'), respecting strings
    and escapes. None if unbalanced. (Non-greedy/greedy regex can't do nested JSON.)"""
    if start < 0 or start >= len(s) or s[start] != "{":
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(s)):
        c = s[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return s[start:i + 1]
    return None


def _ytinitialdata(html: str) -> Optional[Any]:
    for marker in ("ytInitialData = ", 'ytInitialData"] = ', "ytInitialData ="):
        idx = html.find(marker)
        if idx != -1:
            blob = _slice_json_object(html, html.find("{", idx))
            if blob:
                try:
                    return json.loads(blob)
                except Exception:  # noqa: BLE001
                    pass
    return None


def _title_of(vr: dict) -> str:
    t = vr.get("title") or {}
    if isinstance(t, dict):
        runs = t.get("runs")
        if isinstance(runs, list) and runs and isinstance(runs[0], dict):
            return str(runs[0].get("text") or "")
        if isinstance(t.get("simpleText"), str):
            return t["simpleText"]
    return ""


def _parse_length(text: str) -> Optional[int]:
    """「3:45」-> 225, 「1:02:30」-> 3750. None for live/empty/non-numeric."""
    parts = (text or "").strip().split(":")
    if not parts or not all(p.isdigit() for p in parts):
        return None
    secs = 0
    for p in parts:
        secs = secs * 60 + int(p)
    return secs


def _length_of(vr: dict) -> Optional[int]:
    lt = vr.get("lengthText") or {}
    if isinstance(lt, dict) and isinstance(lt.get("simpleText"), str):
        return _parse_length(lt["simpleText"])
    return None


def _collect_videos(node: Any, out: list, seen: set, limit: int) -> None:
    """DFS in document order, collecting organic videoRenderers (id/title/length).
    Ads/Shorts/playlists use other renderer keys, so they're skipped naturally."""
    if len(out) >= limit:
        return
    if isinstance(node, dict):
        vr = node.get("videoRenderer")
        if isinstance(vr, dict):
            vid = vr.get("videoId")
            if isinstance(vid, str) and _VIDEO_ID_RE.match(vid) and vid not in seen:
                seen.add(vid)
                out.append({"video_id": vid, "title": _title_of(vr),
                            "length_seconds": _length_of(vr)})
                if len(out) >= limit:
                    return
        for v in node.values():
            _collect_videos(v, out, seen, limit)
            if len(out) >= limit:
                return
    elif isinstance(node, list):
        for v in node:
            _collect_videos(v, out, seen, limit)
            if len(out) >= limit:
                return


def extract_results(html: str, *, limit: int = 8) -> list[dict]:
    """Pure: top-N organic video candidates [{video_id, title, length_seconds}] in
    document order, ads/Shorts/playlists skipped. [] if none parseable."""
    data = _ytinitialdata(html or "")
    out: list[dict] = []
    if data is not None:
        _collect_videos(data, out, set(), limit)
    return out


def extract_first_video_id(html: str) -> Optional[str]:
    """Pure: the first organic video's id from a results page's HTML, or None.
    Tries the structured ytInitialData JSON first, then a raw-HTML regex fallback."""
    results = extract_results(html or "", limit=1)
    if results:
        return results[0]["video_id"]
    m = _VR_ID_RE.search(html or "")
    return m.group(1) if m else None


# Title words that signal real music (+) vs talking content (−) — site-agnostic.
_MUSIC_POS = ("official", "lyric", "audio", "mv", "music", "純音樂", "背景音樂", "輕音樂",
              "歌單", "playlist", "mix", "專輯", "album", "ost", "bgm", "演奏", "鋼琴",
              "純鋼琴", "輕音樂", "歌曲合輯", "合輯")
_TALK_NEG = ("解說", "評論", "reaction", "react", "訪談", "新聞", "教學", "教程",
             "tutorial", "podcast", "開箱", "vlog", "feat. 訪談", "分析", "心得分享",
             "ptt", "懶人包")
_SHORT_CLIP_SECONDS = 75
_FULL_SONG_SECONDS = 180
_LONG_MIX_SECONDS = 1200


def pick_best(candidates: list[dict], *, music_intent: bool) -> Optional[str]:
    """Choose the best candidate's video_id. For a non-music (specific) query, trust
    the search order (first). For a music query, prefer a music-titled, longer video
    and avoid very-short clips / talking videos — so 「播放適合上班的音樂」 stops landing
    on a talking-head or 30-second clip. Site-agnostic scoring, no per-channel logic."""
    if not candidates:
        return None
    if not music_intent:
        return candidates[0]["video_id"]

    def score(c: dict, idx: int) -> float:
        title = (c.get("title") or "").lower()
        ln = c.get("length_seconds")
        s = 0.0
        if any(w in title for w in _MUSIC_POS):
            s += 3
        if any(w in title for w in _TALK_NEG):
            s -= 4
        if ln is not None:
            if ln < _SHORT_CLIP_SECONDS:
                s -= 3
            if ln >= _FULL_SONG_SECONDS:
                s += 1
            if ln >= _LONG_MIX_SECONDS:
                s += 1
        return s - idx * 0.1            # mild tie-break toward original order

    best = max(range(len(candidates)), key=lambda i: score(candidates[i], i))
    return candidates[best]["video_id"]


def _fetch_html(query: str, timeout: float, newest: bool = False) -> Optional[str]:
    q = (query or "").strip()
    if not q:
        return None
    if newest:
        from app.agent import site_catalog

        url = site_catalog.newest_search_url("youtube", q) + "&hl=zh-TW&gl=TW"
    else:
        url = ("https://www.youtube.com/results?search_query=" + quote_plus(q)
               + "&hl=zh-TW&gl=TW")
    try:
        from app.providers import http_client_factory

        req = urllib.request.Request(url, headers={
            "User-Agent": _UA,
            "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
            # Skip the EU consent interstitial so the real results HTML comes back.
            "Cookie": "CONSENT=YES+1; SOCS=CAISEwgDEgk0ODE3Nzk3MjQaAmVuIAEaBgiA_LyaBg",
        })
        with urllib.request.urlopen(
                req, timeout=timeout, context=http_client_factory.urllib_context()) as resp:
            return resp.read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - any failure -> honest fallback at the call site
        return None


def fetch_results(query: str, *, limit: int = 8, timeout: float = 6.0,
                  newest: bool = False) -> list[dict]:
    """HTTP-GET the search page and return up to `limit` organic candidates
    [{video_id, title, length_seconds}], or [] on ANY failure (so the caller degrades
    honestly to the search page, never a fake play). newest=True asks YouTube for its
    own newest-first order."""
    html = _fetch_html(query, timeout, newest=newest)
    return extract_results(html, limit=limit) if html else []


def fetch_first_video_id(query: str, *, timeout: float = 6.0) -> Optional[str]:
    """HTTP-GET the YouTube search page for `query` and return the first organic
    video id, or None on ANY failure — so the caller falls back honestly."""
    html = _fetch_html(query, timeout)
    return extract_first_video_id(html) if html else None
