"""「我要他換一首歌 他有聽到但是沒執行…後來有執行 但是沒有正常切換」.

* 「換一首」 after a song FRIDAY picked plays another good match from the same
  search in the same YouTube tab (the media key did not change a single video
  while the reply said 「已經幫你切到下一首」).
* A playback command is sent at once; while music plays the wait for quiet
  never ended and it was sent a minute late.
"""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from app.agent import executor, media_control
from app.agent.skills import youtube_play as yp
from app.browser import youtube_search
from app.orb import voice_native as V
from app.tools import browser as browser_tools

CANDS = [{"video_id": f"v{i}", "title": f"工作歌 {i}", "length_seconds": 200} for i in range(6)]


@pytest.fixture
def played(monkeypatch):
    opened = []

    def run_tool(name, args, **kw):
        opened.append(dict(args))
        return SimpleNamespace(success=True, verified=True, error_type="", summary="ok",
                               error_message="", data={"opened_in": "current_tab"})

    monkeypatch.setattr(executor, "run_tool", run_tool)
    monkeypatch.setattr(youtube_search, "fetch_results", lambda q, **k: list(CANDS))
    monkeypatch.setattr(yp, "_LAST_PLAY", {})
    return opened


def test_換一首_plays_another_song_from_the_same_search_in_the_same_tab(played):
    first = yp.run("幫我隨機播放工作的音樂", "orb")
    assert first["status"] == "已完成"
    first_vid = played[0]["url"].split("v=")[1].split("&")[0]
    reply = yp.next_song("orb")
    assert reply["status"] == "已完成" and "換成「工作歌" in reply["friendly_message"]
    assert played[1]["reuse_if_title"] == "YouTube"
    assert played[1]["url"].split("v=")[1].split("&")[0] != first_vid


def test_it_never_repeats_until_the_list_runs_out(played, monkeypatch):
    yp.run("幫我隨機播放工作的音樂", "orb")
    for _ in range(5):
        yp.next_song("orb")
    ids = [a["url"].split("v=")[1].split("&")[0] for a in played]
    assert len(set(ids)) == 6
    reply = yp.next_song("orb")
    assert reply["status"] == "部分完成" and "都幫你放過了" in reply["friendly_message"]


def test_nothing_played_means_the_media_key_path(played):
    assert yp.next_song("orb") is None


def test_an_old_play_is_forgotten(played):
    yp.run("幫我隨機播放工作的音樂", "orb")
    yp._LAST_PLAY["orb"]["at"] = time.time() - yp.NEXT_SONG_WINDOW_S - 1
    assert yp.next_song("orb") is None


def test_the_media_key_reply_says_what_was_done():
    out = media_control.run(media_control.NEXT, press=lambda key: True)
    assert "我按了「下一首」鍵" in out["message"] and out["verified"] is False
    assert "已經幫你切到" not in out["message"]


def test_the_tab_reuse_hint_reaches_the_browser_but_is_not_advertised():
    assert browser_tools._map_navigate({"url": "u", "reuse_if_title": "YouTube"})["reuse_if_title"] == "YouTube"
    assert "reuse_if_title" not in browser_tools._map_navigate({"url": "u"})
    spec = next(s for s in browser_tools._SPECS if s.name == "browser_navigate")
    assert "reuse_if_title" not in spec.parameters_schema["properties"]


@pytest.mark.parametrize("text", ["換一首歌", "幫我換一首歌", "換首歌", "切歌", "跳過這首", "下一首"])
def test_playback_commands_are_whole_commands(text):
    assert V._MEDIA_CONTROL_RE.match(V._compact_command(text))


