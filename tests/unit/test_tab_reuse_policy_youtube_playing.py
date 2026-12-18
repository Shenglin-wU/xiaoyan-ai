"""通用 Web Agent §三: a SAME-platform media task may reuse its own PLAYING YouTube tab
(play the next song in it); a non-media task still won't overwrite a playing tab."""

from __future__ import annotations

from app.browser import tab_reuse_policy as trp

_PLAYING_YT = {"url": "https://www.youtube.com/watch?v=x", "title": "YouTube",
               "role": "task", "media_playing": True}
_YT_URL = "https://www.youtube.com/results?search_query=relax"


def test_media_task_reuses_playing_youtube():
    d = trp.decide([_PLAYING_YT], _YT_URL, task_type="media")
    assert d["action"] == "reuse"                         # reuse the playing tab


def test_non_media_task_does_not_overwrite_playing():
    d = trp.decide([_PLAYING_YT], _YT_URL, task_type="")
    assert d["action"] == "open_new"
    assert "playing" in d["reason"]


def test_can_reuse_allow_playing_flag():
    assert trp.can_reuse(_PLAYING_YT, allow_playing=True)["reuse"] is True
    assert trp.can_reuse(_PLAYING_YT, allow_playing=False)["reuse"] is False


def test_control_tab_never_reused_even_for_media():
    ctrl = {"url": "http://127.0.0.1:8800/", "title": "小言AI", "role": "control",
            "media_playing": True}
    assert trp.can_reuse(ctrl, allow_playing=True)["reuse"] is False
