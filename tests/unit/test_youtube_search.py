"""youtube_search — extract the FIRST organic video id from a results page (offline).

Locks the deterministic parse (the network fetch is not exercised here):
  - skip ads (adSlotRenderer / promotedVideoRenderer) and Shorts (reelShelfRenderer /
    shortsLockupViewModel) and playlists -> first `videoRenderer` is the top video;
  - structured ytInitialData JSON path AND the raw-HTML regex fallback;
  - None on no-video / garbage (so the caller degrades honestly).
"""

from __future__ import annotations

import json

from app.browser import youtube_search as ys

# A results page whose first items are an AD then a SHORTS shelf (neither uses the
# `videoRenderer` key), followed by two organic videos. The extractor must return the
# FIRST organic id (AAAAAAAAAAA), never the ad's or a short. Built nested to keep the
# braces honest.
_AD = {"adSlotRenderer": {"fulfillmentContent": {"fulfilledLayout": {
    "playerOverlay": {"promotedVideoRenderer": {"videoId": "ADADADADAD0"}}}}}}
_SHORT = {"reelShelfRenderer": {"items": [{"shortsLockupViewModel": {"entityId": "shorts-xyz"}}]}}
_VID_A = {"videoRenderer": {"videoId": "AAAAAAAAAAA", "title": {"runs": [{"text": "first organic"}]}}}
_VID_B = {"videoRenderer": {"videoId": "BBBBBBBBBBB", "title": {"runs": [{"text": "second organic"}]}}}
_ITEM_SECTION = {"itemSectionRenderer": {"contents": [_AD, _SHORT, _VID_A, _VID_B]}}
_DATA = {"contents": {"twoColumnSearchResultsRenderer": {"primaryContents": {
    "sectionListRenderer": {"contents": [_ITEM_SECTION]}}}}}


def _html(data: dict) -> str:
    return ("<html><body><script>var ytInitialData = "
            + json.dumps(data, ensure_ascii=False) + ";</script></body></html>")


def test_extract_skips_ad_and_short_picks_first_organic():
    assert ys.extract_first_video_id(_html(_DATA)) == "AAAAAAAAAAA"


def test_extract_walk_returns_first_in_document_order():
    # the raw HTML also contains BBB later; the FIRST organic must win
    out = ys.extract_first_video_id(_html(_DATA))
    assert out == "AAAAAAAAAAA"


def test_extract_regex_fallback_when_json_unparseable():
    # Break the JSON (truncate) so the structured path fails; the regex fallback still
    # finds the first videoRenderer videoId in the raw HTML.
    broken = '<script>var ytInitialData = {"contents": BROKEN ' \
             '"videoRenderer":{"videoId":"CCCCCCCCCCC"} </script>'
    assert ys.extract_first_video_id(broken) == "CCCCCCCCCCC"


def test_extract_none_when_no_video():
    assert ys.extract_first_video_id("<html>nothing here</html>") is None
    assert ys.extract_first_video_id("") is None


def test_watch_url_is_canonical_autoplay():
    assert ys.watch_url("AAAAAAAAAAA") == "https://www.youtube.com/watch?v=AAAAAAAAAAA&autoplay=1"


def test_slice_json_object_balances_braces_with_strings():
    s = 'x = {"a":"}{","b":{"c":1}} tail'
    blob = ys._slice_json_object(s, s.index("{"))
    assert json.loads(blob) == {"a": "}{", "b": {"c": 1}}


def test_fetch_empty_query_is_none_no_network():
    assert ys.fetch_first_video_id("") is None
    assert ys.fetch_first_video_id("   ") is None


# ── top-N candidates + music-aware ranking ──────────────────────────────────
def test_extract_results_ordered_with_title_skips_ad_short():
    res = ys.extract_results(_html(_DATA))
    assert [c["video_id"] for c in res] == ["AAAAAAAAAAA", "BBBBBBBBBBB"]
    assert res[0]["title"] == "first organic"


def test_parse_length():
    assert ys._parse_length("3:45") == 225
    assert ys._parse_length("1:02:30") == 3750
    assert ys._parse_length("") is None
    assert ys._parse_length("LIVE") is None


def test_pick_best_non_music_takes_first():
    c = [{"video_id": "AAAAAAAAAAA", "title": "x", "length_seconds": 200},
         {"video_id": "BBBBBBBBBBB", "title": "y", "length_seconds": 3600}]
    assert ys.pick_best(c, music_intent=False) == "AAAAAAAAAAA"


def test_pick_best_music_prefers_long_music_over_short_or_talk():
    c = [
        {"video_id": "TALK0000000", "title": "上班族甘苦談 解說", "length_seconds": 1500},
        {"video_id": "SHORT111111", "title": "純音樂 mix", "length_seconds": 30},
        {"video_id": "MUSIC222222", "title": "工作背景音樂 playlist", "length_seconds": 3600},
    ]
    assert ys.pick_best(c, music_intent=True) == "MUSIC222222"


def test_pick_best_empty_is_none():
    assert ys.pick_best([], music_intent=True) is None