def test_a_held_fragment_is_sent_even_while_music_keeps_the_mic_busy(tmp_path):
    sent = []
    voice = V.NativeVoice(str(tmp_path), "", lambda t: None, lambda: "FRIDAY", lambda s: None)
    voice._dispatch_text = lambda text, source, utterance_id="": sent.append(text)
    voice._pending = ["播一首歌"]
    voice._pending_utterance_ids = []
    voice._pending_first_t = voice._pending_t = time.time()
    voice._speech_active = True                     # the music
    voice._maybe_dispatch_pending()
    assert sent == []                               # still inside the merge window
    voice._pending_first_t = voice._pending_t = time.time() - 10
    voice._maybe_dispatch_pending()
    assert sent == ["播一首歌"]


# ── the app that is playing decides how to switch ──────────────────────────────
from app.audio import media_sessions  # noqa: E402

YT = {"app": "chrome.exe", "title": "專心工作音樂 5 HOURS", "artist": "Music For Studying",
      "status": "Playing", "can_next": False, "can_previous": False}
SPOTIFY = {"app": "Spotify.exe", "title": "Song A", "artist": "Band", "status": "Playing",
           "can_next": True, "can_previous": True}


@pytest.fixture
def playing_now(monkeypatch):
    state = {"sessions": [], "skips": []}

    def skip(session, direction="next"):
        state["skips"].append((session["app"], direction))
        return state.get("skip_result", {"sent": True, "changed": True,
                                          "before": session["title"], "after": "Song B"})

    monkeypatch.setattr(media_sessions, "sessions", lambda: state["sessions"])
    monkeypatch.setattr(media_sessions, "skip", skip)
    monkeypatch.setattr(media_control, "_youtube_in_front", lambda s: True)
    return state


def test_spotify_is_switched_in_spotify_and_checked_by_title(played, playing_now):
    playing_now["sessions"] = [SPOTIFY]
    env = media_control.switch_track(media_control.NEXT, "orb")
    assert playing_now["skips"] == [("Spotify.exe", "next")]
    assert env["meta"]["verified"] and "Spotify 換好了，現在播：Song B" in env["friendly_message"]
    assert played == [], "YouTube was not touched"


def test_a_skip_that_changed_nothing_is_not_called_done(played, playing_now):
    playing_now["sessions"] = [SPOTIFY]
    playing_now["skip_result"] = {"sent": True, "changed": False, "before": "Song A", "after": "Song A"}
    env = media_control.switch_track(media_control.NEXT, "orb")
    assert env["status"] == "部分完成" and not env["meta"]["verified"]
    assert "歌名沒有變" in env["friendly_message"]


def test_youtube_without_next_gets_another_song_like_it_in_the_same_tab(played, playing_now):
    """The owner's case: Chrome's YouTube session reported next as unavailable."""
    playing_now["sessions"] = [YT]
    env = media_control.switch_track(media_control.NEXT, "orb")
    assert playing_now["skips"] == []
    assert env["status"] == "已完成" and "換成「工作歌" in env["friendly_message"]
    assert played[-1]["reuse_if_title"] == "YouTube"


def test_youtube_after_friday_picked_uses_its_own_list(played, playing_now):
    yp.run("幫我隨機播放工作的音樂", "orb")
    playing_now["sessions"] = [YT]
    env = media_control.switch_track(media_control.NEXT, "orb")
    assert yp._LAST_PLAY["orb"]["query"] != "Music For Studying 音樂"
    assert env["status"] == "已完成"


def test_nothing_playing_says_so(played, playing_now):
    playing_now["sessions"] = [{**SPOTIFY, "status": "Paused"}]
    env = media_control.switch_track(media_control.NEXT, "orb")
    assert "現在沒有在播的音樂" in env["friendly_message"] and playing_now["skips"] == []


def test_unreadable_sessions_fall_back_to_the_key(played, monkeypatch):
    monkeypatch.setattr(media_sessions, "sessions", lambda: None)
    assert media_control.switch_track(media_control.NEXT, "orb") is None


def test_app_labels():
    assert media_sessions.app_label({"app": "Spotify.exe"}) == "Spotify"
    assert media_sessions.app_label({"app": "chrome.exe"}) == "Chrome"
    assert media_sessions.app_label({"app": "Microsoft.ZuneMusic_8wekyb3d8bbwe!Microsoft.ZuneMusic"}) == "媒體播放器"
    assert media_sessions.is_browser({"app": "msedge.exe"})


def test_an_unfinished_sentence_waits_for_its_end(tmp_path, monkeypatch):
    """「幫我把今天的股票狀況」 / 「開一個頁面我要看」 went out as two commands."""
    sent = []
    voice = V.NativeVoice(str(tmp_path), "", lambda t: None, lambda: "FRIDAY", lambda s: None,
                          require_wake=lambda: True)
    monkeypatch.setattr(voice, "_dispatch_text",
                        lambda text, source, utterance_id="": sent.append(text))
    monkeypatch.setattr(V, "_phantom_reason", lambda *a, **k: "")
    monkeypatch.setattr(voice, "_owner_verdict", lambda audio: {"owner": True, "score": 0.6})
    import numpy as np
    clip = np.full(32000, 0.3, dtype=np.float32)
    for said in ("幫我把今天的股票狀況", "開一個頁面我要看"):
        monkeypatch.setattr(voice, "_transcribe_audio",
                            lambda *a, _t=said, **k: {"ok": True, "text": _t, "avg_lp": -0.2,
                                                     "no_sp": 0.05, "source": "dedicated:gemini_cloud_stt"})
        voice._handle(clip, 2.0, 0.08)
    assert sent == [], "the first half is held, not sent alone"
    voice._speech_active = False
    voice._pending_t -= 5
    voice._pending_first_t -= 5
    voice._maybe_dispatch_pending()
    assert len(sent) == 1
    assert sent[0].replace("，", "") == "幫我把今天的股票狀況開一個頁面我要看"


@pytest.mark.parametrize("text,unfinished", [("幫我把今天的股票狀況", True), ("幫我把", True),
                                             ("把音樂關掉", False), ("今天天氣怎麼樣", False),
                                             ("幫我把這份報告寄給老闆", False)])
def test_unfinished_sentences(text, unfinished):
    assert V._unfinished_sentence(text) is unfinished


# ── 「他無法幫我換一首歌 他給我下載點??」 ─────────────────────────────────────────
@pytest.mark.parametrize("text,hint", [
    ("換一手", ""), ("歡迎首歌", ""),                       # how 換一首歌 was heard
    ("歡迎首歌要可以安靜工作的，不要", "安靜工作"),
    ("換一首，要可以安靜工作的", "安靜工作"), ("幫我換首輕鬆一點的歌", "輕鬆"),
])
def test_misheard_and_described_next_songs(text, hint):
    parsed = media_control.parse(text)
    assert parsed["action"] == media_control.NEXT and parsed["hint"] == hint


@pytest.mark.parametrize("text", ["換一手機殼", "歡迎光臨"])
def test_ordinary_words_are_not_a_song_change(text):
    assert media_control.parse(text) is None


def test_a_described_next_song_is_searched_for(played, playing_now, monkeypatch):
    searched = []
    monkeypatch.setattr(youtube_search, "fetch_results",
                        lambda q, **k: searched.append(q) or list(CANDS))
    playing_now["sessions"] = [YT]
    env = media_control.switch_track(media_control.NEXT, "orb", hint="安靜工作")
    assert searched == ["安靜工作 音樂"]
    assert env["status"] == "已完成" and played[-1]["reuse_if_title"] == "YouTube"


def test_paid_music_generation_is_not_offered_to_the_model():
    from app.tools import registry
    from app.tools.contracts import STABLE, STAGED

    registry.ensure_loaded()
    assert registry.get("create_music").state == STAGED
    assert "create_music" not in registry.exposed_tool_names()
    # Video generation was turned on by the owner (2026-10-06); music was not.
    assert registry.get("create_video").state == STABLE
